"""Torch-only scoring stack memory, with pyiqa MUSIQ in place of TF Hub (af-ihsm8, #904 T-2).

Uses T-1's step profiler (scripts/research/memory_profile/step_profile.py) unchanged and adds one
profile, scoring_torch_musiq: torch import, CUDA context, LIQE / TOPIQ / ARNIQA (as T-1's
scoring_torch_only), then pyiqa musiq-spaq and musiq-ava. scoring_torch_only runs again as the
same-day control. Each profile runs in a fresh process; run it in image-scoring-gpu-shell while
nothing is scoring:

    python scripts/research/torch_engine/mem_profile.py --out .agent/scratch/torch_engine/memory
    python scripts/research/torch_engine/mem_profile.py --table .agent/scratch/torch_engine/memory
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "memory_profile"))
import step_profile as sp  # noqa: E402


def _pyiqa_load(name: str, arch: str):
    def step(ctx):
        import pyiqa
        import torch

        ctx[name] = pyiqa.create_metric(arch, device=torch.device("cuda"), as_loss=False)
    return step


def _pyiqa_infer(name: str):
    def step(ctx):
        import torch

        with torch.no_grad():
            return float(ctx[name](ctx["image"]).reshape(-1)[0])
    return step


sp.PROFILES["scoring_torch_musiq"] = sp._BASE + [
    ("torch_import", sp.s_torch_import), ("torch_cuda_init", sp.s_torch_cuda_init),
    *sp._TORCH_SCORING,
    ("musiq_spaq_pyiqa_load", _pyiqa_load("musiq_spaq", "musiq-spaq")),
    ("musiq_spaq_pyiqa_infer", _pyiqa_infer("musiq_spaq")),
    ("musiq_ava_pyiqa_load", _pyiqa_load("musiq_ava", "musiq-ava")),
    ("musiq_ava_pyiqa_infer", _pyiqa_infer("musiq_ava")),
    *sp._RELEASE,
]
DEFAULT = ("scoring_torch_only", "scoring_torch_musiq")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path)
    ap.add_argument("--profiles", default=",".join(DEFAULT))
    ap.add_argument("--image", help="input image (default: T-1's synthetic 1600x1067 noise JPEG)")
    ap.add_argument("--min-free-mb", type=int, default=6000)
    ap.add_argument("--abort-free-mb", type=int, default=800)
    ap.add_argument("--timeout", type=int, default=1200)
    ap.add_argument("--table", type=Path, help="print Markdown tables from a results directory")
    ap.add_argument("--run-profile", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.table:
        print(sp.render_tables(args.table))
        return 0
    if not args.out:
        ap.error("--out is required")
    if args.run_profile:
        return sp.run_profile(args.run_profile, args.out, args.image, args.abort_free_mb)
    args.out.mkdir(parents=True, exist_ok=True)
    summary = {"started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "environment": sp._environment(), "profiles": {}}
    for name in [n.strip() for n in args.profiles.split(",") if n.strip()]:
        avail = sp._vm_avail_mb()
        if avail is not None and avail < args.min_free_mb:
            summary["profiles"][name] = {"skipped": f"VM MemAvailable {avail} MB < {args.min_free_mb} MB"}
            continue
        cmd = [sys.executable, str(Path(__file__).resolve()), "--run-profile", name, "--out", str(args.out),
               "--abort-free-mb", str(args.abort_free_mb)] + (["--image", args.image] if args.image else [])
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(cmd, timeout=args.timeout, capture_output=True, text=True)
            code, tail = proc.returncode, (proc.stderr or "").strip().splitlines()[-5:]
        except subprocess.TimeoutExpired:
            code, tail = "timeout", []
        summary["profiles"][name] = {"exit": code, "seconds": round(time.perf_counter() - t0, 1), "stderr_tail": tail}
        print(f"{name}: exit={code}")
        time.sleep(5)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
