"""Step-by-step host-RAM and VRAM profile of model loading and first inference (af-7qnf6).

Each profile runs in a fresh Python subprocess, so its steps are measured from a clean
process. After every step the child appends one JSON line with /proc/self/status
(VmRSS, VmHWM, RssAnon, RssFile, RssShmem), VM MemAvailable, device GPU memory, torch's
own allocator counters (when torch is loaded) and which CUDA libraries are mapped.
Lines are flushed as they are written, so a killed profile keeps every finished step.

Run it in image-scoring-gpu-shell, and only when nothing is scoring; the WebUI should also
not be holding its scoring models, see README.md:

    docker exec -i -w /app -e PYTHONPATH=/app image-scoring-gpu-shell \
        python scripts/research/memory_profile/step_profile.py --out reports/memory_profile/run1

Safety: a profile does not start while VM MemAvailable is below --min-free-mb, and a
watchdog makes the child exit (status "aborted_low_memory") when MemAvailable drops
below --abort-free-mb, so the profiler never pushes the VM into the kernel OOM killer.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from memlib import (  # noqa: E402
    count_mapped_libs,
    mapped_lib_paths,
    parse_meminfo_available,
    parse_smaps_rollup,
    parse_status,
)

ABORT_EXIT = 3


# --------------------------------------------------------------------------- measurement

def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def _gpu_used_mb() -> int | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip().splitlines()
        return int(out[0]) if out and out[0].strip().isdigit() else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _torch_counters() -> dict:
    torch = sys.modules.get("torch")
    if torch is None:
        return {}
    try:
        if not torch.cuda.is_available() or not torch.cuda.is_initialized():
            return {}
        return {
            "torch_alloc_mb": round(torch.cuda.memory_allocated() / 2**20),
            "torch_reserved_mb": round(torch.cuda.memory_reserved() / 2**20),
        }
    except Exception:  # noqa: BLE001 — counters are best-effort
        return {}


def measure() -> dict:
    status = parse_status(_read("/proc/self/status"))
    smaps = parse_smaps_rollup(_read("/proc/self/smaps_rollup"))
    maps = _read("/proc/self/maps")
    return {
        "rss_kb": status.get("VmRSS"),
        "hwm_kb": status.get("VmHWM"),
        "anon_kb": status.get("RssAnon"),
        "file_kb": status.get("RssFile"),
        "shmem_kb": status.get("RssShmem"),
        "pss_kb": smaps.get("Pss"),
        "pss_anon_kb": smaps.get("Pss_Anon"),
        "pss_file_kb": smaps.get("Pss_File"),
        "vm_avail_kb": parse_meminfo_available(_read("/proc/meminfo")),
        "gpu_used_mb": _gpu_used_mb(),
        "libs": count_mapped_libs(maps),
        "lib_paths": mapped_lib_paths(maps),
        "tf_loaded": "tensorflow" in sys.modules,
        "torch_loaded": "torch" in sys.modules,
        **_torch_counters(),
    }


# --------------------------------------------------------------------------- steps

def _image(ctx) -> str:
    return ctx["image"]


def _pil(ctx):
    from PIL import Image

    return Image.open(_image(ctx)).convert("RGB")


def s_noop(ctx):
    return None


def s_import_numpy_pil(ctx):
    import numpy  # noqa: F401
    from PIL import Image  # noqa: F401


def s_torch_import(ctx):
    import torch  # noqa: F401


def s_torch_cuda_init(ctx):
    import torch

    torch.zeros(1, device="cuda")
    torch.cuda.synchronize()


def s_tf_import(ctx):
    import tensorflow  # noqa: F401


def s_tf_gpu_init(ctx):
    import tensorflow as tf

    gpus = tf.config.list_physical_devices("GPU")
    for gpu in gpus:  # same policy as MultiModelMUSIQ._setup_gpu
        tf.config.experimental.set_memory_growth(gpu, True)
    with tf.device("/GPU:0" if gpus else "/CPU:0"):
        (tf.constant(1.0) + 1.0).numpy()


def s_liqe_load(ctx):
    from modules.liqe import LiqeScorer

    ctx["liqe"] = LiqeScorer(device="cuda")
    if not ctx["liqe"].available:
        raise RuntimeError("LIQE not available")


def s_liqe_infer(ctx):
    return ctx["liqe"].predict(_image(ctx)).get("status")


def s_topiq_load(ctx):
    from modules.topiq import TopiqScorer

    ctx["topiq"] = TopiqScorer(device="cuda")
    if not ctx["topiq"].available:
        raise RuntimeError("TOPIQ not available")


def s_topiq_infer(ctx):
    return ctx["topiq"].predict(_image(ctx)).get("status")


def s_arniqa_load(ctx):
    from modules.arniqa import ArniqaScorer

    ctx["arniqa"] = ArniqaScorer(device="cuda")
    if not ctx["arniqa"].available:
        raise RuntimeError("ARNIQA not available")


def s_arniqa_infer(ctx):
    return ctx["arniqa"].predict(_image(ctx)).get("status")


def s_musiq_init(ctx):
    from scripts.python.run_all_musiq_models import MultiModelMUSIQ

    ctx["musiq"] = MultiModelMUSIQ(musiq_engine="tensorflow")


def _musiq_load(name):
    def step(ctx):
        if not ctx["musiq"].load_model(name):
            raise RuntimeError(f"{name} failed to load")
    step.__name__ = f"s_{name}_load"
    return step


def _musiq_infer(name):
    def step(ctx):
        return ctx["musiq"].predict_quality(_image(ctx), name)
    step.__name__ = f"s_{name}_infer"
    return step


def s_host_create(ctx):
    from modules.engines.factory import create_production_scoring_host

    ctx["host"] = create_production_scoring_host()


def s_host_load(ctx):
    from modules.engines.factory import load_production_models

    ok, msg = load_production_models(ctx["host"])
    if not ok:
        raise RuntimeError(msg)


def s_host_infer(ctx):
    host = ctx["host"]
    prepared = host.preprocess_image(_image(ctx), output_dir=ctx["tmp"]) or _image(ctx)
    result = host.run_all_models(prepared, external_scores={}, logger=lambda *a, **k: None,
                                 write_metadata=False)
    return sorted((result.get("models") or {}).keys())


def s_keywords_load(ctx):
    from modules.tagging import KeywordScorer

    ctx["kw"] = KeywordScorer()
    ctx["kw"].load_model()


def s_keywords_infer(ctx):
    return len(ctx["kw"].predict(_image(ctx)) or [])


def s_caption_load(ctx):
    from modules.tagging import CaptionGenerator

    ctx["cap"] = CaptionGenerator()
    ctx["cap"].load_model()


def s_caption_infer(ctx):
    return len(ctx["cap"].generate(_image(ctx)) or "")


def s_scene_load(ctx):
    from modules import config
    from modules.scene_route import SceneClassifier

    backend = (config.get_config_section("scene_route") or {}).get("backend") or "siglip2_base"
    ctx["scene"] = SceneClassifier(backend=backend)
    ctx["scene"].load()
    return backend


def s_scene_infer(ctx):
    return ctx["scene"].classify(_pil(ctx)).__class__.__name__


def s_bird_load(ctx):
    from modules.bird_detection import BirdDetector

    ctx["bird"] = BirdDetector()
    ctx["bird"].load_model()


def s_bird_infer(ctx):
    return len(ctx["bird"].detect_boxes(_pil(ctx)) or [])


def s_bioclip_load(ctx):
    from modules.bird_species import BioCLIPClassifier

    ctx["bioclip"] = BioCLIPClassifier()
    ctx["bioclip"].load_model()


def s_mobilenet_load(ctx):
    from tensorflow.keras.applications import MobileNetV2

    ctx["mnv2"] = MobileNetV2(weights="imagenet", include_top=False, pooling="avg",
                              input_shape=(224, 224, 3))


def s_mobilenet_infer(ctx):
    import numpy as np

    return list(ctx["mnv2"].predict(np.zeros((1, 224, 224, 3), dtype="float32"), verbose=0).shape)


def s_l14_load(ctx):
    from modules.embedding_extractors import CullingEmbedder

    ctx["l14"] = CullingEmbedder("openclip_l14_laion2b_image")
    ctx["l14"].load()


def s_l14_infer(ctx):
    return len(ctx["l14"].embed([_pil(ctx)]))


def s_release(ctx):
    """Drop every loaded model, then ask each framework to give memory back."""
    import gc

    for key in [k for k in ctx if k not in ("tmp", "image")]:
        del ctx[key]
    gc.collect()
    torch = sys.modules.get("torch")
    if torch is not None and torch.cuda.is_available() and torch.cuda.is_initialized():
        torch.cuda.empty_cache()
    tf = sys.modules.get("tensorflow")
    if tf is not None:
        tf.keras.backend.clear_session()
    gc.collect()


def s_local_inference(ctx):
    """Keep every phase on this GPU, whatever ``gpu_runner`` says."""
    from modules.remote_gpu.client import mark_serving

    mark_serving()


def _phase_start(ctx, runner):
    """Load models the way a batch does: inside the scope that releases them (af-vgjkd)."""
    from modules.model_release import release_models_after

    ctx["phase"] = release_models_after(runner)
    ctx["phase"].__enter__()
    return runner


def s_phase_scoring(ctx):
    from modules.scoring import ScoringRunner

    # The same runner twice, as in the WebUI: the second load is the cost of releasing.
    ctx.setdefault("scoring_runner", ScoringRunner())
    runner = _phase_start(ctx, ctx["scoring_runner"])
    if not runner._init_shared_scorer(lambda *a, **k: None):
        raise RuntimeError(runner.status_message)
    ctx["host"] = runner.shared_scorer
    try:
        return s_host_infer(ctx)
    finally:
        del ctx["host"]


def s_phase_culling(ctx):
    import numpy as np

    from modules import clip_quality
    from modules.selection_runner import SelectionRunner

    engine = _phase_start(ctx, SelectionRunner())._service._cluster_engine
    clip_quality._prompt_matrices()  # loads CLIP through the text-search cache
    engine.load_model()
    return list(engine.model.predict(np.zeros((1, 224, 224, 3), dtype="float32"), verbose=0).shape)


def s_phase_keywords(ctx):
    from modules.tagging import CaptionGenerator, KeywordScorer, TaggingRunner

    runner = _phase_start(ctx, TaggingRunner())
    runner.scorer, runner.captioner = KeywordScorer(), CaptionGenerator()
    runner.scorer.load_model()
    runner.captioner.load_model()
    return len(runner.scorer.predict(_image(ctx)) or []) + len(runner.captioner.generate(_image(ctx)) or "")


def s_phase_species(ctx):
    from modules.bird_species import BioCLIPClassifier, BirdSpeciesRunner

    runner = _phase_start(ctx, BirdSpeciesRunner())
    runner.classifier = BioCLIPClassifier()
    runner.classifier.load_model()
    runner.classifier._ensure_detector()


def s_phase_end(ctx):
    ctx.pop("phase").__exit__(None, None, None)


_TORCH_SCORING = [
    ("liqe_load", s_liqe_load), ("liqe_infer", s_liqe_infer),
    ("topiq_load", s_topiq_load), ("topiq_infer", s_topiq_infer),
    ("arniqa_load", s_arniqa_load), ("arniqa_infer", s_arniqa_infer),
]
_TF_SCORING = [
    ("musiq_init", s_musiq_init),
    ("spaq_load", _musiq_load("spaq")), ("spaq_infer", _musiq_infer("spaq")),
    ("ava_load", _musiq_load("ava")), ("ava_infer", _musiq_infer("ava")),
]
_BASE = [("python_start", s_noop), ("import_numpy_pil", s_import_numpy_pil)]

_RELEASE = [("release", s_release)]

#: profile name -> ordered steps. Every profile runs in its own fresh process. Multi-model
#: profiles end with a release step, which shows whether unloading gives host RAM back.
PROFILES: dict[str, list] = {
    "baseline": list(_BASE),
    "scoring_torch_only": _BASE + [
        ("torch_import", s_torch_import), ("torch_cuda_init", s_torch_cuda_init),
        *_TORCH_SCORING, *_RELEASE,
    ],
    # MultiModelMUSIQ's module imports modules.liqe (torch) at import time; the per-step
    # torch_loaded flag shows whether this profile is really TensorFlow-only.
    "scoring_tf_only": _BASE + [
        ("tf_import", s_tf_import), ("tf_gpu_init", s_tf_gpu_init), *_TF_SCORING, *_RELEASE,
    ],
    # The production path: MultiModelMUSIQ() sets up TensorFlow's GPU first, then the
    # registry loads every active model (log order on 2026-11-29: TOPIQ, ARNIQA, SPAQ, AVA).
    "scoring_production": _BASE + [
        ("host_create", s_host_create), ("host_load", s_host_load), ("host_infer", s_host_infer),
        *_RELEASE,
    ],
    "scoring_torch_first": _BASE + [
        ("torch_import", s_torch_import), ("torch_cuda_init", s_torch_cuda_init),
        *_TORCH_SCORING,
        ("tf_import", s_tf_import), ("tf_gpu_init", s_tf_gpu_init),
        *_TF_SCORING, *_RELEASE,
    ],
    "scoring_tf_first": _BASE + [
        ("tf_import", s_tf_import), ("tf_gpu_init", s_tf_gpu_init),
        *_TF_SCORING,
        ("torch_import", s_torch_import), ("torch_cuda_init", s_torch_cuda_init),
        *_TORCH_SCORING, *_RELEASE,
    ],
    "keywords": _BASE + [
        ("torch_import", s_torch_import), ("torch_cuda_init", s_torch_cuda_init),
        ("keywords_load", s_keywords_load), ("keywords_infer", s_keywords_infer),
        ("caption_load", s_caption_load), ("caption_infer", s_caption_infer), *_RELEASE,
    ],
    "localization": _BASE + [
        ("torch_import", s_torch_import), ("torch_cuda_init", s_torch_cuda_init),
        ("scene_load", s_scene_load), ("scene_infer", s_scene_infer),
        ("bird_load", s_bird_load), ("bird_infer", s_bird_infer), *_RELEASE,
    ],
    "species": _BASE + [
        ("torch_import", s_torch_import), ("torch_cuda_init", s_torch_cuda_init),
        ("bioclip_load", s_bioclip_load), *_RELEASE,
    ],
    "culling": _BASE + [
        ("tf_import", s_tf_import), ("tf_gpu_init", s_tf_gpu_init),
        ("mobilenet_load", s_mobilenet_load), ("mobilenet_infer", s_mobilenet_infer),
        ("torch_import", s_torch_import), ("torch_cuda_init", s_torch_cuda_init),
        ("l14_load", s_l14_load), ("l14_infer", s_l14_infer), *_RELEASE,
    ],
    # The WebUI's own runners and release path, phase after phase. Torch memory should fall
    # back after every "_end". The repeated scoring cycles show the reload time and whether
    # host RSS grows with every reload.
    "phase_release": _BASE + [
        ("local_inference", s_local_inference),
        ("scoring", s_phase_scoring), ("scoring_end", s_phase_end),
        ("culling", s_phase_culling), ("culling_end", s_phase_end),
        ("keywords", s_phase_keywords), ("keywords_end", s_phase_end),
        ("species", s_phase_species), ("species_end", s_phase_end),
        *[step for n in range(2, 8)
          for step in ((f"scoring_{n}", s_phase_scoring), (f"scoring_{n}_end", s_phase_end))],
    ],
}


# --------------------------------------------------------------------------- child

def _watchdog(abort_kb: int, out_fh, profile: str, state: dict) -> None:
    while True:
        avail = parse_meminfo_available(_read("/proc/meminfo"))
        if avail is not None and avail < abort_kb:
            line = {"profile": profile, "step": state.get("step"), "status": "aborted_low_memory",
                    "t": time.time(), **measure()}
            out_fh.write(json.dumps(line) + "\n")
            out_fh.flush()
            os._exit(ABORT_EXIT)
        time.sleep(0.5)


def _synthetic_image(tmp: str) -> str:
    """A 1600x1067 JPEG of noise; memory use does not depend on image content."""
    import numpy as np
    from PIL import Image

    rng = np.random.default_rng(7)
    arr = rng.integers(0, 256, size=(1067, 1600, 3), dtype=np.uint8)
    path = os.path.join(tmp, "memory_profile_noise.jpg")
    Image.fromarray(arr).save(path, quality=90)
    return path


def run_profile(name: str, out_dir: Path, image: str | None, abort_free_mb: int) -> int:
    steps = PROFILES[name]
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="memprof_")
    try:
        return _run_steps(name, steps, out_dir, tmp, image, abort_free_mb)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _run_steps(name: str, steps, out_dir: Path, tmp: str, image: str | None, abort_free_mb: int) -> int:
    ctx: dict = {"tmp": tmp}
    state: dict = {"step": None}
    # "w": a rerun into the same --out replaces the profile, so --table never mixes two runs.
    with open(out_dir / f"{name}.jsonl", "w", encoding="utf-8") as out:
        threading.Thread(target=_watchdog, args=(abort_free_mb * 1024, out, name, state),
                         daemon=True).start()
        for step_name, fn in steps:
            state["step"] = step_name
            t0 = time.perf_counter()
            status, detail = "ok", None
            try:
                if step_name == "import_numpy_pil":
                    fn(ctx)
                    ctx["image"] = image or _synthetic_image(tmp)  # needs PIL
                else:
                    detail = fn(ctx)
            except Exception as exc:  # noqa: BLE001 — a failed step is a result, not a crash
                status, detail = "error", f"{type(exc).__name__}: {exc}"[:500]
            line = {"profile": name, "step": step_name, "status": status,
                    "seconds": round(time.perf_counter() - t0, 3),
                    "detail": detail if isinstance(detail, (str, int, float, list, type(None))) else str(detail),
                    "t": time.time(), **measure()}
            out.write(json.dumps(line) + "\n")
            out.flush()
            if status == "error" and step_name.endswith("_load"):
                break  # its _infer step cannot run; later steps would measure a partial stack
    return 0


# --------------------------------------------------------------------------- tables

def _mb(kb):
    return "" if kb is None else str(round(kb / 1024))


def render_tables(results: Path) -> str:
    """Per-profile step tables plus a one-line-per-profile summary, as Markdown."""
    out = ["| Profile | Steps | End RSS MB | Anon MB | File MB | PSS MB | Peak RSS (VmHWM) MB | RSS freed by release MB | GPU used MB | torch | TF |",
           "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|"]
    details = []
    for name in PROFILES:
        path = results / f"{name}.jsonl"
        if not path.exists():
            continue
        steps = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not steps:
            continue
        last = steps[-1]
        rel = next((i for i, s in enumerate(steps) if s["step"] == "release"), None)
        freed = (_mb(steps[rel - 1]["rss_kb"] - steps[rel]["rss_kb"])
                 if rel and steps[rel].get("rss_kb") and steps[rel - 1].get("rss_kb") else "")
        peak = max((s.get("hwm_kb") or 0) for s in steps)
        out.append(f"| {name} | {len(steps)} | {_mb(last.get('rss_kb'))} | {_mb(last.get('anon_kb'))} | "
                   f"{_mb(last.get('file_kb'))} | {_mb(last.get('pss_kb'))} | {_mb(peak)} | {freed} | "
                   f"{last.get('gpu_used_mb', '')} | {last.get('torch_loaded')} | {last.get('tf_loaded')} |")
        rows = [f"\n**{name}**\n", "| Step | Status | s | RSS MB | dRSS MB | Anon MB | File MB | GPU MB | dGPU MB |",
                "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
        prev = None
        for s in steps:
            d_rss = _mb(s["rss_kb"] - prev["rss_kb"]) if prev and s.get("rss_kb") and prev.get("rss_kb") else ""
            g, pg = s.get("gpu_used_mb"), (prev or {}).get("gpu_used_mb")
            d_gpu = (g - pg) if prev and g is not None and pg is not None else ""
            rows.append(f"| {s['step']} | {s['status']} | {s.get('seconds', '')} | {_mb(s.get('rss_kb'))} | {d_rss} | "
                        f"{_mb(s.get('anon_kb'))} | {_mb(s.get('file_kb'))} | {g if g is not None else ''} | {d_gpu} |")
            prev = s
        details.append("\n".join(rows))
    return "\n".join(out) + "\n" + "\n".join(details)


# --------------------------------------------------------------------------- parent

def _vm_avail_mb() -> int | None:
    kb = parse_meminfo_available(_read("/proc/meminfo"))
    return None if kb is None else kb // 1024


def _environment() -> dict:
    env: dict[str, object] = {"python": sys.version.split()[0]}
    try:
        from modules import config

        runner = config.get_config_section("gpu_runner") or {}
        env["gpu_runner_enabled"] = bool(runner.get("enabled"))
    except Exception as exc:  # noqa: BLE001
        env["config_error"] = str(exc)[:200]
    # Package metadata only: importing the frameworks here would itself cost GBs of RAM.
    from importlib import metadata

    for dist in ("torch", "tensorflow", "pyiqa", "transformers", "open_clip_torch", "ultralytics"):
        try:
            env[dist] = metadata.version(dist)
        except metadata.PackageNotFoundError:
            env[dist] = None
    env["gpu_used_mb_before"] = _gpu_used_mb()
    env["vm_avail_mb_before"] = _vm_avail_mb()
    return env


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Step-by-step host-RAM and VRAM profile of model loading (af-7qnf6).")
    ap.add_argument("--out", required=False, help="output directory for <profile>.jsonl files")
    ap.add_argument("--profiles", default=",".join(PROFILES), help="comma-separated profile names")
    ap.add_argument("--image", help="input image (default: synthetic noise JPEG)")
    ap.add_argument("--min-free-mb", type=int, default=6000,
                    help="do not start a profile below this VM MemAvailable")
    ap.add_argument("--abort-free-mb", type=int, default=800,
                    help="child exits itself below this VM MemAvailable")
    ap.add_argument("--timeout", type=int, default=1200, help="seconds per profile")
    ap.add_argument("--list", action="store_true", help="list profiles and steps, then exit")
    ap.add_argument("--table", metavar="DIR", help="print Markdown tables from a results directory, then exit")
    ap.add_argument("--run-profile", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    if args.list:
        for name, steps in PROFILES.items():
            print(f"{name}: {', '.join(s for s, _ in steps)}")
        return 0
    if args.table:
        print(render_tables(Path(args.table)))
        return 0
    if not args.out:
        ap.error("--out is required")
    out_dir = Path(args.out)

    if args.run_profile:
        return run_profile(args.run_profile, out_dir, args.image, args.abort_free_mb)

    names = [n.strip() for n in args.profiles.split(",") if n.strip()]
    unknown = [n for n in names if n not in PROFILES]
    if unknown:
        ap.error(f"unknown profile(s): {', '.join(unknown)}")
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {"started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "environment": _environment(), "profiles": {}}
    for name in names:
        avail = _vm_avail_mb()
        if avail is not None and avail < args.min_free_mb:
            summary["profiles"][name] = {"skipped": f"VM MemAvailable {avail} MB < {args.min_free_mb} MB"}
            print(f"{name}: skipped, VM MemAvailable {avail} MB < --min-free-mb {args.min_free_mb}")
            continue
        cmd = [sys.executable, str(Path(__file__).resolve()), "--run-profile", name,
               "--out", str(out_dir), "--abort-free-mb", str(args.abort_free_mb)]
        if args.image:
            cmd += ["--image", args.image]
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(cmd, timeout=args.timeout, capture_output=True, text=True)
            code, tail = proc.returncode, (proc.stderr or "").strip().splitlines()[-5:]
        except subprocess.TimeoutExpired:
            code, tail = "timeout", []
        summary["profiles"][name] = {"exit": code, "seconds": round(time.perf_counter() - t0, 1),
                                     "stderr_tail": tail}
        print(f"{name}: exit={code} in {summary['profiles'][name]['seconds']} s")
        time.sleep(5)  # let the driver release the previous process's memory
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
