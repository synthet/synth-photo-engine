"""Experiment 2 on the GPU host (RTX 3070):
Pipeline #570 Scoring Inputs — Isolated GPU latency, VRAM, and padding-vs-JPEG decomposition
Compares square512_jpg85, inside512_jpg85, square512_png, inside512_png on real wildlife images
across the 5-model torch scoring stack (liqe, topiq_nr, arniqa, musiq-spaq, musiq-ava).
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import statistics
import time
from pathlib import Path

from PIL import Image, ImageOps
from scipy.stats import kendalltau, spearmanr


def make_variants(images: list[str], out_root: Path) -> list[dict]:
    variants = ["square512_jpg85", "inside512_jpg85", "square512_png", "inside512_png"]
    for v in variants:
        (out_root / v).mkdir(parents=True, exist_ok=True)

    meta = []
    for src in images:
        stem = Path(src).stem
        im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
        w, h = im.size
        orient = "portrait" if h > w else ("landscape" if w > h else "square")

        # Inside-fit 512 long edge (no upscale)
        inside = im.copy()
        inside.thumbnail((512, 512), Image.Resampling.BICUBIC)

        # Square 512 black-padded canvas
        sq = Image.new("RGB", (512, 512), (0, 0, 0))
        ox = (512 - inside.width) // 2
        oy = (512 - inside.height) // 2
        sq.paste(inside, (ox, oy))

        paths = {
            "square512_jpg85": str(out_root / "square512_jpg85" / f"{stem}.jpg"),
            "inside512_jpg85": str(out_root / "inside512_jpg85" / f"{stem}.jpg"),
            "square512_png": str(out_root / "square512_png" / f"{stem}.png"),
            "inside512_png": str(out_root / "inside512_png" / f"{stem}.png"),
        }
        sq.save(paths["square512_jpg85"], format="JPEG", quality=85)
        inside.save(paths["inside512_jpg85"], format="JPEG", quality=85)
        sq.save(paths["square512_png"], format="PNG")
        inside.save(paths["inside512_png"], format="PNG")

        meta.append({
            "id": stem,
            "orig_w": w,
            "orig_h": h,
            "orient": orient,
            "inside_w": inside.width,
            "inside_h": inside.height,
            "paths": paths,
        })
    return meta


def compare_arrays(a: list[float], b: list[float]) -> dict:
    diffs = [x - y for x, y in zip(a, b)]
    abs_diffs = sorted(abs(d) for d in diffs)
    sp = float(spearmanr(a, b).statistic)
    kt = float(kendalltau(a, b).statistic)
    return {
        "n": len(a),
        "spearman": round(sp, 5),
        "kendall": round(kt, 5),
        "bias_a_minus_b": round(sum(diffs) / len(diffs), 5),
        "mae": round(sum(abs_diffs) / len(abs_diffs), 5),
        "p95_abs": round(abs_diffs[int(0.95 * (len(abs_diffs) - 1))], 5),
        "max_abs": round(abs_diffs[-1], 5),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--images-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    import pyiqa
    import torch

    images = sorted(glob.glob(os.path.join(args.images_dir, "*.jpg")))
    work = Path("/tmp/gpu_exp2/variants")
    meta = make_variants(images, work)

    device = torch.device("cuda")
    model_names = ["liqe", "topiq_nr", "arniqa", "musiq-spaq", "musiq-ava"]
    variants = ["square512_jpg85", "inside512_jpg85", "square512_png", "inside512_png"]

    scores: dict[str, dict[str, list[float]]] = {m: {v: [] for v in variants} for m in model_names}
    perf: dict[str, dict[str, dict]] = {m: {} for m in model_names}

    for mname in model_names:
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats()
        m = pyiqa.create_metric(mname, device=device)
        torch.cuda.synchronize()

        for v in variants:
            # 2 warmups
            with torch.no_grad():
                for item in meta[:2]:
                    _ = m(item["paths"][v])
            torch.cuda.synchronize()
            torch.cuda.reset_peak_memory_stats()

            ms_list = []
            vals = []
            with torch.no_grad():
                for item in meta:
                    t0 = time.perf_counter()
                    val = float(m(item["paths"][v]).item())
                    torch.cuda.synchronize()
                    ms_list.append((time.perf_counter() - t0) * 1000.0)
                    vals.append(val)
            scores[mname][v] = vals
            perf[mname][v] = {
                "ms_median": round(statistics.median(ms_list), 2),
                "ms_p95": round(sorted(ms_list)[int(0.95 * (len(ms_list) - 1))], 2),
                "peak_alloc_mb": round(torch.cuda.max_memory_allocated() / 2**20),
                "peak_reserved_mb": round(torch.cuda.max_memory_reserved() / 2**20),
            }

        del m
        torch.cuda.empty_cache()

    comparisons = {}
    orient_counts = {}
    for item in meta:
        orient_counts[item["orient"]] = orient_counts.get(item["orient"], 0) + 1

    for mname in model_names:
        comparisons[mname] = {
            "inside_jpg_vs_square_jpg": compare_arrays(scores[mname]["inside512_jpg85"], scores[mname]["square512_jpg85"]),
            "pure_jpeg_effect_square_png_vs_jpg": compare_arrays(scores[mname]["square512_png"], scores[mname]["square512_jpg85"]),
            "pure_padding_effect_inside_png_vs_square_png": compare_arrays(scores[mname]["inside512_png"], scores[mname]["square512_png"]),
            "pure_jpeg_effect_inside_png_vs_jpg": compare_arrays(scores[mname]["inside512_png"], scores[mname]["inside512_jpg85"]),
        }

    out = {
        "host": "RTX 3070 8 GB, image-scoring-gpu-shell",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "n_images": len(meta),
        "orient_counts": orient_counts,
        "perf": perf,
        "comparisons": comparisons,
    }
    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
