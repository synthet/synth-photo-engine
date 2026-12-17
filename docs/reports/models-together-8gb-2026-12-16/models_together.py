"""Which models fit together on an 8 GB GPU (GitHub #416): VRAM and latency per model set.

Read-only, no database. Needs the ``frame`` and ``r1024`` folders that
docs/reports/timing-baseline-rtx3070-2026-12-16/timing_baseline.py prepares. In gpu-shell, with no other GPU job:
    python models_together.py --work /tmp/gpu416 --out results.json

Every repeat of every set is a new process: load the models one by one, warm up, then send each photo
through all of them in turn. The single-model sets give the latency to compare with.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

SINGLE = ("yolo", "bioclip", "liqe", "topiq_nr", "arniqa", "musiq-spaq", "musiq-ava", "spaq_tf", "ava_tf", "clip", "blip")
SETS = {
    **{name: (name,) for name in SINGLE},
    "localization+species": ("yolo", "bioclip"),
    "scoring_today": ("liqe", "topiq_nr", "arniqa", "spaq_tf", "ava_tf"),
    "scoring_torch": ("liqe", "topiq_nr", "arniqa", "musiq-spaq", "musiq-ava"),
    "keywords": ("clip", "blip"),
    "all_torch": ("yolo", "bioclip", "liqe", "topiq_nr", "arniqa", "musiq-spaq", "musiq-ava", "clip", "blip"),
    "all_today": ("yolo", "bioclip", "liqe", "topiq_nr", "arniqa", "spaq_tf", "ava_tf", "clip", "blip"),
}
WARMUP = 5
MIB = 2**20


def build(key: str, shared: dict):
    """Return (input folder, function from a photo path to a result on the CPU)."""
    import torch
    from PIL import Image

    if key.endswith("_tf"):
        from scripts.python.run_all_musiq_models import MultiModelMUSIQ

        name = key.split("_")[0]
        with contextlib.redirect_stdout(sys.stderr):
            scorer = shared.setdefault("tf", MultiModelMUSIQ())
            if not scorer.load_model(name):
                raise RuntimeError(f"{name} did not load")
        if scorer.model_types.get(name) == "pyiqa" or scorer.device != "/GPU:0":
            raise RuntimeError("expected MUSIQ on TensorFlow on the GPU")

        def tf_score(p):
            if scorer.predict_quality(p, name) is None:
                raise RuntimeError("no score")

        return "frame", tf_score
    if key == "yolo":
        from huggingface_hub import hf_hub_download
        from ultralytics import YOLO

        yolo = YOLO(hf_hub_download("synthet/bird-detect-v0", "bird_detect_v1.pt", local_files_only=True)).to("cuda")
        return "r1024", lambda p: len(yolo.predict(p, imgsz=640, conf=0.25, device=0, verbose=False)[0].boxes)
    if key == "bioclip":
        import open_clip

        bio, _, pre = open_clip.create_model_and_transforms("hf-hub:imageomics/bioclip-2")
        bio = bio.to("cuda").eval()
        return "r1024", lambda p: bio.encode_image(pre(Image.open(p).convert("RGB")).unsqueeze(0).to("cuda")).cpu()
    if key == "clip":
        from transformers import CLIPModel, CLIPProcessor

        repo = "openai/clip-vit-base-patch32"
        clip_proc = CLIPProcessor.from_pretrained(repo, local_files_only=True)
        clip = CLIPModel.from_pretrained(repo, local_files_only=True).to("cuda").eval()

        def clip_image(p):
            out = clip.get_image_features(**clip_proc(images=Image.open(p).convert("RGB"), return_tensors="pt").to("cuda"))
            return getattr(out, "pooler_output", out).cpu()

        return "r1024", clip_image
    if key == "blip":
        from transformers import BlipForConditionalGeneration, BlipProcessor

        repo = "Salesforce/blip-image-captioning-base"
        blip_proc = BlipProcessor.from_pretrained(repo, local_files_only=True)
        blip = BlipForConditionalGeneration.from_pretrained(repo, local_files_only=True).to("cuda").eval()
        return "r1024", lambda p: blip.generate(
            **blip_proc(images=Image.open(p).convert("RGB"), return_tensors="pt").to("cuda"), max_new_tokens=30).cpu()
    import pyiqa

    metric = pyiqa.create_metric(key, device=torch.device("cuda"))
    return "frame", lambda p: float(metric(p).item())


def measure(keys: tuple[str, ...], work: Path, photos: int) -> dict:
    import torch

    def card_used() -> float:
        free, total = torch.cuda.mem_get_info()
        return (total - free) / MIB

    def tf_memory(field: str) -> int:
        if "tf" not in shared:
            return 0
        import tensorflow as tf

        return tf.config.experimental.get_memory_info("GPU:0")[field] // MIB

    shared: dict = {}
    torch.cuda.init()
    before = card_used()  # includes this process's CUDA context
    models, loads = {}, {}
    with torch.no_grad():
        for key in keys:
            start = time.perf_counter()
            models[key] = build(key, shared)
            torch.cuda.synchronize()
            loads[key] = {"load_s": round(time.perf_counter() - start, 2), "torch_allocated_mib": torch.cuda.memory_allocated() // MIB,
                          "card_used_mib": round(card_used())}
        loaded = {"torch_allocated_mib": torch.cuda.memory_allocated() // MIB, "torch_reserved_mib": torch.cuda.memory_reserved() // MIB,
                  "tf_current_mib": tf_memory("current"), "card_used_mib": round(card_used())}
        folders = {folder: sorted((work / folder).glob("*.jpg")) for folder in {f for f, _ in models.values()}}
        step = min(len(v) for v in folders.values()) // photos
        ms: dict[str, list[float]] = {key: [] for key in keys}
        peak_card = card_used()
        for i in range(-WARMUP, photos):
            for key, (folder, infer) in models.items():
                path = str(folders[folder][(i if i >= 0 else i + WARMUP) * step])
                start = time.perf_counter()
                infer(path)
                torch.cuda.synchronize()
                if i >= 0:
                    ms[key].append((time.perf_counter() - start) * 1000)
            peak_card = max(peak_card, card_used())
    return {
        "card_used_before_mib": round(before), "loads": loads, "loaded": loaded,
        "peak": {"torch_allocated_mib": torch.cuda.max_memory_allocated() // MIB, "torch_reserved_mib": torch.cuda.max_memory_reserved() // MIB,
                 "tf_peak_mib": tf_memory("peak"), "card_used_mib": round(peak_card)},
        "p50_ms": {key: round(statistics.median(v), 2) for key, v in ms.items()},
        "p95_ms": {key: round(sorted(v)[int(0.95 * (len(v) - 1))], 2) for key, v in ms.items()},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--photos", type=int, default=50)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--only", default="", help="comma-separated set names; default all")
    ap.add_argument("--one", default="", help="internal: measure one set in this process")
    args = ap.parse_args()
    if args.one:
        print("RESULT " + json.dumps(measure(SETS[args.one], Path(args.work), args.photos)))
        return 0
    gpu = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total,driver_version", "--format=csv,noheader"],
                         capture_output=True, text=True).stdout.strip()
    names = args.only.split(",") if args.only else list(SETS)
    report = {"gpu": gpu, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "photos": args.photos, "repeats": args.repeats,
              "warmup": WARMUP, "sets": {name: {"models": SETS[name], "runs": []} for name in names}}
    failed = False
    for repeat in range(args.repeats):  # whole rounds, so a slow drift hits every set alike
        for name in names:
            done = subprocess.run([sys.executable, __file__, "--work", args.work, "--out", args.out, "--photos", str(args.photos), "--one", name],
                                  capture_output=True, text=True)
            line = next((ln for ln in done.stdout.splitlines() if ln.startswith("RESULT ")), None)
            ok = done.returncode == 0 and line is not None
            failed |= not ok
            result = json.loads(line[7:]) if ok else {"exit": done.returncode, "error": done.stderr[-800:]}
            report["sets"][name]["runs"].append(result)
            print(repeat, name, json.dumps({k: result.get(k) for k in ("peak", "p50_ms", "error") if k in result}), flush=True)
            report["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            Path(args.out).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
