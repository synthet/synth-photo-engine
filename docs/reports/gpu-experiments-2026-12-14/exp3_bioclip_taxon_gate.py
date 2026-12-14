"""Experiment 3 on the GPU host (RTX 3070):
Pipeline #413 (Spec 06: Species beyond birds) — BioCLIP 2 two-level taxon gate benchmark
Evaluates BioCLIP 2 class-level taxon accuracy (bird vs non-bird + multi-taxon prompts)
on all 152 owner-labelled subjects (82 birds, 70 non-birds) in field_eye_v1,
comparing prompt styles (common vs taxonomic vs binary) and crop vs full-frame by size band.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from pathlib import Path

from PIL import Image
from sklearn.metrics import roc_auc_score


PROMPT_SETS = {
    "common_7": [
        ("aves", "a photo of a bird"),
        ("mammalia", "a photo of a mammal"),
        ("arthropoda", "a photo of an insect or spider"),
        ("reptilia", "a photo of a reptile"),
        ("amphibia", "a photo of an amphibian"),
        ("human", "a photo of a person"),
        ("inanimate", "a photo of an inanimate object, figurine, or toy"),
    ],
    "taxonomic_7": [
        ("aves", "a photo of Aves (bird)"),
        ("mammalia", "a photo of Mammalia (mammal)"),
        ("arthropoda", "a photo of Arthropoda (insect or spider)"),
        ("reptilia", "a photo of Reptilia (reptile)"),
        ("amphibia", "a photo of Amphibia (amphibian)"),
        ("human", "a photo of Homo sapiens (person)"),
        ("inanimate", "a photo of an inanimate object or sculpture"),
    ],
    "spec06_5taxa": [
        ("aves", "a photo of Aves, a bird"),
        ("mammalia", "a photo of Mammalia, a mammal"),
        ("insecta", "a photo of Insecta, an insect"),
        ("reptilia", "a photo of Reptilia, a reptile"),
        ("amphibia", "a photo of Amphibia, an amphibian"),
    ],
    "binary_bird": [
        ("aves", "a photo of a bird"),
        ("non_bird", "a photo of a non-bird animal, person, or object"),
    ],
}


def pad_crop(im: Image.Image, bbox: list[float], pad_frac: float = 0.10) -> tuple[Image.Image, float]:
    w, h = im.size
    x1, y1, x2, y2 = bbox
    area_frac = max(0.0, (x2 - x1) * (y2 - y1)) / float(w * h)
    bw = x2 - x1
    bh = y2 - y1
    px = bw * pad_frac
    py = bh * pad_frac
    cx1 = max(0, int(round(x1 - px)))
    cy1 = max(0, int(round(y1 - py)))
    cx2 = min(w, int(round(x2 + px)))
    cy2 = min(h, int(round(y2 + py)))
    return im.crop((cx1, cy1, max(cx1 + 1, cx2), max(cy1 + 1, cy2))), area_frac


def size_band(area_frac: float) -> str:
    if area_frac < 0.04:
        return "small"
    if area_frac < 0.15:
        return "medium"
    return "large"


def eval_bird_gate(y_true: list[int], probs: list[float], top1_is_bird: list[bool]) -> dict:
    auroc = float(roc_auc_score(y_true, probs))
    tp = sum(1 for y, p in zip(y_true, top1_is_bird) if y == 1 and p)
    fp = sum(1 for y, p in zip(y_true, top1_is_bird) if y == 0 and p)
    fn = sum(1 for y, p in zip(y_true, top1_is_bird) if y == 1 and not p)
    tn = sum(1 for y, p in zip(y_true, top1_is_bird) if y == 0 and not p)
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0

    thresholds = {}
    for thr in (0.3, 0.5, 0.7, 0.8, 0.9):
        t_tp = sum(1 for y, p in zip(y_true, probs) if y == 1 and p >= thr)
        t_fp = sum(1 for y, p in zip(y_true, probs) if y == 0 and p >= thr)
        t_fn = sum(1 for y, p in zip(y_true, probs) if y == 1 and p < thr)
        t_tn = sum(1 for y, p in zip(y_true, probs) if y == 0 and p < thr)
        t_p = t_tp / (t_tp + t_fp) if (t_tp + t_fp) else 0.0
        t_r = t_tp / (t_tp + t_fn) if (t_tp + t_fn) else 0.0
        t_f1 = 2 * t_p * t_r / (t_p + t_r) if (t_p + t_r) else 0.0
        thresholds[str(thr)] = {
            "tp": t_tp, "fp": t_fp, "fn": t_fn, "tn": t_tn,
            "precision": round(t_p, 4), "recall": round(t_r, 4), "f1": round(t_f1, 4),
            "non_bird_fp_rate": round(t_fp / max(1, t_fp + t_tn), 4),
        }

    return {
        "n": len(y_true),
        "n_bird": sum(y_true),
        "n_other": len(y_true) - sum(y_true),
        "auroc": round(auroc, 4),
        "top1_bird": {
            "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4),
            "non_bird_fp_rate": round(fp / max(1, fp + tn), 4),
        },
        "thresholds": thresholds,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    import open_clip
    import torch

    data_dir = Path(args.data_dir)
    labels_by_img = {}
    for line in open(data_dir / "labels.jsonl", encoding="utf-8"):
        row = json.loads(line)
        labels_by_img[row["image_id"]] = row

    subjects = [json.loads(line) for line in open(data_dir / "subjects.jsonl", encoding="utf-8") if line.strip()]

    device = torch.device("cuda")
    t_load = time.perf_counter()
    model, _, preprocess = open_clip.create_model_and_transforms("hf-hub:imageomics/bioclip-2")
    tokenizer = open_clip.get_tokenizer("hf-hub:imageomics/bioclip-2")
    model = model.to(device).eval()
    torch.cuda.synchronize()
    load_s = time.perf_counter() - t_load

    # Pre-encode all prompt sets
    text_embeds = {}
    with torch.no_grad():
        logit_scale = model.logit_scale.exp()
        for pname, entries in PROMPT_SETS.items():
            toks = tokenizer([txt for _, txt in entries]).to(device)
            tf = model.encode_text(toks)
            tf = tf / tf.norm(dim=-1, keepdim=True)
            text_embeds[pname] = ([k for k, _ in entries], tf)

    # Encode each subject crop and full frame
    records = []
    crop_ms = []
    full_ms = []
    full_cache: dict[str, torch.Tensor] = {}

    with torch.no_grad():
        for s in subjects:
            img_id = s["image_id"]
            b_idx = s["bird_index"]
            is_bird = 1 if s["subject"] == "bird" else 0
            bbox = labels_by_img[img_id]["birds"][b_idx]["bbox"]
            img_path = data_dir / "renditions" / f"{img_id}.jpg"
            im = Image.open(img_path).convert("RGB")

            crop, area_frac = pad_crop(im, bbox, pad_frac=0.10)
            band = size_band(area_frac)

            t0 = time.perf_counter()
            x_crop = preprocess(crop).unsqueeze(0).to(device)
            f_crop = model.encode_image(x_crop)
            f_crop = f_crop / f_crop.norm(dim=-1, keepdim=True)
            torch.cuda.synchronize()
            crop_ms.append((time.perf_counter() - t0) * 1000.0)

            if img_id not in full_cache:
                t1 = time.perf_counter()
                x_full = preprocess(im).unsqueeze(0).to(device)
                f_full = model.encode_image(x_full)
                f_full = f_full / f_full.norm(dim=-1, keepdim=True)
                torch.cuda.synchronize()
                full_ms.append((time.perf_counter() - t1) * 1000.0)
                full_cache[img_id] = f_full
            f_full = full_cache[img_id]

            rec = {
                "image_id": img_id,
                "bird_index": b_idx,
                "is_bird": is_bird,
                "area_frac": round(area_frac, 5),
                "size_band": band,
                "crop": {},
                "full": {},
            }
            for mode_name, feat in (("crop", f_crop), ("full", f_full)):
                for pname, (keys, tf) in text_embeds.items():
                    probs = (logit_scale * (feat @ tf.T)).softmax(dim=-1)[0].tolist()
                    top_idx = max(range(len(probs)), key=lambda i: probs[i])
                    rec[mode_name][pname] = {
                        "bird_prob": probs[0],
                        "top1": keys[top_idx],
                        "top1_prob": probs[top_idx],
                    }
            records.append(rec)

    summary = {"crop": {}, "full": {}}
    for mode in ("crop", "full"):
        for pname in PROMPT_SETS:
            y = [r["is_bird"] for r in records]
            p = [r[mode][pname]["bird_prob"] for r in records]
            t1 = [r[mode][pname]["top1"] == "aves" for r in records]
            overall = eval_bird_gate(y, p, t1)

            # Predicted taxon distribution for non-birds
            non_bird_preds: dict[str, int] = {}
            bird_preds: dict[str, int] = {}
            for r in records:
                k = r[mode][pname]["top1"]
                if r["is_bird"] == 1:
                    bird_preds[k] = bird_preds.get(k, 0) + 1
                else:
                    non_bird_preds[k] = non_bird_preds.get(k, 0) + 1

            by_band = {}
            for b in ("small", "medium", "large"):
                sub = [r for r in records if r["size_band"] == b]
                if sub and len(set(r["is_bird"] for r in sub)) == 2:
                    by_band[b] = eval_bird_gate(
                        [r["is_bird"] for r in sub],
                        [r[mode][pname]["bird_prob"] for r in sub],
                        [r[mode][pname]["top1"] == "aves" for r in sub],
                    )
            summary[mode][pname] = {
                "overall": overall,
                "bird_top1_dist": bird_preds,
                "non_bird_top1_dist": non_bird_preds,
                "by_size_band": by_band,
            }

    out = {
        "host": "RTX 3070 8 GB, image-scoring-gpu-shell",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "model": "hf-hub:imageomics/bioclip-2",
        "load_s": round(load_s, 3),
        "crop_ms_median": round(statistics.median(crop_ms), 2),
        "full_ms_median": round(statistics.median(full_ms), 2),
        "n_subjects": len(records),
        "summary": summary,
    }
    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
