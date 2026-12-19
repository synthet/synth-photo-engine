"""The control and context figures of the af-wipho report. No GPU, no database.

    python scripts/research/backup_plan_compare/checks.py --dir <frozen>     # writes checks.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from arms import contested, load, rescale_before_980  # noqa: E402

from modules import score_normalization as norm  # noqa: E402
from scripts.research.torch_engine.analyze import normalizers  # noqa: E402

# General-score weights and anchors of earlier releases (git history of modules/score_normalization.py).
EARLIER = [
    ({"liqe": 0.45, "ava": 0.30, "spaq": 0.25}, {"liqe": (0.360, 0.998), "ava": (0.303, 0.506), "spaq": (0.267, 0.745)}),
    ({"liqe": 0.45, "ava": 0.30, "spaq": 0.25}, {"liqe": (0.311, 0.998), "ava": (0.301, 0.524), "spaq": (0.257, 0.760)}),
    ({"liqe": 0.38, "spaq": 0.32, "topiq": 0.15, "ava": 0.15},
     {"liqe": (0.311, 0.998), "ava": (0.301, 0.524), "spaq": (0.257, 0.760), "topiq": (0.390, 0.709)}),
]


def stats(values: list[float]) -> dict:
    x = np.abs(np.array(values))
    return {"n": len(x), "median": round(float(np.median(x)), 4), "mean": round(float(x.mean()), 4),
            "p95": round(float(np.percentile(x, 95)), 4), "max": round(float(x.max()), 4)}


def main() -> None:
    ap = argparse.ArgumentParser(description="The control and context figures of the af-wipho report")
    ap.add_argument("--dir", type=Path, required=True)
    args = ap.parse_args()
    rows, photos = load(args.dir)
    new = json.loads((args.dir / "rescored.json").read_text())
    torch, tf = ({int(i): s for i, s in new[k].items()} for k in ("torch", "tf"))

    current = norm.rescale_percentile
    norm.rescale_percentile = rescale_before_980
    off = [abs(norm.compute_composites(r["s"])["general"] - r["g"]) for r in rows.values()]
    norm.rescale_percentile = current

    drift, engine = defaultdict(list), defaultdict(list)
    for i, s in tf.items():
        drift[rows[i]["v"]].append(s["general"] - norm.compute_composites(rows[i]["s"])["general"])
        engine[rows[i]["v"]].append(torch[i]["general"] - s["general"])

    unit = normalizers()
    raw: dict[int, dict] = {}
    for name, models in (("torch", ("liqe", "topiq", "arniqa")), ("tf", ("spaq", "ava"))):
        for line in (args.dir / "scores" / f"{name}_scores.jsonl").read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            raw.setdefault(r["id"], {}).update({m: unit[m](r[m]) for m in models})
    old = [i for i in tf if rows[i]["v"] == "5.1.0"]
    parts = {"+".join(g): stats([norm.compute_composites(rows[i]["s"] | {m: raw[i][m] for m in g})["general"]
                                 - norm.compute_composites(rows[i]["s"])["general"] for i in old])
             for g in (("spaq", "ava", "liqe"), ("topiq", "arniqa"))}

    gaps = []
    for members in contested(photos).values():
        best = sorted((photos[i]["score"] for i in members), reverse=True)
        gaps.append(best[1] - best[2])

    undecided = [i for i in torch if (rows[i]["pick"] or 0) == 0]
    differs = json.loads((args.dir / "xmpdiff.json").read_text())  # [id, sidecar rating, stored rating, ...]

    def earlier_rating(i: int) -> set[int]:
        out = set()
        for weights, anchors in EARLIER:
            x = sum(w * rescale_before_980(rows[i]["s"][m], *anchors[m]) for m, w in weights.items())
            out.add(norm.score_to_rating(round(x / sum(weights.values()), 4)))
        return out

    unexplained = [r for r in differs if r[1] not in earlier_rating(r[0])]
    folders = defaultdict(int)
    for r in unexplained:
        day = re.search(r"\d{4}-\d\d-\d\d", r[6])
        folders[day.group(0) if day else "none"] += 1
    result = {
        "stored_score_control": {"photos": len(off), "largest_difference": round(max(off), 6)},
        "images_in_database": len(rows), "images_in_plans": len(photos),
        "tf_recompute_minus_stored_current_formula": {v: stats(d) for v, d in sorted(drift.items())},
        "5.1.0_drift_when_only_these_are_replaced": parts,
        "torch_minus_tf": {v: stats(d) for v, d in sorted(engine.items())},
        "gap_between_second_and_third": {"stacks": len(gaps), "median": round(float(np.median(gaps)), 4)},
        "recorded_input_hashes": {k: v for k, v in json.loads((args.dir / "scores" / "verify.json").read_text()).items() if k != "differ"},
        "sample_torch_against_stored": {"photos": len(torch), "star_rating_changes": sum(torch[i]["rating"] != rows[i]["rating"] for i in torch),
                                        "colour_label_changes": sum(torch[i]["label"] != rows[i]["label"] for i in torch)},
        "turn_red_without_pick_decision": {"photos": len(undecided), "turn_red": sum(torch[i]["label"] == "Red" != rows[i]["label"] for i in undecided)},
        "star_ratings_not_from_score": sum(r["rating"] != norm.score_to_rating(r["g"]) for r in rows.values()),
        "sidecar_rating_differs": {"photos": len(differs), "match_an_earlier_release": len(differs) - len(unexplained),
                                   "unexplained": len(unexplained), "capture_days": len(folders), "largest_day": max(folders.values())},
    }
    (args.dir / "checks.json").write_text(json.dumps(result, indent=1))
    (args.dir / "sidecar.json").write_text(json.dumps({"differs": [r[0] for r in differs], "unexplained": [r[0] for r in unexplained]}))
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
