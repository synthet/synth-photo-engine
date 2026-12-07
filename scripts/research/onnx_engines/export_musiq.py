"""Time-boxed MUSIQ ONNX attempts (af-cbrl3, #904 T-4; spec AC-4 caps MUSIQ at one day).

Two routes, each recorded with its outcome and error:

A. TF Hub SavedModel (production SPAQ/AVA) through tf2onnx, in the tfexport venv:
       venvs/tfexport/Scripts/python export_musiq.py --route tf --out <models dir>
   The production graph takes encoded image bytes and decodes and patchifies inside the graph.

B. pyiqa's torch MUSIQ ports (musiq-spaq, musiq-ava) through torch.onnx at the production
   512x512 input, in the export venv:
       venvs/export/Scripts/python export_musiq.py --route torch --out <models dir>
   Whether these ports match TF Hub MUSIQ is T-2's question (af-ihsm8), not this one.

Results are merged into <out>/export.json under musiq-*.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

TFHUB = {"musiq-spaq-tf": "https://tfhub.dev/google/musiq/spaq/1",
         "musiq-ava-tf": "https://tfhub.dev/google/musiq/ava/1"}


def merge(out: Path, entries: list[dict]) -> None:
    path = out / "export.json"
    data = json.loads(path.read_text()) if path.exists() else {"models": []}
    names = {e["model"] for e in entries}
    data["models"] = [m for m in data["models"] if m.get("model") not in names] + entries
    path.write_text(json.dumps(data, indent=1))


def route_tf(out: Path, cache: Path, opset: int) -> list[dict]:
    import tensorflow as tf

    results = []
    for name, url in TFHUB.items():
        folder = cache / hashlib.sha1(url.encode()).hexdigest()
        info: dict = {"model": name, "source": url, "saved_model": folder.name, "opset_requested": opset}
        if not (folder / "saved_model.pb").exists():
            info.update(exportable=False, error="SavedModel not in models/tfhub_cache")
            results.append(info)
            continue
        loaded = tf.saved_model.load(str(folder))
        sigs = {k: {"inputs": {n: f"{s.dtype.name}{s.shape}" for n, s in
                               f.structured_input_signature[1].items()}}
                for k, f in loaded.signatures.items()}
        info["signatures"] = sigs
        dest = out / f"{name}.onnx"
        t0 = time.perf_counter()
        proc = subprocess.run([sys.executable, "-m", "tf2onnx.convert", "--saved-model", str(folder),
                               "--opset", str(opset), "--output", str(dest)],
                              capture_output=True, text=True, timeout=1800)
        info["export_s"] = round(time.perf_counter() - t0, 1)
        tail = [ln for ln in (proc.stderr + proc.stdout).splitlines()
                if "ERROR" in ln or "Unsupported" in ln or "unsupported" in ln or "Error" in ln]
        info["exportable"] = proc.returncode == 0 and dest.exists()
        info["tf2onnx_messages"] = tail[-12:]
        if info["exportable"]:
            info["bytes"] = dest.stat().st_size
            try:
                import onnxruntime as ort

                ort.InferenceSession(str(dest), providers=["CPUExecutionProvider"])
                info["runnable_cpu"] = True
            except Exception as exc:  # noqa: BLE001
                info["runnable_cpu"] = False
                info["runnable_error"] = f"{type(exc).__name__}: {str(exc)[:400]}"
        results.append(info)
    return results


def route_torch(out: Path, opset: int) -> list[dict]:
    import contextlib
    import io

    import pyiqa
    import torch

    results = []
    x = torch.rand(1, 3, 512, 512, generator=torch.Generator().manual_seed(0))
    for metric_name in ("musiq-spaq", "musiq-ava"):
        name = f"{metric_name}-pyiqa"
        info: dict = {"model": name, "pyiqa_metric": metric_name, "opset_requested": opset,
                      "input": [1, 3, 512, 512]}
        with contextlib.redirect_stdout(io.StringIO()):
            metric = pyiqa.create_metric(metric_name, device="cpu")
        net = metric.net.eval()
        for p in net.parameters():
            p.requires_grad_(False)

        class Wrap(torch.nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.net = net

            def forward(self, t: torch.Tensor) -> torch.Tensor:
                return self.net(t).reshape(-1)

        dest = out / f"{name}.onnx"
        for dynamo in (False, True):
            key = "dynamo" if dynamo else "torchscript"
            try:
                t0 = time.perf_counter()
                with torch.no_grad():
                    torch.onnx.export(Wrap().eval(), (x,), str(dest), input_names=["image"],
                                      output_names=["score"], opset_version=opset, dynamo=dynamo,
                                      external_data=False)
                info.update(exportable=True, exporter=key, export_s=round(time.perf_counter() - t0, 1),
                            bytes=dest.stat().st_size)
                break
            except Exception as exc:  # noqa: BLE001
                info[f"error_{key}"] = f"{type(exc).__name__}: {str(exc)[:400]}"
        else:
            info["exportable"] = False
        if info.get("exportable"):
            try:
                import numpy as np
                import onnxruntime as ort

                sess = ort.InferenceSession(str(dest), providers=["CPUExecutionProvider"])
                got = float(np.asarray(sess.run(None, {"image": x.numpy()})[0]).reshape(-1)[0])
                with torch.no_grad():
                    want = float(net(x).reshape(-1)[0])
                info.update(runnable_cpu=True, sample_torch=want, sample_ort=got,
                            sample_abs_diff=abs(got - want))
            except Exception as exc:  # noqa: BLE001
                info.update(runnable_cpu=False, runnable_error=f"{type(exc).__name__}: {str(exc)[:400]}")
        results.append(info)
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--route", choices=("tf", "torch"), required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cache", type=Path, default=Path("models/tfhub_cache"))
    ap.add_argument("--opset", type=int, default=17)
    args = ap.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    results = route_tf(args.out, args.cache, args.opset) if args.route == "tf" else route_torch(args.out, args.opset)
    merge(args.out, results)
    print(json.dumps(results, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
