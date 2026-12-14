"""Experiment 1 on the GPU host (RTX 3070):
1A: Facet D12 — Per-image torch.cuda.empty_cache() alternating B/P benchmark & exactness
1B: Facet Area E / af-vgjkd T-5 — Unload VRAM + glibc malloc_trim(0) RSS reclamation
1C: Facet Rank 15 — Isolated per-model VRAM, RSS, load time, and warm latency table
"""
from __future__ import annotations

import argparse
import ctypes
import gc
import glob
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path


def read_proc_mem() -> dict[str, int]:
    out: dict[str, int] = {}
    with open("/proc/self/status", encoding="utf-8") as fh:
        for line in fh:
            for key in ("VmRSS", "VmHWM", "RssAnon", "RssFile"):
                if line.startswith(key + ":"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        out[key] = int(parts[1]) // 1024  # MiB
    return out


def cuda_mem() -> dict[str, int]:
    import torch

    if not torch.cuda.is_available():
        return {}
    torch.cuda.synchronize()
    free, total = torch.cuda.mem_get_info()
    return {
        "alloc_mb": round(torch.cuda.memory_allocated() / 2**20),
        "reserved_mb": round(torch.cuda.memory_reserved() / 2**20),
        "peak_alloc_mb": round(torch.cuda.max_memory_allocated() / 2**20),
        "peak_reserved_mb": round(torch.cuda.max_memory_reserved() / 2**20),
        "device_free_mb": round(free / 2**20),
        "device_total_mb": round(total / 2**20),
    }


def load_torch_scoring_models(device):
    import pyiqa

    names = ["liqe", "topiq_nr", "arniqa", "musiq-spaq", "musiq-ava"]
    models = {}
    for n in names:
        models[n] = pyiqa.create_metric(n, device=device)
    return models


def run_1a_and_1b(images: list[str]) -> dict:
    import torch
    from PIL import Image
    import torchvision.transforms.functional as TF

    device = torch.device("cuda")
    snap_base = {"proc": read_proc_mem(), "cuda": cuda_mem()}

    t_load0 = time.perf_counter()
    models = load_torch_scoring_models(device)
    torch.cuda.synchronize()
    load_s = time.perf_counter() - t_load0

    # Pre-resize copies to 512px max edge (matching production scoring input size)
    # so disk decode is consistent across alternating passes.
    prepared_dir = Path("/tmp/gpu_exp1/prep512")
    prepared_dir.mkdir(parents=True, exist_ok=True)
    prep_paths: list[str] = []
    for p in images:
        out_p = prepared_dir / Path(p).name
        if not out_p.exists():
            im = Image.open(p).convert("RGB")
            im.thumbnail((512, 512), Image.Resampling.BICUBIC)
            im.save(out_p, format="JPEG", quality=85)
        prep_paths.append(str(out_p))

    def score_one(path: str) -> dict[str, float]:
        res = {}
        with torch.no_grad():
            for name, m in models.items():
                val = m(path)
                res[name] = float(val.item())
        return res

    # Warmup pass (discarded)
    for p in prep_paths[:3]:
        score_one(p)
    torch.cuda.synchronize()

    snap_warm = {"proc": read_proc_mem(), "cuda": cuda_mem()}

    # Alternating B (with per-image empty_cache) and P (without empty_cache): B P B P B P
    schedule = ["B", "P", "B", "P", "B", "P"]
    runs = []
    ref_scores: dict[str, dict[str, float]] = {}
    max_diff = 0.0

    for idx, arm in enumerate(schedule):
        if arm == "B":
            torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats()
        torch.cuda.synchronize()
        per_img_ms = []
        t0 = time.perf_counter()
        arm_scores = {}
        for p in prep_paths:
            if arm == "B":
                torch.cuda.empty_cache()
            ti = time.perf_counter()
            s = score_one(p)
            torch.cuda.synchronize()
            per_img_ms.append((time.perf_counter() - ti) * 1000.0)
            arm_scores[os.path.basename(p)] = s
        wall_s = time.perf_counter() - t0
        cm = cuda_mem()

        if idx == 0:
            ref_scores = arm_scores
        else:
            for k, v in arm_scores.items():
                for mname, val in v.items():
                    max_diff = max(max_diff, abs(val - ref_scores[k][mname]))

        runs.append({
            "run_idx": idx,
            "arm": arm,
            "wall_s": round(wall_s, 4),
            "ms_per_img_median": round(statistics.median(per_img_ms), 2),
            "ms_per_img_p95": round(sorted(per_img_ms)[int(0.95 * (len(per_img_ms) - 1))], 2),
            "peak_alloc_mb": cm["peak_alloc_mb"],
            "peak_reserved_mb": cm["peak_reserved_mb"],
        })

    b_walls = [r["wall_s"] for r in runs if r["arm"] == "B"]
    p_walls = [r["wall_s"] for r in runs if r["arm"] == "P"]
    ratio = statistics.median(p_walls) / statistics.median(b_walls)
    disjoint = max(p_walls) < min(b_walls)

    # Sub-experiment 1B: Unload + gc + empty_cache + malloc_trim(0)
    snap_before_unload = {"proc": read_proc_mem(), "cuda": cuda_mem()}
    for k in list(models.keys()):
        del models[k]
    del models
    gc.collect()
    torch.cuda.empty_cache()
    torch.cuda.synchronize()
    snap_after_unload = {"proc": read_proc_mem(), "cuda": cuda_mem()}

    trimmed = None
    try:
        libc = ctypes.CDLL(None)
        trimmed = int(libc.malloc_trim(0))
    except Exception as e:
        trimmed = f"error:{e}"
    snap_after_trim = {"proc": read_proc_mem(), "cuda": cuda_mem()}

    return {
        "n_images": len(prep_paths),
        "load_s": round(load_s, 3),
        "exp_1a_empty_cache": {
            "runs": runs,
            "B_median_s": round(statistics.median(b_walls), 4),
            "P_median_s": round(statistics.median(p_walls), 4),
            "P_over_B_ratio": round(ratio, 4),
            "speedup_pct": round((1.0 - ratio) * 100.0, 2),
            "disjoint_ranges": disjoint,
            "max_score_abs_diff": max_diff,
        },
        "exp_1b_unload_and_trim": {
            "baseline": snap_base,
            "after_warm": snap_warm,
            "before_unload": snap_before_unload,
            "after_unload_gc_empty_cache": snap_after_unload,
            "after_malloc_trim": snap_after_trim,
            "malloc_trim_ret": trimmed,
        },
    }


def run_single_model_profile(model_key: str, images: list[str]) -> dict:
    import torch
    from PIL import Image

    device = torch.device("cuda")
    base_proc = read_proc_mem()
    base_cuda = cuda_mem()
    torch.cuda.reset_peak_memory_stats()

    t0 = time.perf_counter()
    if model_key in ("liqe", "topiq_nr", "arniqa", "musiq-spaq", "musiq-ava"):
        import pyiqa

        m = pyiqa.create_metric(model_key, device=device)

        def infer(p):
            with torch.no_grad():
                return float(m(p).item())

    elif model_key == "clip_vit_b32":
        from transformers import CLIPModel, CLIPProcessor

        proc = CLIPProcessor.from_pretrained("openai/clip-vit-base-patch32", local_files_only=True)
        m = CLIPModel.from_pretrained("openai/clip-vit-base-patch32", local_files_only=True).to(device).eval()

        def infer(p):
            im = Image.open(p).convert("RGB")
            inp = proc(images=im, return_tensors="pt").to(device)
            with torch.no_grad():
                feat = m.get_image_features(**inp)
            feat = getattr(feat, "pooler_output", feat)  # newer transformers return a ModelOutput
            return int(feat.shape[-1])

    elif model_key == "siglip2_base":
        from transformers import AutoModel, AutoProcessor

        proc = AutoProcessor.from_pretrained("google/siglip2-base-patch16-224", local_files_only=True)
        m = AutoModel.from_pretrained("google/siglip2-base-patch16-224", local_files_only=True).to(device).eval()

        def infer(p):
            im = Image.open(p).convert("RGB")
            inp = proc(images=im, return_tensors="pt").to(device)
            with torch.no_grad():
                feat = m.get_image_features(**inp)
            feat = getattr(feat, "pooler_output", feat)  # newer transformers return a ModelOutput
            return int(feat.shape[-1])

    elif model_key == "bioclip_2":
        import open_clip

        m, _, preprocess = open_clip.create_model_and_transforms("hf-hub:imageomics/bioclip-2")
        m = m.to(device).eval()

        def infer(p):
            im = preprocess(Image.open(p).convert("RGB")).unsqueeze(0).to(device)
            with torch.no_grad():
                feat = m.encode_image(im)
            return int(feat.shape[-1])

    elif model_key == "blip_base":
        from transformers import BlipForConditionalGeneration, BlipProcessor

        proc = BlipProcessor.from_pretrained("Salesforce/blip-image-captioning-base", local_files_only=True)
        m = BlipForConditionalGeneration.from_pretrained("Salesforce/blip-image-captioning-base", local_files_only=True).to(device).eval()

        def infer(p):
            im = Image.open(p).convert("RGB")
            inp = proc(images=im, return_tensors="pt").to(device)
            with torch.no_grad():
                out = m.generate(**inp, max_new_tokens=30)
            return int(out.shape[-1])

    elif model_key == "bird_detect_v1":
        from huggingface_hub import hf_hub_download
        from ultralytics import YOLO

        w = hf_hub_download("synthet/bird-detect-v0", "bird_detect_v1.pt", local_files_only=True)
        m = YOLO(w)

        def infer(p):
            r = m.predict(p, imgsz=640, conf=0.25, device=0, verbose=False)
            return len(r[0].boxes)

    else:
        raise ValueError(f"Unknown model_key: {model_key}")

    torch.cuda.synchronize()
    load_s = time.perf_counter() - t0

    # 1 warmup + 10 timed inferences
    infer(images[0])
    torch.cuda.synchronize()
    times_ms = []
    for p in images[1:11]:
        ti = time.perf_counter()
        infer(p)
        torch.cuda.synchronize()
        times_ms.append((time.perf_counter() - ti) * 1000.0)

    end_proc = read_proc_mem()
    end_cuda = cuda_mem()

    return {
        "model": model_key,
        "load_s": round(load_s, 3),
        "ms_median": round(statistics.median(times_ms), 2),
        "ms_p95": round(sorted(times_ms)[int(0.95 * (len(times_ms) - 1))], 2),
        "rss_mb": end_proc.get("VmRSS"),
        "rss_delta_mb": (end_proc.get("VmRSS", 0) - base_proc.get("VmRSS", 0)),
        "peak_alloc_mb": end_cuda.get("peak_alloc_mb"),
        "peak_reserved_mb": end_cuda.get("peak_reserved_mb"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--images-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--single-model", default="")
    args = ap.parse_args()

    images = sorted(glob.glob(os.path.join(args.images_dir, "*.jpg")))
    if args.single_model:
        res = run_single_model_profile(args.single_model, images)
        print(json.dumps(res))
        return

    res_ab = run_1a_and_1b(images)
    models_1c = [
        "liqe",
        "topiq_nr",
        "arniqa",
        "musiq-spaq",
        "musiq-ava",
        "clip_vit_b32",
        "siglip2_base",
        "bioclip_2",
        "blip_base",
        "bird_detect_v1",
    ]
    profiles = []
    for mk in models_1c:
        p = subprocess.run(
            [sys.executable, __file__, "--images-dir", "/tmp/gpu_exp1/prep512", "--out", args.out, "--single-model", mk],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if p.returncode == 0:
            lines = [ln for ln in p.stdout.strip().splitlines() if ln.startswith("{")]
            if lines:
                profiles.append(json.loads(lines[-1]))
            else:
                profiles.append({"model": mk, "error": "no json", "stdout": p.stdout[-300:]})
        else:
            profiles.append({"model": mk, "error": p.stderr[-400:]})

    full = {
        "host": "RTX 3070 8 GB, image-scoring-gpu-shell",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        **res_ab,
        "exp_1c_per_model_profiles": profiles,
    }
    Path(args.out).write_text(json.dumps(full, indent=2), encoding="utf-8")
    print(json.dumps(full, indent=2))


if __name__ == "__main__":
    main()
