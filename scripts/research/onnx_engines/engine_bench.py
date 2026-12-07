"""Host RAM, VRAM, latency and score parity per engine on Windows (af-cbrl3, #904 T-4).

One fresh process per (engine, execution provider) run. The same counters are used for the
torch baseline and every ONNX Runtime arm, so the numbers are comparable:

* working set (psutil rss), private bytes (psutil private), peak working set (peak_wset);
* device GPU memory from nvidia-smi (device-wide, not per process);
* ORT runs load the sessions one at a time and keep each alive, so the step deltas are the
  per-session cost (weights plus that session's own arenas) and the last step is the total.

Inputs: the cohort's 512x512 production renditions, decoded per image with PIL and scaled to
[0, 1] float32 exactly like torchvision's to_tensor. Latency is per image (batch 1), warm p50
over the cohort after the first run, decode excluded.

    venvs/export/Scripts/python engine_bench.py --engine torch --device cuda --tag torch-cuda
    venvs/cuda/Scripts/python engine_bench.py --engine ort --ep cuda --tag ort-cuda
    venvs/dml/Scripts/python engine_bench.py --engine ort --ep dml --tag ort-dml
    venvs/ov/Scripts/python engine_bench.py --engine ort --ep ov-cpu --tag ort-ov-cpu

Each run writes <out>/<tag>.json. Run nothing else on the GPU meanwhile.
"""

from __future__ import annotations

import argparse
import gc
import json
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import psutil
from PIL import Image

MODELS = ("topiq", "arniqa", "liqe", "mnv2")
# Optional extra graphs (no torch reference here; parity against TF Hub MUSIQ is T-2's job).
EXTRA = ("musiq-spaq-pyiqa", "musiq-ava-pyiqa")
IQA = ("topiq", "arniqa", "liqe")
PYIQA = {"topiq": "topiq_nr", "arniqa": "arniqa", "liqe": "liqe"}


def gpu_used_mb() -> int | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout.split()
        return int(out[0]) if out else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def measure() -> dict:
    mi = psutil.Process().memory_info()
    return {"wset_mb": round(mi.rss / 2**20), "private_mb": round(getattr(mi, "private", mi.vms) / 2**20),
            "peak_wset_mb": round(getattr(mi, "peak_wset", 0) / 2**20), "gpu_mb": gpu_used_mb()}


class Recorder:
    def __init__(self) -> None:
        self.steps: list[dict] = []
        self.last = measure()
        self.steps.append({"step": "python_start", "s": 0.0, **self.last})

    def step(self, name: str, fn, *args):
        t0 = time.perf_counter()
        status, value = "ok", None
        try:
            value = fn(*args)
        except Exception as exc:  # noqa: BLE001 — a failed step is a result, not a crash
            status = f"{type(exc).__name__}: {str(exc)[:300]}"
        now = measure()
        self.steps.append({"step": name, "status": status, "s": round(time.perf_counter() - t0, 3), **now,
                           "d_wset_mb": now["wset_mb"] - self.last["wset_mb"],
                           "d_private_mb": now["private_mb"] - self.last["private_mb"],
                           "d_gpu_mb": (now["gpu_mb"] or 0) - (self.last["gpu_mb"] or 0)})
        self.last = now
        return status, value


def iqa_input(path: Path) -> np.ndarray:
    arr = np.asarray(Image.open(path).convert("RGB"), dtype=np.uint8)
    return (arr.astype(np.float32) / 255.0).transpose(2, 0, 1)[None].copy()


# --------------------------------------------------------------------------- torch arm

def torch_load(name: str, device: str):
    import contextlib
    import io

    if name == "mnv2":
        raise RuntimeError("MobileNetV2 is TensorFlow; it has no torch arm")
    import pyiqa

    with contextlib.redirect_stdout(io.StringIO()):
        return pyiqa.create_metric(PYIQA[name], device=device)


def torch_runner(metric, device: str):
    import torch

    def run(x: np.ndarray) -> np.ndarray:
        with torch.no_grad():
            out = metric(torch.from_numpy(x).to(device))
        if device == "cuda":
            torch.cuda.synchronize()
        return out.detach().float().cpu().numpy().reshape(-1)
    return run


# --------------------------------------------------------------------------- TF arm

def tf_load(name: str):
    if name != "mnv2":
        raise RuntimeError("only MobileNetV2 has a TensorFlow arm")
    from tensorflow.keras.applications import MobileNetV2

    return MobileNetV2(weights="imagenet", include_top=False, pooling="avg", input_shape=(224, 224, 3))


# --------------------------------------------------------------------------- ORT arm

def ort_providers(ep: str, dml_device: int = 0, cuda_arena: str = "default", cuda_tf32: bool = False):
    import onnxruntime as ort

    if ep == "cpu":
        return ["CPUExecutionProvider"]
    if ep == "cuda":
        if hasattr(ort, "preload_dlls"):
            ort.preload_dlls()
        opts: dict[str, object] = {"device_id": 0, "use_tf32": int(cuda_tf32)}
        if cuda_arena == "same":
            opts["arena_extend_strategy"] = "kSameAsRequested"
        return [("CUDAExecutionProvider", opts), "CPUExecutionProvider"]
    if ep == "dml":
        return [("DmlExecutionProvider", {"device_id": dml_device}), "CPUExecutionProvider"]
    if ep.startswith("ov-"):
        from onnxruntime.tools.add_openvino_win_libs import add_openvino_libs_to_path

        add_openvino_libs_to_path()
        device = {"ov-cpu": "CPU", "ov-igpu": "GPU.0", "ov-dgpu": "GPU.1"}[ep]
        opts = {"device_type": device}
        if device != "CPU":
            opts["precision"] = "FP32"
        return [("OpenVINOExecutionProvider", opts), "CPUExecutionProvider"]
    raise ValueError(ep)


def ort_load(path: Path, ep: str, arena: bool, dml_device: int = 0, cuda_arena: str = "default",
             cuda_tf32: bool = False):
    import onnxruntime as ort

    so = ort.SessionOptions()
    so.enable_cpu_mem_arena = arena
    if ep == "dml":
        so.enable_mem_pattern = False
        so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    sess = ort.InferenceSession(str(path), sess_options=so,
                                providers=ort_providers(ep, dml_device, cuda_arena, cuda_tf32))
    return sess


def ort_runner(sess):
    name = sess.get_inputs()[0].name

    def run(x: np.ndarray) -> np.ndarray:
        return np.asarray(sess.run(None, {name: x})[0], dtype=np.float32).reshape(-1)
    return run


# --------------------------------------------------------------------------- driver

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--engine", choices=("torch", "ort", "tf"), required=True)
    ap.add_argument("--ep", default="cpu", help="ORT: cpu | cuda | dml | ov-cpu | ov-igpu | ov-dgpu")
    ap.add_argument("--device", default="cuda", help="torch device")
    ap.add_argument("--no-arena", action="store_true", help="ORT: enable_cpu_mem_arena=False")
    ap.add_argument("--dml-device", type=int, default=0, help="ORT DirectML adapter index")
    ap.add_argument("--cuda-arena", choices=("default", "same"), default="default",
                    help="ORT CUDA arena_extend_strategy: default (kNextPowerOfTwo) or kSameAsRequested")
    ap.add_argument("--cuda-tf32", action="store_true", help="ORT CUDA use_tf32=1 (default 0)")
    ap.add_argument("--models", nargs="*", default=list(MODELS), help=f"any of {MODELS + EXTRA}")
    ap.add_argument("--cohort", type=Path, default=Path(".agent/scratch/onnx_engines/cohort"))
    ap.add_argument("--models-dir", type=Path, default=Path(".agent/scratch/onnx_engines/models"))
    ap.add_argument("--limit", type=int, default=0, help="score only the first N cohort images")
    ap.add_argument("--out", type=Path, default=Path(".agent/scratch/onnx_engines/bench"))
    ap.add_argument("--tag", required=True)
    args = ap.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)

    rec = Recorder()
    manifest = json.loads((args.cohort / "manifest.json").read_text())
    rows = manifest["images"][: args.limit or None]
    mnv2_x = np.load(args.cohort / "mnv2_input.npy", mmap_mode="r") if "mnv2" in args.models else None

    env: dict = {"python": platform.python_version(), "engine": args.engine, "pillow": Image.__version__}
    if args.engine == "tf":
        rec.step("import_tf", lambda: __import__("tensorflow"))
        import tensorflow as tf

        env |= {"tensorflow": tf.__version__, "gpus": len(tf.config.list_physical_devices("GPU"))}
    elif args.engine == "torch":
        rec.step("import_torch", lambda: __import__("torch"))
        import torch

        env |= {"torch": torch.__version__, "device": args.device}
        if args.device == "cuda":
            rec.step("cuda_init", lambda: (torch.zeros(1, device="cuda"), torch.cuda.synchronize()))
    else:
        rec.step("import_ort", lambda: __import__("onnxruntime"))
        import onnxruntime as ort

        env |= {"onnxruntime": ort.__version__, "ep": args.ep, "cpu_mem_arena": not args.no_arena,
                "dml_device": args.dml_device, "cuda_arena": args.cuda_arena, "cuda_tf32": args.cuda_tf32,
                "available_providers": ort.get_available_providers()}

    results: dict = {}
    keep = []  # sessions stay alive for the whole run (DirectML lifetime rule, and the total)
    for name in args.models:
        info: dict = {}
        if args.engine == "tf":
            status, model = rec.step(f"{name}_load", tf_load, name)
            run = (lambda m: (lambda x: m(x, training=False).numpy().reshape(-1)))(model) \
                if status == "ok" else None
        elif args.engine == "torch":
            status, model = rec.step(f"{name}_load", torch_load, name, args.device)
            run = torch_runner(model, args.device) if status == "ok" else None
        else:
            path = args.models_dir / f"{name}.onnx"
            status, model = rec.step(f"{name}_session", ort_load, path, args.ep, not args.no_arena,
                                     args.dml_device, args.cuda_arena, args.cuda_tf32)
            run = ort_runner(model) if status == "ok" else None
            if status == "ok":
                info["selected_provider"] = model.get_providers()[0]
                info["provider_options"] = {k: v for k, v in model.get_provider_options().items()
                                            if k == info["selected_provider"]}
        info["load_status"] = status
        if run is None:
            results[name] = info
            continue
        keep.append(model)

        def inputs():
            if name == "mnv2":
                for i, row in enumerate(rows):
                    yield row["id"], np.ascontiguousarray(mnv2_x[i : i + 1])
            else:
                for row in rows:
                    yield row["id"], iqa_input(args.cohort / "renditions" / row["rendition"])

        gen = inputs()
        first_id, first_x = next(gen)
        status, first = rec.step(f"{name}_first_run", run, first_x)
        info["first_run_status"] = status
        if status != "ok":
            results[name] = info
            continue
        out = {str(first_id): first.tolist()}
        lat = []

        def cohort():
            for image_id, x in gen:
                t0 = time.perf_counter()
                y = run(x)
                lat.append((time.perf_counter() - t0) * 1000)
                out[str(image_id)] = y.tolist()

        status, _ = rec.step(f"{name}_cohort", cohort)
        info.update(cohort_status=status, n=len(out),
                    warm_p50_ms=round(statistics.median(lat), 2) if lat else None,
                    warm_p90_ms=round(float(np.percentile(lat, 90)), 2) if lat else None,
                    outputs=out)
        results[name] = info
        gc.collect()

    payload = {"tag": args.tag, "env": env, "steps": rec.steps, "models": results}
    (args.out / f"{args.tag}.json").write_text(json.dumps(payload, indent=1))
    summary = {m: {k: v for k, v in r.items() if k != "outputs"} for m, r in results.items()}
    print(json.dumps({"tag": args.tag, "end": rec.steps[-1], "models": summary}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
