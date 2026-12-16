"""Parity and memory tables for the ONNX engine study (af-cbrl3, #904 T-4). Stdlib + numpy.

    python scripts/research/onnx_engines/analyze.py --cohort .agent/scratch/onnx_engines/cohort \
        --bench .agent/scratch/onnx_engines/bench --json docs/reports/onnx-engines-2026-12-06/summary.json

References:
* IQA models: production torch scores from gpu-shell (gpushell_torch_scores.json). The Windows
  torch run is checked against it first; every ONNX arm is compared with it.
* MobileNetV2: production TF embeddings from gpu-shell (gpushell_tf_mnv2.npy); the stored DB
  embeddings are a control arm.

Outcome levels follow docs/planning/models/ONNX_CONVERSION_FEASIBILITY.md. "equivalent" uses that
doc's proposed gate: Spearman >= 0.999 and percentile-normalized |delta| <= 0.005, where the
normalized delta is the delta of the 0-1 model score divided by the fusion anchor width
(p98 - p02, modules/score_normalization.py, same values in config.json). MobileNetV2 uses min
cosine >= 0.9999 against the production embedding. Both are proposals; the thresholds are the
owner's. general_delta_max bounds the change of the general composite from the three IQA models
(fusion weights and rescale_percentile as in modules/score_normalization.py, other models fixed).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

SPAN = {"topiq": (0.0, 1.0), "arniqa": (0.0, 1.0), "liqe": (1.0, 5.0)}  # raw score ranges
ANCHORS = {"liqe": (0.311, 0.998), "topiq": (0.390, 0.709), "arniqa": (0.467, 0.746)}
GENERAL_WEIGHTS = {"liqe": 0.35, "spaq": 0.30, "topiq": 0.13, "arniqa": 0.10, "ava": 0.12}
GATE_RHO, GATE_NORM, GATE_COS = 0.999, 0.005, 0.9999


def rankdata(a: np.ndarray) -> np.ndarray:
    order = a.argsort(kind="mergesort")
    ranks = np.empty(len(a))
    ranks[order] = np.arange(len(a))
    for v in np.unique(a):  # average ties
        idx = np.where(a == v)[0]
        if len(idx) > 1:
            ranks[idx] = ranks[idx].mean()
    return ranks


def spearman(a, b) -> float:
    return float(np.corrcoef(rankdata(np.asarray(a)), rankdata(np.asarray(b)))[0, 1])


def to_unit(model: str, raw: np.ndarray) -> np.ndarray:
    lo, hi = SPAN[model]
    return np.clip((raw - lo) / (hi - lo), 0.0, 1.0)


def rescale(model: str, unit: np.ndarray) -> np.ndarray:
    """modules/score_normalization.rescale_percentile, vectorised.

    Follows the low tail of af-9sb6z; reports dated before 2026-12-16 used the older curve.
    """
    p02, p98 = ANCHORS[model]
    knee = p02 + 0.15 * (p98 - p02)
    return np.where(unit <= knee, np.maximum(0.0, 0.15 * unit / knee), np.clip((unit - p02) / (p98 - p02), 0.0, 1.0))


def score_stats(ref: dict, got: dict, model: str) -> dict:
    ids = [i for i in ref if i in got and ref[i] is not None]
    a = np.array([ref[i] for i in ids], dtype=np.float64)
    b = np.array([got[i] for i in ids], dtype=np.float64)
    finite = np.isfinite(b)
    if not finite.all():
        return {"n": len(ids), "n_nonfinite": int((~finite).sum()), "equivalent": False}
    d = np.abs(a - b)
    lo, hi = SPAN[model]
    p02, p98 = ANCHORS[model]
    out = {"n": len(ids), "n_nonfinite": 0, "max_abs": float(d.max()), "mean_abs": float(d.mean()),
           "max_span_norm": float(d.max() / (hi - lo)),
           "max_anchor_norm": float(d.max() / (hi - lo) / (p98 - p02)),
           "max_rescaled": float(np.abs(rescale(model, to_unit(model, a)) - rescale(model, to_unit(model, b))).max()),
           "spearman": spearman(a, b)}
    out["equivalent"] = bool(out["spearman"] >= GATE_RHO and out["max_anchor_norm"] <= GATE_NORM)
    return out


def general_delta_max(ref: dict, outs: dict, ids: list[str]) -> float | None:
    """Largest change of the general composite when the three IQA scores come from one route."""
    total = 0.0
    weight = sum(GENERAL_WEIGHTS.values())
    per_image = np.zeros(len(ids))
    for m in ANCHORS:
        got = outs.get(m) or {}
        if any(i not in got or got[i] is None or not np.isfinite(got[i][0]) for i in ids):
            return None
        a = rescale(m, to_unit(m, np.array([ref[i][m] for i in ids], dtype=np.float64)))
        b = rescale(m, to_unit(m, np.array([got[i][0] for i in ids], dtype=np.float64)))
        per_image += GENERAL_WEIGHTS[m] / weight * (b - a)
        total += 1
    return float(np.abs(per_image).max())


def cos_rows(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    a = a / np.linalg.norm(a, axis=1, keepdims=True)
    b = b / np.linalg.norm(b, axis=1, keepdims=True)
    return (a * b).sum(axis=1)


def emb_stats(ref: np.ndarray, got: np.ndarray) -> dict:
    c = cos_rows(ref.astype(np.float64), got.astype(np.float64))
    return {"n": len(c), "min_cos": float(c.min()), "mean_cos": float(c.mean()),
            "max_abs": float(np.abs(ref - got).max()), "equivalent": bool(c.min() >= GATE_COS)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cohort", type=Path, required=True)
    ap.add_argument("--bench", type=Path, required=True)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args(argv)
    c = args.cohort
    ids = [str(i) for i in json.loads((c / "manifest.json").read_text())["ids"]]
    ref_scores = json.loads((c / "gpushell_torch_scores.json").read_text())["scores"]
    stored = json.loads((c / "stored_scores.json").read_text())
    ref_emb = np.load(c / "gpushell_tf_mnv2.npy")
    summary: dict = {"control": {}, "parity": {}, "memory": {}, "latency": {}, "general_delta_max": {}}
    stored_emb = np.load(c / "stored_mnv2.npy")

    # control arms
    win = json.loads((c / "windows_torch_scores.json").read_text())["scores"]
    for m in SPAN:
        summary["control"][f"{m}: windows torch vs gpu-shell torch"] = score_stats(
            {i: ref_scores[i][m] for i in ids}, {i: win[i][m] for i in ids}, m)
        same = [i for i in ids if stored.get(i, {}).get(m, {}).get("version") == "5.0.0"]
        summary["control"][f"{m}: stored (model_version 5.0.0) vs gpu-shell torch"] = score_stats(
            {i: stored[i][m]["raw"] for i in same}, {i: ref_scores[i][m] for i in same}, m)
    summary["control"]["mnv2: stored DB vs gpu-shell TF"] = emb_stats(ref_emb, np.load(c / "stored_mnv2.npy"))
    if (c / "windows_tf_mnv2.npy").exists():
        summary["control"]["mnv2: windows TF CPU vs gpu-shell TF"] = emb_stats(ref_emb, np.load(c / "windows_tf_mnv2.npy"))

    for path in sorted(args.bench.glob("*.json")):
        run = json.loads(path.read_text())
        tag = run["tag"]
        if tag.startswith("smoke"):
            continue
        steps = run["steps"]
        summary["memory"][tag] = {s["step"]: {k: s.get(k) for k in ("status", "s", "wset_mb", "private_mb",
                                  "peak_wset_mb", "gpu_mb", "d_wset_mb", "d_private_mb", "d_gpu_mb")}
                                  for s in steps}
        if set(ANCHORS) <= set(run["models"]):
            summary["general_delta_max"][tag] = general_delta_max(
                ref_scores, {m: run["models"][m].get("outputs") for m in ANCHORS}, ids)
        for m, info in run["models"].items():
            summary["latency"].setdefault(m, {})[tag] = {
                k: info.get(k) for k in ("selected_provider", "load_status", "first_run_status",
                                         "cohort_status", "warm_p50_ms", "warm_p90_ms", "n")}
            outs = info.get("outputs") or {}
            if not outs:
                continue
            if m not in SPAN and m != "mnv2":
                continue  # extra graphs (pyiqa MUSIQ) have no reference here; see T-2
            if m == "mnv2":
                got = np.array([outs[i] for i in ids if i in outs], dtype=np.float32)
                if len(got) == len(ids):
                    summary["parity"].setdefault(m, {})[tag] = emb_stats(ref_emb, got)
                    summary["control"][f"mnv2: stored DB vs {tag}"] = emb_stats(stored_emb, got)
            else:
                summary["parity"].setdefault(m, {})[tag] = score_stats(
                    {i: ref_scores[i][m] for i in ids}, {i: outs[i][0] for i in outs}, m)

    text = json.dumps(summary, indent=1)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
