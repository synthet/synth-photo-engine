"""Experiment 4 on the GPU host (RTX 3070):
4A: Vision detect_bird_field_d1.pt vs bird_detect_v1.pt confidence-threshold & imgsz sweep
    on the calibration split (field_eye_calib_v1, 134 frames; test set field_eye_v1 untouched!).
4B: Student Scorer E2_s42/best.pt GPU inference latency & VRAM benchmark vs 5-model torch stack.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from pathlib import Path


def box_iou(a: list[float], b: list[float]) -> float:
    ix1 = max(a[0], b[0])
    iy1 = max(a[1], b[1])
    ix2 = min(a[2], b[2])
    iy2 = min(a[3], b[3])
    iw = max(0.0, ix2 - ix1)
    ih = max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0.0:
        return 0.0
    ua = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    ub = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    return inter / max(1e-9, ua + ub - inter)


def eval_threshold(gt_by_img: dict, preds_by_img: dict, conf_thr: float, iou_thr: float = 0.5) -> dict:
    total_gt_birds = 0
    matched_gt_birds = 0
    neg_frames = 0
    neg_fp_frames = 0
    neg_fp_boxes = 0
    other_fp_frames = 0
    other_frames = 0

    for img_id, info in gt_by_img.items():
        preds = [p for p in preds_by_img.get(img_id, []) if p["conf"] >= conf_thr]
        bird_boxes = info["bird_boxes"]
        is_neg = info["is_neg"]
        is_other_only = info["is_other_only"]

        if is_neg:
            neg_frames += 1
            if preds:
                neg_fp_frames += 1
                neg_fp_boxes += len(preds)
        elif is_other_only:
            other_frames += 1
            if preds:
                other_fp_frames += 1
        else:
            total_gt_birds += len(bird_boxes)
            used = set()
            for gb in bird_boxes:
                best_i = -1
                best_iou = 0.0
                for idx, pb in enumerate(preds):
                    if idx in used:
                        continue
                    v = box_iou(gb, pb["bbox"])
                    if v > best_iou:
                        best_iou = v
                        best_i = idx
                if best_i >= 0 and best_iou >= iou_thr:
                    matched_gt_birds += 1
                    used.add(best_i)

    recall = matched_gt_birds / max(1, total_gt_birds)
    neg_fp_rate = neg_fp_frames / max(1, neg_frames)
    other_fp_rate = other_fp_frames / max(1, other_frames)
    return {
        "conf": conf_thr,
        "bird_recall": round(recall, 4),
        "matched_birds": matched_gt_birds,
        "total_birds": total_gt_birds,
        "neg_fp_rate": round(neg_fp_rate, 4),
        "neg_fp_frames": neg_fp_frames,
        "neg_frames": neg_frames,
        "other_animal_fp_rate": round(other_fp_rate, 4),
        "other_fp_frames": other_fp_frames,
        "other_frames": other_frames,
    }


def run_detector_sweep(data_dir: Path, weights_map: dict[str, str], imgsz_list: list[int]) -> dict:
    import torch
    from ultralytics import YOLO

    subj_map: dict[tuple[str, int], str] = {}
    subj_file = data_dir / "subjects.jsonl"
    if subj_file.exists():
        for line in open(subj_file, encoding="utf-8"):
            if line.strip():
                r = json.loads(line)
                subj_map[(r["image_id"], int(r["bird_index"]))] = r["subject"]

    gt_by_img = {}
    for line in open(data_dir / "labels.jsonl", encoding="utf-8"):
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("excluded"):
            continue
        img_id = row["image_id"]
        birds = row.get("birds") or []
        bird_boxes = []
        other_boxes = []
        for idx, b in enumerate(birds):
            cls = subj_map.get((img_id, idx), "bird")
            if cls == "bird":
                bird_boxes.append(b["bbox"])
            else:
                other_boxes.append(b["bbox"])
        gt_by_img[img_id] = {
            "path": str(data_dir / "renditions" / f"{img_id}.jpg"),
            "bird_boxes": bird_boxes,
            "is_neg": len(birds) == 0,
            "is_other_only": len(bird_boxes) == 0 and len(other_boxes) > 0,
        }

    thresholds = [0.05, 0.10, 0.15, 0.20, 0.25, 0.35, 0.50, 0.60]
    results = {}

    for name, wpath in weights_map.items():
        m = YOLO(wpath)
        results[name] = {}
        for imgsz in imgsz_list:
            # Warmup
            first_path = next(iter(gt_by_img.values()))["path"]
            m.predict(first_path, imgsz=imgsz, conf=0.05, device=0, verbose=False)
            torch.cuda.synchronize()
            torch.cuda.reset_peak_memory_stats()

            preds_by_img = {}
            times_ms = []
            for img_id, info in gt_by_img.items():
                t0 = time.perf_counter()
                out = m.predict(info["path"], imgsz=imgsz, conf=0.05, device=0, verbose=False)[0]
                torch.cuda.synchronize()
                times_ms.append((time.perf_counter() - t0) * 1000.0)
                boxes = []
                if out.boxes is not None and len(out.boxes):
                    xyxy = out.boxes.xyxy.cpu().tolist()
                    confs = out.boxes.conf.cpu().tolist()
                    for bb, cf in zip(xyxy, confs):
                        boxes.append({"bbox": bb, "conf": float(cf)})
                preds_by_img[img_id] = boxes

            results[name][str(imgsz)] = {
                "ms_median": round(statistics.median(times_ms), 2),
                "ms_p95": round(sorted(times_ms)[int(0.95 * (len(times_ms) - 1))], 2),
                "peak_alloc_mb": round(torch.cuda.max_memory_allocated() / 2**20),
                "sweep": [eval_threshold(gt_by_img, preds_by_img, t) for t in thresholds],
            }
        del m
        torch.cuda.empty_cache()

    return {"n_frames": len(gt_by_img), "models": results}


def run_student_benchmark(ckpt_path: Path, images: list[str]) -> dict:
    import sys
    sys.path.insert(0, "/app")
    import torch
    from PIL import Image
    import torchvision.transforms as T
    from scripts.research.student_scorer.models import StudentArchConfig, build_image_student

    device = torch.device("cuda")
    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()

    t0 = time.perf_counter()
    ckpt = torch.load(str(ckpt_path), map_location="cpu", weights_only=False)
    cfg = StudentArchConfig(backbone="convnext_tiny", pretrained=False, input_size=512)
    model = build_image_student(cfg)
    sd = ckpt.get("model") or ckpt.get("model_state_dict") or ckpt.get("state_dict") or ckpt
    missing, unexpected = model.load_state_dict(sd, strict=False)
    model = model.to(device).eval()
    torch.cuda.synchronize()
    load_s = time.perf_counter() - t0

    tf = T.Compose([
        T.Resize((512, 512)),
        T.ToTensor(),
        T.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225]),
    ])
    tensors = [tf(Image.open(p).convert("RGB")).unsqueeze(0) for p in images[:30]]

    # Warmup
    with torch.no_grad():
        for x in tensors[:3]:
            _ = model(x.to(device))
    torch.cuda.synchronize()
    torch.cuda.reset_peak_memory_stats()

    ms_bs1 = []
    with torch.no_grad():
        for x in tensors:
            ti = time.perf_counter()
            _ = model(x.to(device))
            torch.cuda.synchronize()
            ms_bs1.append((time.perf_counter() - ti) * 1000.0)

    # Batch=8 throughput
    batch8 = torch.cat(tensors[:8], dim=0).to(device)
    ms_bs8 = []
    with torch.no_grad():
        for _ in range(5):
            ti = time.perf_counter()
            _ = model(batch8)
            torch.cuda.synchronize()
            ms_bs8.append((time.perf_counter() - ti) * 1000.0 / 8.0)

    return {
        "checkpoint": str(ckpt_path),
        "checkpoint_size_mb": round(ckpt_path.stat().st_size / 2**20, 2),
        "strict_missing_keys": len(missing),
        "strict_unexpected_keys": len(unexpected),
        "load_s": round(load_s, 3),
        "bs1_ms_median": round(statistics.median(ms_bs1), 2),
        "bs1_ms_p95": round(sorted(ms_bs1)[int(0.95 * (len(ms_bs1) - 1))], 2),
        "bs8_ms_per_img_median": round(statistics.median(ms_bs8), 2),
        "peak_alloc_mb": round(torch.cuda.max_memory_allocated() / 2**20),
        "peak_reserved_mb": round(torch.cuda.max_memory_reserved() / 2**20),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--calib-dir", required=True)
    ap.add_argument("--v1-weights", required=True)
    ap.add_argument("--d1-weights", required=True)
    ap.add_argument("--student-ckpt", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    calib_dir = Path(args.calib_dir)
    imgs = sorted(str(p) for p in (calib_dir / "renditions").glob("*.jpg"))

    det_res = run_detector_sweep(
        calib_dir,
        {"bird_detect_v1": args.v1_weights, "detect_bird_field_d1": args.d1_weights},
        [640, 960, 1280],
    )
    stu_res = run_student_benchmark(Path(args.student_ckpt), imgs)

    out = {
        "host": "RTX 3070 8 GB, image-scoring-gpu-shell",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "exp_4a_detector_calib_sweep": det_res,
        "exp_4b_student_e2_benchmark": stu_res,
    }
    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
