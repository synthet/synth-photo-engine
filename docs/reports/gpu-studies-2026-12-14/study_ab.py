"""GPU Studies A and B on the GPU host (RTX 3070 8 GB), torch scoring stack via pyiqa.

Study A: batch-size sweep (1..32) per model, fp32 and fp16 autocast: images/s, peak VRAM,
         and whether batched scores equal batch-1 scores.
Study B: precision (fp32 vs fp16 autocast vs bf16 autocast) at batch 1: latency, peak VRAM,
         and score agreement with fp32 (Spearman, Kendall, MAE, max abs).

Inputs are the pipeline's current scoring input (square 512 px, black padded, JPEG q85),
decoded once to tensors so the numbers isolate GPU work from file decoding.

Usage (in gpu-shell):
  python study_ab.py prep --photos-root <dir with camera/ and drone/ subfolders of JPEGs> --work /tmp/gpu_studies
  python study_ab.py run --work /tmp/gpu_studies --model liqe --out /tmp/gpu_studies/liqe.json
"""
from __future__ import annotations

import argparse
import contextlib
import glob
import json
import os
import statistics
import time
from pathlib import Path

from PIL import Image, ImageOps

CAMERA_DIRS = ["camera"]
DRONE_DIRS = ["drone"]


def _pick(files: list[str], n: int) -> list[str]:
    files = sorted(files)
    if len(files) <= n:
        return files
    step = len(files) / n
    return [files[int(i * step)] for i in range(n)]


def prep(args) -> None:
    root = Path(args.photos_root)
    work = Path(args.work) / "sq512"
    work.mkdir(parents=True, exist_ok=True)

    def jpgs(dirs):
        out = []
        for d in dirs:
            out += [p for p in glob.glob(str(root / d / "**" / "*"), recursive=True) if p.lower().endswith((".jpg", ".jpeg"))]
        return out

    chosen = [("camera", p) for p in _pick(jpgs(CAMERA_DIRS), args.n_camera)]
    chosen += [("drone", p) for p in _pick(jpgs(DRONE_DIRS), args.n_drone)]

    meta = []
    for i, (kind, src) in enumerate(chosen, 1):
        im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
        w, h = im.size
        inside = im.copy()
        inside.thumbnail((512, 512), Image.Resampling.BICUBIC)
        sq = Image.new("RGB", (512, 512), (0, 0, 0))
        sq.paste(inside, ((512 - inside.width) // 2, (512 - inside.height) // 2))
        name = f"s{i:03d}.jpg"
        sq.save(work / name, format="JPEG", quality=85)
        meta.append({"id": name, "kind": kind, "orient": "portrait" if h > w else ("landscape" if w > h else "square"),
                     "orig_mp": round(w * h / 1e6, 1)})
    (Path(args.work) / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    kinds = {}
    for m in meta:
        kinds[f"{m['kind']}/{m['orient']}"] = kinds.get(f"{m['kind']}/{m['orient']}", 0) + 1
    print(json.dumps({"n": len(meta), "groups": kinds}))


def _stats(a: list[float], b: list[float]) -> dict:
    from scipy.stats import kendalltau, spearmanr

    d = [x - y for x, y in zip(a, b)]
    ad = sorted(abs(x) for x in d)
    return {
        "spearman": round(float(spearmanr(a, b).statistic), 5),
        "kendall": round(float(kendalltau(a, b).statistic), 5),
        "bias": round(sum(d) / len(d), 5),
        "mae": round(sum(ad) / len(ad), 5),
        "p95_abs": round(ad[int(0.95 * (len(ad) - 1))], 5),
        "max_abs": round(ad[-1], 5),
    }


def run(args) -> None:
    import pyiqa
    import torch
    from torchvision.transforms.functional import to_tensor

    work = Path(args.work)
    meta = json.loads((work / "meta.json").read_text(encoding="utf-8"))
    cpu = torch.stack([to_tensor(Image.open(work / "sq512" / m["id"]).convert("RGB")) for m in meta])
    dev = torch.device("cuda")
    x_all = cpu.to(dev)
    n = x_all.shape[0]

    t0 = time.perf_counter()
    metric = pyiqa.create_metric(args.model, device=dev)
    torch.cuda.synchronize()
    load_s = time.perf_counter() - t0

    def ctx(prec):
        if prec == "fp32":
            return contextlib.nullcontext()
        return torch.autocast(device_type="cuda", dtype=torch.float16 if prec == "fp16" else torch.bfloat16)

    def score_all(prec: str, bs: int) -> tuple[list[float], float, int]:
        """Score every image at batch size bs; returns scores, ms per image, peak alloc MiB."""
        with torch.no_grad(), ctx(prec):
            metric(x_all[: min(bs, n)])  # warm-up at this shape
        torch.cuda.synchronize()
        torch.cuda.reset_peak_memory_stats()
        out: list[float] = []
        t = time.perf_counter()
        with torch.no_grad(), ctx(prec):
            for i in range(0, n, bs):
                out += [float(v) for v in metric(x_all[i : i + bs]).float().reshape(-1).tolist()]
        torch.cuda.synchronize()
        ms = (time.perf_counter() - t) * 1000.0 / n
        return out, ms, round(torch.cuda.max_memory_allocated() / 2**20)

    res: dict = {"model": args.model, "n_images": n, "load_s": round(load_s, 2), "study_b": {}, "study_a": {}}

    # Study B: batch 1, three precisions, 3 repeats for latency.
    ref = None
    for prec in ["fp32", "fp16", "bf16"]:
        try:
            runs = [score_all(prec, 1) for _ in range(3)]
            scores = runs[0][0]
            entry = {
                "ms_per_img_median": round(statistics.median(r[1] for r in runs), 2),
                "peak_alloc_mb": max(r[2] for r in runs),
                "repeat_max_abs": round(max(abs(a - b) for r in runs[1:] for a, b in zip(r[0], scores)), 6),
                "nan_count": sum(1 for s in scores if s != s),
            }
            if prec == "fp32":
                ref = scores
                entry["score_mean"] = round(sum(scores) / n, 4)
                entry["score_range"] = [round(min(scores), 4), round(max(scores), 4)]
            elif entry["nan_count"] == 0:
                entry["vs_fp32"] = _stats(scores, ref)
            res["study_b"][prec] = entry
        except Exception as e:  # record and continue
            res["study_b"][prec] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
            torch.cuda.empty_cache()

    # Study A: batch sweep, fp32 and fp16.
    for prec in ["fp32", "fp16"]:
        base = None
        res["study_a"][prec] = {}
        for bs in [1, 2, 4, 8, 16, 32]:
            try:
                scores, ms, peak = score_all(prec, bs)
                if bs == 1:
                    base = scores
                res["study_a"][prec][str(bs)] = {
                    "ms_per_img": round(ms, 2),
                    "img_per_s": round(1000.0 / ms, 1),
                    "peak_alloc_mb": peak,
                    "max_abs_vs_bs1": round(max(abs(a - b) for a, b in zip(scores, base)), 6),
                }
            except torch.cuda.OutOfMemoryError:
                res["study_a"][prec][str(bs)] = {"error": "OOM"}
                torch.cuda.empty_cache()
                break
            except Exception as e:
                res["study_a"][prec][str(bs)] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
                torch.cuda.empty_cache()
                break

    res["torch"] = torch.__version__
    res["pyiqa"] = getattr(pyiqa, "__version__", "?")
    res["gpu"] = torch.cuda.get_device_name(0)
    Path(args.out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prep")
    p.add_argument("--photos-root", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--n-camera", type=int, default=40)
    p.add_argument("--n-drone", type=int, default=20)
    r = sub.add_parser("run")
    r.add_argument("--work", required=True)
    r.add_argument("--model", required=True)
    r.add_argument("--out", required=True)
    a = ap.parse_args()
    prep(a) if a.cmd == "prep" else run(a)


if __name__ == "__main__":
    main()
