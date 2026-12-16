"""E6 (#420): calibrated per-tag threshold for the ``birds`` keyword on the #377 cohort. Report-only.

Compares, per CLIP tower, the production rule (softmax over DEFAULT_KEYWORDS, >= 0.2, top 5) with a
threshold on the raw image/text cosine of "a photo of birds", which does not depend on the other tags.
The threshold is the lowest one with a false-positive rate <= 10% on the calibration frames. Held-out
numbers use 5 folds split by folder, so frames of one shoot never sit on both sides.

Reads stored vectors only; start it with PGOPTIONS='-c default_transaction_read_only=on'. CPU is enough.

    python e6_birds_threshold.py --cohort-dir docs/reports/detector-benchmark-2026-09 --out e6_results.json
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
from pathlib import Path

import numpy as np

TAG = "birds"
MAX_FP = 0.10
FOLDS = 5
SEED = 420
UNBIASED = ("det_small", "det_medium", "det_large", "eagle")  # the miss_* strata were drawn by the stored keyword
TOWERS = {"openai_b32": "clip_vit_b32_image", "laion_l14": "openclip_l14_laion2b_image"}


def load_cohort(folder: Path) -> list[dict]:
    """Cohort rows with a bird/no_bird label. The eagle slice is all birds and has no labels.csv rows."""
    with (folder / "labels.csv").open(encoding="utf-8", newline="") as f:
        labels = {int(r["image_id"]): r["label"] for r in csv.DictReader(f)}
    with (folder / "cohort.csv").open(encoding="utf-8", newline="") as f:
        rows = [
            {"id": int(r["image_id"]), "stratum": r["stratum"], "folder": int(r["folder_id"])}
            for r in csv.DictReader(f)
        ]
    for r in rows:
        r["label"] = labels.get(r["id"], "bird" if r["stratum"] == "eagle" else None)
    return rows


def load_vectors(space: str, ids: list[int]) -> dict[int, np.ndarray]:
    from modules import db_postgres
    from modules.embedding_spaces import SPACE_DIMS

    table = f"image_embeddings_{SPACE_DIMS[space]}"
    rows = db_postgres.execute_select(
        f"SELECT e.image_id, e.embedding::text AS v FROM {table} e "
        "JOIN embedding_spaces s ON s.id = e.embedding_space_id WHERE s.code = %s AND e.image_id = ANY(%s)",
        (space, ids),
    )
    out = {}
    for r in rows:
        v = np.array(json.loads(r["v"]), dtype=np.float32)
        out[r["image_id"]] = v / np.linalg.norm(v)
    return out


def stored_birds(ids: list[int]) -> set[int]:
    from modules import db_postgres

    rows = db_postgres.execute_select(
        "SELECT DISTINCT ik.image_id FROM image_keywords ik JOIN keywords_dim k ON k.keyword_id = ik.keyword_id "
        "WHERE k.keyword_norm = %s AND ik.image_id = ANY(%s)",
        (TAG, ids),
    )
    return {r["image_id"] for r in rows}


def text_tower(name: str, keywords: list[str]) -> tuple[np.ndarray, float]:
    """L2-normalized text vectors of "a photo of {keyword}" and the model's logit scale."""
    import torch

    prompts = [f"a photo of {k}" for k in keywords]
    with torch.no_grad():
        if name == "openai_b32":
            from transformers import CLIPModel, CLIPProcessor

            repo = "openai/clip-vit-base-patch32"
            model = CLIPModel.from_pretrained(repo).eval()
            tokens = CLIPProcessor.from_pretrained(repo)(text=prompts, return_tensors="pt", padding=True)
            feats = model.get_text_features(**tokens)
            feats = getattr(feats, "pooler_output", feats)
        else:
            import open_clip

            model, _, _ = open_clip.create_model_and_transforms("ViT-L-14", pretrained="laion2b_s32b_b82k")
            model.eval()
            feats = model.encode_text(open_clip.get_tokenizer("ViT-L-14")(prompts))
        feats = feats / feats.norm(dim=-1, keepdim=True)
        return feats.float().numpy(), float(model.logit_scale.exp())


def auc(pos: np.ndarray, neg: np.ndarray) -> float:
    return float(((pos[:, None] > neg[None, :]) + 0.5 * (pos[:, None] == neg[None, :])).mean())


def pick_threshold(scores: np.ndarray, is_bird: np.ndarray) -> float:
    """Lowest observed score with a false-positive rate <= MAX_FP."""
    neg = scores[~is_bird]
    return next((float(t) for t in np.unique(scores) if (neg >= t).mean() <= MAX_FP), float("inf"))


def rate(hits: np.ndarray) -> dict:
    k, n = int(hits.sum()), len(hits)
    if not n:
        return {"k": 0, "n": 0}
    z, p = 1.96, k / n
    mid, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    d = 1 + z * z / n
    return {"k": k, "n": n, "rate": round(p, 4), "ci95": [round((mid - half) / d, 4), round((mid + half) / d, 4)]}


def summarize(selected: np.ndarray, is_bird: np.ndarray, unbiased: np.ndarray) -> dict:
    return {
        "all": {"recall": rate(selected[is_bird]), "fp": rate(selected[~is_bird])},
        "unbiased": {"recall": rate(selected[is_bird & unbiased]), "fp": rate(selected[~is_bird & unbiased])},
    }


def folder_folds(folders: list[int]) -> np.ndarray:
    unique = sorted(set(folders))
    random.Random(SEED).shuffle(unique)
    fold = {f: i % FOLDS for i, f in enumerate(unique)}
    return np.array([fold[f] for f in folders])


def calibrated(scores: np.ndarray, is_bird: np.ndarray, unbiased: np.ndarray, folds: np.ndarray) -> dict:
    held_out = np.zeros(len(scores), dtype=bool)
    thresholds = []
    for k in range(FOLDS):
        test = folds == k
        t = pick_threshold(scores[~test], is_bird[~test])
        thresholds.append(round(t, 5))
        held_out[test] = scores[test] >= t
    full = pick_threshold(scores, is_bird)
    return {
        "auc": {
            "all": round(auc(scores[is_bird], scores[~is_bird]), 4),
            "unbiased": round(auc(scores[is_bird & unbiased], scores[~is_bird & unbiased]), 4),
        },
        "threshold_all_frames": round(full, 5),
        "in_sample": summarize(scores >= full, is_bird, unbiased),
        "fold_thresholds": thresholds,
        "held_out": summarize(held_out, is_bird, unbiased),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cohort-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    from modules import db_postgres
    from modules.tagging import KeywordScorer

    if db_postgres.execute_select_one("SHOW default_transaction_read_only")["default_transaction_read_only"] != "on":
        raise SystemExit("Refusing to run: start with PGOPTIONS='-c default_transaction_read_only=on'.")

    keywords = KeywordScorer.DEFAULT_KEYWORDS
    tag = keywords.index(TAG)
    cohort = load_cohort(args.cohort_dir)
    labelled = [r for r in cohort if r["label"] in ("bird", "no_bird")]
    ids = [r["id"] for r in labelled]
    vectors = {name: load_vectors(space, ids) for name, space in TOWERS.items()}
    rows = [r for r in labelled if all(r["id"] in v for v in vectors.values())]
    used = {r["id"] for r in rows}

    is_bird = np.array([r["label"] == "bird" for r in rows])
    unbiased = np.array([r["stratum"] in UNBIASED for r in rows])
    folds = folder_folds([r["folder"] for r in rows])
    stored = stored_birds(ids)
    result = {
        "frames": {
            "cohort": len(cohort),
            "labelled": len(labelled),
            "used": len(rows),
            "bird": int(is_bird.sum()),
            "no_bird": int((~is_bird).sum()),
            "folders": len({r["folder"] for r in rows}),
            "excluded_ids": sorted(set(ids) - used),
        },
        "rule": {"tag": TAG, "max_fp": MAX_FP, "folds": FOLDS, "seed": SEED, "prompt": "a photo of {keyword}"},
        "stored_keyword": summarize(np.array([r["id"] in stored for r in rows]), is_bird, unbiased),
        "towers": {},
        "scores": {str(r["id"]): {"label": r["label"], "stratum": r["stratum"]} for r in rows},
    }
    for name, vecs in vectors.items():
        text, scale = text_tower(name, keywords)
        cosine = np.stack([vecs[r["id"]] for r in rows]) @ text.T
        logits = cosine * scale
        prob = np.exp(logits - logits.max(axis=1, keepdims=True))
        prob /= prob.sum(axis=1, keepdims=True)
        rank = (prob > prob[:, [tag]]).sum(axis=1)
        result["towers"][name] = {
            "old_rule": summarize((prob[:, tag] >= 0.2) & (rank < 5), is_bird, unbiased),
            "cosine": calibrated(cosine[:, tag], is_bird, unbiased, folds),
            "softmax_prob": calibrated(prob[:, tag], is_bird, unbiased, folds),
        }
        for r, c, p in zip(rows, cosine[:, tag], prob[:, tag]):
            result["scores"][str(r["id"])][name] = {"cosine": round(float(c), 5), "prob": round(float(p), 5)}

    args.out.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "scores"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
