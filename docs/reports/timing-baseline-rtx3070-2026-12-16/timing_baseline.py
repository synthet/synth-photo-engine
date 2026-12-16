"""Timing baseline for GitHub #416: p50/p95 latency and peak VRAM per model and decode route.

Read-only on photos; no database. Run in gpu-shell, with no other GPU job:
    python timing_baseline.py --photos /mnt/d/Photos --work /tmp/gpu416 --out results.json

Cohort: NEFs drawn with a fixed seed, the same number per camera folder. Each model runs in its own
process: load, 5 warm-up photos, then ``--runs`` passes over all its inputs. Latency is wall time per
photo from the prepared JPEG on disk to the result on the CPU, with a CUDA sync before each stop.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path

CAMERAS = ("D300", "D90", "Z6ii", "Z8")
PYIQA = ("liqe", "topiq_nr", "arniqa")
MODELS = ("bird_detect_v1", "rtmdet_tiny_cpu", *PYIQA, "musiq_spaq_tf", "musiq_ava_tf", "bioclip_2", "clip_vit_b32", "blip_base")
WARMUP = 5


def stats(ms: list[float]) -> dict:
    s = sorted(ms)
    return {"n": len(s), "p50_ms": round(statistics.median(s), 2), "p95_ms": round(s[int(0.95 * (len(s) - 1))], 2),
            "mean_ms": round(statistics.fmean(s), 2)}


def passes(fn, items, runs: int, sync=lambda: None) -> dict:
    for item in items[:WARMUP]:
        fn(item)
    sync()
    per_run, everything = [], []
    for _ in range(runs):
        ms = []
        for item in items:
            t = time.perf_counter()
            fn(item)
            sync()
            ms.append((time.perf_counter() - t) * 1000)
        per_run.append(stats(ms))
        everything += ms
    p50 = [r["p50_ms"] for r in per_run]
    return {**stats(everything), "runs": per_run, "p50_spread_pct": round(100 * (max(p50) - min(p50)) / min(p50), 1)}


def draw(photos: Path, per_camera: int, seed: int) -> list[str]:
    rng, out = random.Random(seed), []
    for camera in CAMERAS:
        files = sorted(str(p) for p in (photos / camera).rglob("*") if p.suffix.lower() == ".nef")
        out += sorted(rng.sample(files, per_camera))
    return out


def decode_stage(paths: list[str], runs: int, rawpy_per_camera: int) -> dict:
    import rawpy

    from modules.thumbnails import _exiftool_embedded_jpeg

    def rawpy_full(p):
        with rawpy.imread(p) as raw:
            return raw.postprocess(use_camera_wb=True, bright=1.0, user_sat=None)

    each = len(paths) // len(CAMERAS)
    subset = [p for c in range(len(CAMERAS)) for p in paths[c * each : c * each + rawpy_per_camera]]
    routes = {"raw_jpgfromraw": (lambda p: _exiftool_embedded_jpeg(p, "-JpgFromRaw", 1000), paths),
              "raw_preview": (lambda p: _exiftool_embedded_jpeg(p, "-PreviewImage", 1000), paths),
              "rawpy": (rawpy_full, subset)}
    report = {}
    for name, (fn, items) in routes.items():
        results: dict[str, bool] = {}
        for p in items:  # untimed pass: finds files this route can't decode, and fills the page cache
            try:
                results[p] = fn(p) is not None
            except Exception:  # noqa: BLE001 - an undecodable file is a result, not a crash
                results[p] = False
        report[name] = passes(fn, [p for p in items if results[p]], runs)
        report[name]["ok"], report[name]["tried"] = sum(results.values()), len(results)
        by_camera = {}
        for c, camera in enumerate(CAMERAS):
            mine = paths[c * each : (c + 1) * each]
            by_camera[camera] = f"{sum(results.get(p, False) for p in mine)}/{sum(p in results for p in mine)}"
        report[name]["ok_by_camera"] = by_camera
        print("decode", name, json.dumps({k: v for k, v in report[name].items() if k != "runs"}), flush=True)
    return report


def square512(img, path: Path) -> None:
    from PIL import Image

    img = img.copy()
    img.thumbnail((512, 512), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (512, 512))
    canvas.paste(img, ((512 - img.width) // 2, (512 - img.height) // 2))
    canvas.save(path, "JPEG", quality=85)


def prepare(paths: list[str], work: Path) -> dict:
    """Upright renditions: ``r1024`` (long edge), ``frame`` and ``crop`` (512 px padded squares)."""
    from huggingface_hub import hf_hub_download
    from PIL import Image
    from ultralytics import YOLO

    from modules.thumbnails import open_oriented_for_ml

    for name in ("r1024", "frame", "crop"):
        (work / name).mkdir(parents=True, exist_ok=True)
    detector = YOLO(hf_hub_download("synthet/bird-detect-v0", "bird_detect_v1.pt", local_files_only=True))
    ok = boxes = 0
    for i, p in enumerate(paths):
        try:
            img = open_oriented_for_ml(p).convert("RGB")
        except Exception:  # noqa: BLE001
            continue
        ok += 1
        square512(img, work / "frame" / f"{i:04d}.jpg")
        small = img.copy()
        small.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        small.save(work / "r1024" / f"{i:04d}.jpg", "JPEG", quality=90)
        found = detector.predict(small, imgsz=640, conf=0.25, device=0, verbose=False)[0].boxes
        if len(found):
            boxes += 1
            x0, y0, x1, y1 = found.xyxy[int(found.conf.argmax())].tolist()
            k = img.width / small.width
            px, py = 0.1 * (x1 - x0), 0.1 * (y1 - y0)
            box = (max(0, (x0 - px) * k), max(0, (y0 - py) * k), min(img.width, (x1 + px) * k), min(img.height, (y1 + py) * k))
            square512(img.crop(tuple(int(v) for v in box)), work / "crop" / f"{i:04d}.jpg")
    return {"renditions": ok, "with_subject_crop": boxes}


def profile(key: str, work: Path, runs: int) -> dict:
    from PIL import Image

    inputs = {"r1024": sorted(str(p) for p in (work / "r1024").glob("*.jpg"))}
    sync, peak = (lambda: None), (lambda: None)
    start = time.perf_counter()
    if key.endswith("_tf"):
        import tensorflow as tf

        from scripts.python.run_all_musiq_models import MultiModelMUSIQ

        name = key.split("_")[1]
        with contextlib.redirect_stdout(sys.stderr):
            scorer = MultiModelMUSIQ()
            if not scorer.load_model(name):
                raise RuntimeError(f"{name} did not load")
        if scorer.model_types.get(name) == "pyiqa" or scorer.device != "/GPU:0":
            raise RuntimeError("expected MUSIQ on TensorFlow on the GPU")

        def infer(p):
            if scorer.predict_quality(p, name) is None:
                raise RuntimeError("no score")

        def peak():
            return round(tf.config.experimental.get_memory_info("GPU:0")["peak"] / 2**20)
    elif key == "rtmdet_tiny_cpu":
        import numpy as np
        import onnxruntime as ort

        session = ort.InferenceSession("/app/models/rtmdet_tiny_coco.onnx", providers=["CPUExecutionProvider"])
        spec = session.get_inputs()[0]
        size = [d if isinstance(d, int) else 640 for d in spec.shape[2:]]

        def infer(p):
            x = np.asarray(Image.open(p).convert("RGB").resize((size[1], size[0])), dtype=np.float32)
            session.run(None, {spec.name: ((x - 114.0) / 58.0).transpose(2, 0, 1)[None]})
    else:
        import torch

        sync = torch.cuda.synchronize

        def peak():
            return round(torch.cuda.max_memory_allocated() / 2**20)

        if key in PYIQA:
            import pyiqa

            metric = pyiqa.create_metric(key, device=torch.device("cuda"))
            inputs = {name: sorted(str(p) for p in (work / name).glob("*.jpg")) for name in ("frame", "crop")}

            def infer(p):
                with torch.no_grad():
                    return float(metric(p).item())
        elif key == "bird_detect_v1":
            from huggingface_hub import hf_hub_download
            from ultralytics import YOLO

            model = YOLO(hf_hub_download("synthet/bird-detect-v0", "bird_detect_v1.pt", local_files_only=True))

            def infer(p):
                return len(model.predict(p, imgsz=640, conf=0.25, device=0, verbose=False)[0].boxes)
        elif key == "bioclip_2":
            import open_clip

            model, _, pre = open_clip.create_model_and_transforms("hf-hub:imageomics/bioclip-2")
            model = model.to("cuda").eval()

            def infer(p):
                with torch.no_grad():
                    return model.encode_image(pre(Image.open(p).convert("RGB")).unsqueeze(0).to("cuda")).cpu()
        elif key == "clip_vit_b32":
            from transformers import CLIPModel, CLIPProcessor

            repo = "openai/clip-vit-base-patch32"
            proc = CLIPProcessor.from_pretrained(repo, local_files_only=True)
            model = CLIPModel.from_pretrained(repo, local_files_only=True).to("cuda").eval()

            def infer(p):
                with torch.no_grad():
                    out = model.get_image_features(**proc(images=Image.open(p).convert("RGB"), return_tensors="pt").to("cuda"))
                return getattr(out, "pooler_output", out).cpu()
        elif key == "blip_base":
            from transformers import BlipForConditionalGeneration, BlipProcessor

            repo = "Salesforce/blip-image-captioning-base"
            proc = BlipProcessor.from_pretrained(repo, local_files_only=True)
            model = BlipForConditionalGeneration.from_pretrained(repo, local_files_only=True).to("cuda").eval()

            def infer(p):
                with torch.no_grad():
                    return model.generate(**proc(images=Image.open(p).convert("RGB"), return_tensors="pt").to("cuda"), max_new_tokens=30).cpu()
        else:
            raise ValueError(key)
    sync()
    load_s = time.perf_counter() - start
    if key.endswith("_tf"):
        inputs = {"frame": sorted(str(p) for p in (work / "frame").glob("*.jpg"))}
    first = time.perf_counter()
    infer(next(iter(inputs.values()))[0])
    sync()
    first_ms = (time.perf_counter() - first) * 1000
    out = {"model": key, "load_s": round(load_s, 2), "first_call_ms": round(first_ms, 1),
           "inputs": {name: passes(infer, items, runs, sync) for name, items in inputs.items() if items}}
    out["peak_vram_mib"] = peak()
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--photos", default="/mnt/d/Photos")
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-camera", type=int, default=50)
    ap.add_argument("--rawpy-per-camera", type=int, default=10)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--seed", type=int, default=416)
    ap.add_argument("--model", default="", help="internal: profile one model in this process")
    ap.add_argument("--decode-only", action="store_true", help="redo the decode part of an existing --out file")
    args = ap.parse_args()
    work, out = Path(args.work), Path(args.out)
    if args.model:
        print("RESULT " + json.dumps(profile(args.model, work, args.runs)))
        return 0

    paths = draw(Path(args.photos), args.per_camera, args.seed)
    if args.decode_only:
        report = json.loads(out.read_text(encoding="utf-8"))
        report["decode"] = decode_stage(paths, args.runs, args.rawpy_per_camera)
        report["decode_rerun"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return 0

    gpu = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.used,driver_version", "--format=csv,noheader"],
                         capture_output=True, text=True).stdout.strip()
    report = {"gpu": gpu, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "seed": args.seed,
              "photos": len(paths), "per_camera": args.per_camera, "runs": args.runs, "warmup": WARMUP, "models": {}}

    def save():
        out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    report["prepared"] = prepare(paths, work)
    print("prepared", report["prepared"], flush=True)
    save()
    for key in MODELS:
        done = subprocess.run([sys.executable, __file__, "--work", args.work, "--out", args.out, "--runs", str(args.runs), "--model", key],
                              capture_output=True, text=True)
        line = next((ln for ln in done.stdout.splitlines() if ln.startswith("RESULT ")), None)
        report["models"][key] = json.loads(line[7:]) if done.returncode == 0 and line else {"error": done.stderr[-600:], "exit": done.returncode}
        print(key, json.dumps(report["models"][key])[:400], flush=True)
        save()
    report["decode"] = decode_stage(paths, args.runs, args.rawpy_per_camera)
    report["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    save()
    return 1 if any("error" in m for m in report["models"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
