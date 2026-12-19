"""Parity, composite and star-rating analysis for pyiqa MUSIQ vs TF Hub MUSIQ (af-ihsm8, #904 T-2).

Two steps:

    # in image-scoring-gpu-shell (reads the stage outputs and the stored scores, read-only SQL)
    python scripts/research/torch_engine/analyze.py collect --out .agent/scratch/torch_engine/cohort_pipeline \
        --scores docs/reports/torch-engine-parity-2026-12-07/pipeline-route/scores.json
    # anywhere modules.score_normalization imports (no DB, no GPU)
    python scripts/research/torch_engine/analyze.py report \
        --scores docs/reports/torch-engine-parity-2026-12-07/pipeline-route/scores.json --json summary.json

scores.json holds, per image: id, stratum, the TF Hub and pyiqa raw SPAQ/AVA scores of both passes,
LIQE / TOPIQ / ARNIQA from the same run, and the stored SPAQ/AVA rows (control arm). No paths.

Arms, all against TF Hub recomputed in the same run on the same rendition file:
  dropin     pyiqa raw scores in place of the TF Hub ones; production normalisation
             (MusiqModelWrapper score ranges, rounded to 3 places as the pipeline does), the current
             percentile anchors, fusion weights and rating / label thresholds
             (modules/score_normalization.compute_all).
  reanchor   pyiqa mapped onto the TF Hub scale by a least-squares line per model, fitted on the
             random images with an even id and evaluated on those with an odd id.
Spearman does not change under the line; MAE, composites and ratings do.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

MUSIQ = ("spaq", "ava")
FIXED = ("liqe", "topiq", "arniqa")
COMPOSITES = ("technical", "aesthetic", "general")
GATE_RHO = 0.98      # spec.md gate table, proposed
GATE_RATING = 0.01   # share of star ratings changed, proposed
BOOT = 1000


# --------------------------------------------------------------------------- statistics

def rankdata(x: np.ndarray) -> np.ndarray:
    order = np.argsort(x, kind="mergesort")
    ranks = np.empty(len(x), dtype=np.float64)
    ranks[order] = np.arange(1, len(x) + 1)
    xs = x[order]
    i = 0
    while i < len(xs):
        j = i
        while j + 1 < len(xs) and xs[j + 1] == xs[i]:
            j += 1
        if j > i:
            ranks[order[i:j + 1]] = (i + j + 2) / 2.0
        i = j + 1
    return ranks


def spearman(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.corrcoef(rankdata(a), rankdata(b))[0, 1])


def boot_ci(a: np.ndarray, b: np.ndarray, stat, seed: int = 904) -> list[float]:
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(BOOT):
        k = rng.integers(0, len(a), len(a))
        vals.append(stat(a[k], b[k]))
    return [float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))]


def wilson(k: int, n: int, z: float = 1.959964) -> list[float]:
    if n == 0:
        return [0.0, 1.0]
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [max(0.0, mid - half), min(1.0, mid + half)]


def fit_line(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    slope, intercept = np.polyfit(x, y, 1)
    return float(slope), float(intercept)


# --------------------------------------------------------------------------- production scoring

def normalizers() -> dict:
    """Production raw -> [0, 1] per model (registry wrappers' score_range)."""
    from modules.engines.arniqa_model import ArniqaModelWrapper
    from modules.engines.liqe_model import LiqeModelWrapper
    from modules.engines.musiq_model import MusiqModelWrapper
    from modules.engines.topiq_model import TopiqModelWrapper

    wrappers = {"spaq": MusiqModelWrapper("spaq", backend=None), "ava": MusiqModelWrapper("ava", backend=None),
                "liqe": LiqeModelWrapper(None), "topiq": TopiqModelWrapper(None), "arniqa": ArniqaModelWrapper(None)}
    return {m: (lambda w: lambda raw: round(w.normalize(float(raw)), 3))(w) for m, w in wrappers.items()}


def score_all(rows: list[dict], musiq: dict[str, np.ndarray], norm: dict) -> list[dict]:
    from modules.score_normalization import compute_all

    out = []
    for k, row in enumerate(rows):
        scores = {m: norm[m](row[m]) for m in FIXED}
        scores.update({m: norm[m](musiq[m][k]) for m in MUSIQ})
        out.append(compute_all(scores))
    return out


def config_used() -> dict:
    from modules import score_normalization as sn

    return {"percentile_anchors": sn.get_percentile_anchors(), "composite_weights": sn.get_composite_weights(),
            "rating_thresholds": sn.get_rating_thresholds(), "label_thresholds": sn.get_label_thresholds()}


# --------------------------------------------------------------------------- comparisons

def model_stats(tf: np.ndarray, pt: np.ndarray, model: str, norm: dict) -> dict:
    from modules.score_normalization import get_percentile_anchors, rescale_percentile

    a = get_percentile_anchors()[model]
    ntf = np.array([norm[model](v) for v in tf])
    npt = np.array([norm[model](v) for v in pt])
    rtf = np.array([rescale_percentile(v, a["p02"], a["p98"]) for v in ntf])
    rpt = np.array([rescale_percentile(v, a["p02"], a["p98"]) for v in npt])
    return {"n": len(tf), "spearman": spearman(tf, pt), "spearman_ci95": boot_ci(tf, pt, spearman),
            "pearson": float(np.corrcoef(tf, pt)[0, 1]),
            "mae_raw": float(np.abs(pt - tf).mean()), "bias_raw": float((pt - tf).mean()),
            "mae_normalized": float(np.abs(npt - ntf).mean()),
            "mae_rescaled": float(np.abs(rpt - rtf).mean()),
            "p95_abs_rescaled": float(np.percentile(np.abs(rpt - rtf), 95)),
            "tf_range": [float(tf.min()), float(tf.max())], "pyiqa_range": [float(pt.min()), float(pt.max())]}


def composite_stats(ref: list[dict], got: list[dict]) -> dict:
    out = {}
    for c in COMPOSITES:
        d = np.array([g[c] - r[c] for r, g in zip(ref, got)])
        out[c] = {"mean": float(d.mean()), "mean_abs": float(np.abs(d).mean()),
                  "p95_abs": float(np.percentile(np.abs(d), 95)), "max_abs": float(np.abs(d).max())}
    n = len(ref)
    up = sum(g["rating"] > r["rating"] for r, g in zip(ref, got))
    down = sum(g["rating"] < r["rating"] for r, g in zip(ref, got))
    moved = up + down
    labels = sum(g["label"] != r["label"] for r, g in zip(ref, got))
    out["rating"] = {"n": n, "changed": moved, "up": up, "down": down, "rate": moved / n if n else 0.0,
                     "rate_ci95": wilson(moved, n),
                     "max_step": max((abs(g["rating"] - r["rating"]) for r, g in zip(ref, got)), default=0),
                     "gate_upper_le_1pct": wilson(moved, n)[1] <= GATE_RATING}
    out["label"] = {"changed": labels, "rate": labels / n if n else 0.0, "rate_ci95": wilson(labels, n)}
    # pairs whose order by the general score flips (ties in either arm are not reversals)
    a, b = (np.round(np.array([s["general"] for s in arm]) * 1e4).astype(np.int64) for arm in (ref, got))
    i, j = np.triu_indices(n, 1)
    before, after = np.sign(a[i] - a[j]), np.sign(b[i] - b[j])
    out["general_order"] = {"pairs_untied": int((before != 0).sum()), "reversed": int((before * after < 0).sum())}
    out["ref_rating_hist"] = {str(s): sum(r["rating"] == s for r in ref) for s in range(1, 6)}
    return out


def report(scores_path: Path) -> dict:
    data = json.loads(scores_path.read_text())
    rows = [r for r in data["images"] if all(r.get(k) is not None for k in
            ("tf_spaq", "tf_ava", "pyiqa_spaq", "pyiqa_ava", *FIXED))]
    norm = normalizers()
    groups = {"random": [r for r in rows if r["stratum"] == "random"],
              "timing": [r for r in rows if r["stratum"].startswith("timing")],
              "all": rows}
    summary: dict = {"config": config_used(), "n_complete": len(rows), "n_images": len(data["images"]),
                     "models": {}, "composites": {}, "noise_floor": {}, "control_stored": {}, "reanchor": {}}

    for g, rs in groups.items():
        tf = {m: np.array([r[f"tf_{m}"] for r in rs]) for m in MUSIQ}
        pt = {m: np.array([r[f"pyiqa_{m}"] for r in rs]) for m in MUSIQ}
        summary["models"][g] = {m: model_stats(tf[m], pt[m], m, norm) for m in MUSIQ}
        ref = score_all(rs, tf, norm)
        summary["composites"][g] = {"dropin": composite_stats(ref, score_all(rs, pt, norm))}

    # reanchor: fit on even-id random images, evaluate on odd-id random images
    fit = [r for r in groups["random"] if r["id"] % 2 == 0]
    ev = [r for r in groups["random"] if r["id"] % 2 == 1]
    lines = {m: fit_line(np.array([r[f"pyiqa_{m}"] for r in fit]), np.array([r[f"tf_{m}"] for r in fit]))
             for m in MUSIQ}
    tf_ev = {m: np.array([r[f"tf_{m}"] for r in ev]) for m in MUSIQ}
    pt_ev = {m: np.array([r[f"pyiqa_{m}"] for r in ev]) for m in MUSIQ}
    mapped = {m: lines[m][0] * pt_ev[m] + lines[m][1] for m in MUSIQ}
    summary["reanchor"] = {
        "fit_n": len(fit), "eval_n": len(ev), "lines": {m: {"slope": s, "intercept": b} for m, (s, b) in lines.items()},
        "models": {m: model_stats(tf_ev[m], mapped[m], m, norm) for m in MUSIQ},
        "dropin_same_half": {m: model_stats(tf_ev[m], pt_ev[m], m, norm) for m in MUSIQ},
        "composites": composite_stats(score_all(ev, tf_ev, norm), score_all(ev, mapped, norm)),
        "composites_dropin_same_half": composite_stats(score_all(ev, tf_ev, norm), score_all(ev, pt_ev, norm)),
    }

    # noise floor: second pass over the timing stratum, same engine
    for engine in ("tf", "pyiqa"):
        rep = [r for r in groups["timing"] if r.get(f"{engine}_spaq_repeat") is not None]
        summary["noise_floor"][engine] = {
            m: {"n": len(rep),
                "max_abs": float(max((abs(r[f"{engine}_{m}_repeat"] - r[f"{engine}_{m}"]) for r in rep), default=0.0))}
            for m in MUSIQ}

    # control: stored SPAQ/AVA rows vs the TF Hub recompute, by model_version
    for m in MUSIQ:
        by_ver: dict = {}
        for r in rows:
            st = (r.get("stored") or {}).get(m)
            if st and st.get("raw") is not None:
                by_ver.setdefault(st.get("version") or "none", []).append((st["raw"], r[f"tf_{m}"]))
        summary["control_stored"][m] = {
            v: {"n": len(p), "median_abs": float(np.median([abs(a - b) for a, b in p])),
                "p95_abs": float(np.percentile([abs(a - b) for a, b in p], 95)),
                "spearman": spearman(np.array([a for a, _ in p]), np.array([b for _, b in p])) if len(p) > 2 else None}
            for v, p in sorted(by_ver.items())}

    summary["gates"] = {
        m: {"spearman_random": summary["models"]["random"][m]["spearman"],
            "spearman_ci95_random": summary["models"]["random"][m]["spearman_ci95"],
            "passes_rho": summary["models"]["random"][m]["spearman_ci95"][0] >= GATE_RHO}
        for m in MUSIQ}
    summary["gates"]["rating_dropin_random"] = summary["composites"]["random"]["dropin"]["rating"]
    summary["gates"]["rating_reanchor_eval"] = summary["reanchor"]["composites"]["rating"]
    return summary


# --------------------------------------------------------------------------- collect (gpu-shell)

def _read_jsonl(path: Path) -> dict:
    rows = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            rows[(r["id"], r["pass"])] = r
    return rows


def collect(out: Path, dest: Path) -> None:
    from modules.db_postgres import get_pg_connection, release_pg_connection

    cohort = json.loads((out / "cohort.json").read_text())
    tf = _read_jsonl(out / "tf_scores.jsonl")
    pt = _read_jsonl(out / "torch_scores.jsonl")
    ids = [r["id"] for r in cohort["images"]]
    conn = get_pg_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT image_id, model_name, raw_score, model_version FROM image_model_scores"
                    " WHERE image_id = ANY(%s) AND model_name IN ('spaq', 'ava') AND status = 'success'"
                    " AND NOT is_shadow", (ids,))
        stored: dict = {}
        for image_id, model, raw, version in cur.fetchall():
            stored.setdefault(image_id, {})[model] = {"raw": raw, "version": version}
    finally:
        release_pg_connection(conn)
    images = []
    for r in cohort["images"]:
        i = r["id"]
        row = {"id": i, "stratum": r["stratum"], "ext": r["ext"]}
        for m in MUSIQ:
            row[f"tf_{m}"] = (tf.get((i, "main")) or {}).get(m)
            row[f"pyiqa_{m}"] = (pt.get((i, "main")) or {}).get(f"pyiqa_{m}")
            if (i, "repeat") in tf:
                row[f"tf_{m}_repeat"] = tf[(i, "repeat")].get(m)
            if (i, "repeat") in pt:
                row[f"pyiqa_{m}_repeat"] = pt[(i, "repeat")].get(f"pyiqa_{m}")
        for m in FIXED:
            row[m] = (pt.get((i, "main")) or {}).get(m)
        row["seconds"] = {"tf": (tf.get((i, "main")) or {}).get("seconds"),
                          "torch": (pt.get((i, "main")) or {}).get("seconds")}
        row["stored"] = stored.get(i, {})
        images.append(row)
    env = {k: json.loads((out / f"{k}_env.json").read_text()) for k in ("tf", "torch") if (out / f"{k}_env.json").exists()}
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"seed": cohort["seed"], "dropouts": cohort["dropouts"], "env": env,
                                "images": images}, indent=1))
    print(json.dumps({"images": len(images), "complete": sum(all(
        r.get(k) is not None for k in ("tf_spaq", "pyiqa_spaq", "liqe")) for r in images)}))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--out", type=Path, default=Path(".agent/scratch/torch_engine/cohort_pipeline"))
    c.add_argument("--scores", type=Path, required=True)
    r = sub.add_parser("report")
    r.add_argument("--scores", type=Path, required=True)
    r.add_argument("--json", type=Path)
    args = ap.parse_args(argv)
    if args.cmd == "collect":
        collect(args.out, args.scores)
        return 0
    summary = report(args.scores)
    text = json.dumps(summary, indent=1)
    if args.json:
        args.json.write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
