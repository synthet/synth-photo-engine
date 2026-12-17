"""Score arms and the stack sample for plans.ts (af-wipho). No GPU, no database: reads the frozen export.

    python scripts/research/backup_plan_compare/arms.py formula --dir <frozen>
    python scripts/research/backup_plan_compare/arms.py sample --dir <frozen> --stacks 300 300 200
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

from modules import score_normalization as norm  # noqa: E402

SIZES = ((3, 5), (6, 12), (13, 10**6))


def rescale_before_980(score: float, p02: float, p98: float) -> float:
    """rescale_percentile as it was when the stored scores were written (before PR #980)."""
    if p98 <= p02:
        return score
    if score <= p02:
        return 0.15 * (score / p02) if p02 > 0 and score >= 0 else 0.0
    return max(0.0, min(1.0, (score - p02) / (p98 - p02)))


def is_rejected(pick: int | None, label: str | None) -> bool:
    """Gallery's effectivePickStatusExpr = -1."""
    return pick == -1 or ((pick or 0) == 0 and label == "Red")


def load(folder: Path) -> tuple[dict[int, dict], dict[int, dict]]:
    rows = {r["id"]: r for r in json.loads((folder / "db.json").read_text())}
    photos = {p["id"]: p for p in json.loads((folder / "photos.json").read_text(encoding="utf-8"))}
    return rows, photos


def write_arm(folder: Path, name: str, scores: dict[int, float], rejected: list[int] | None = None) -> None:
    arm = {"name": name, "scores": scores}
    if rejected is not None:
        arm["rejected"] = rejected
    (folder / f"arm-{name}.json").write_text(json.dumps(arm))


def contested(photos: dict[int, dict]) -> dict[int, list[int]]:
    """Stacks where a score can change the tier: more than two photos that are not rejected."""
    stacks = defaultdict(list)
    for p in photos.values():
        if p["stackId"] is not None and not p["rejected"]:
            stacks[p["stackId"]].append(p["id"])
    return {s: sorted(m) for s, m in stacks.items() if len(m) > 2}


def formula(folder: Path) -> None:
    rows, photos = load(folder)
    wrong_flag = sum(is_rejected(rows[i]["pick"], rows[i]["label"]) != photos[i]["rejected"] for i in photos)
    stale = sum(rows[i]["g"] != p["score"] for i, p in photos.items())

    current = norm.rescale_percentile
    norm.rescale_percentile = rescale_before_980
    off = [(i, r["v"], abs(norm.compute_composites(r["s"])["general"] - r["g"])) for i, r in rows.items()]
    norm.rescale_percentile = current
    by_version = defaultdict(list)
    for _, version, d in off:
        by_version[version].append(d)
    print(json.dumps({"rejected_flag_mismatch": wrong_flag, "photo_score_mismatch": stale, "control_old_formula": {
        v: {"n": len(d), "off_by_more_than_0.0002": sum(x > 0.0002 for x in d), "max": round(max(d), 4)}
        for v, d in sorted(by_version.items())}}, indent=1))

    new = {i: norm.compute_all(rows[i]["s"]) for i in photos}
    moved = [i for i in photos if abs(new[i]["general"] - rows[i]["g"]) > 0.0002]
    write_arm(folder, "stored", {i: p["score"] for i, p in photos.items()})
    write_arm(folder, "formula", {i: n["general"] for i, n in new.items()})
    relabel = [i for i in photos if is_rejected(rows[i]["pick"], new[i]["label"])]
    write_arm(folder, "formula-labels", {i: n["general"] for i, n in new.items()}, relabel)
    print(json.dumps({"general_score_moved": len(moved), "label_changed": sum(new[i]["label"] != rows[i]["label"] for i in photos),
                      "rejected_stored": sum(p["rejected"] for p in photos.values()), "rejected_after_relabel": len(relabel)}))

    gaps, sizes = [], defaultdict(lambda: [0, 0])
    for members in contested(photos).values():
        ranked = sorted((photos[i]["score"] for i in members), reverse=True)
        gaps.append(ranked[1] - ranked[2])
        k = next(n for n, (lo, hi) in enumerate(SIZES) if lo <= len(members) <= hi)
        sizes[k][0] += 1
        sizes[k][1] += len(members)
    gaps.sort()
    print(json.dumps({"contested_stacks": len(gaps), "by_size": {f"{SIZES[k][0]}-{SIZES[k][1]}": v for k, v in sorted(sizes.items())},
                      "gap_rank2_rank3": {q: round(gaps[int(q / 100 * (len(gaps) - 1))], 4) for q in (5, 10, 25, 50, 75)},
                      "gap_under_0.01": sum(g < 0.01 for g in gaps)}))


def sample(folder: Path, per_size: list[int], seed: int) -> None:
    _, photos = load(folder)
    strata = defaultdict(list)
    for stack, members in sorted(contested(photos).items()):
        strata[next(n for n, (lo, hi) in enumerate(SIZES) if lo <= len(members) <= hi)].append(stack)
    stacks = contested(photos)
    images, drawn = [], {}
    for k, pool in sorted(strata.items()):
        chosen = random.Random(f"{seed}-{k}").sample(pool, min(per_size[k], len(pool)))
        drawn[k] = {"population": len(pool), "drawn": len(chosen), "stacks": chosen}
        images += [{"id": i, "stratum": f"stack_{k}"} for s in chosen for i in stacks[s]]
    (folder / "cohort.json").write_text(json.dumps({"seed": seed, "sizes": SIZES, "strata": drawn, "images": images}))
    print(json.dumps({"photos": len(images), **{str(k): [v["population"], v["drawn"]] for k, v in drawn.items()}}))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("stage", choices=("formula", "sample"))
    ap.add_argument("--dir", type=Path, required=True)
    ap.add_argument("--stacks", type=int, nargs=3, default=(300, 300, 200), help="stacks to draw per size group")
    ap.add_argument("--seed", type=int, default=980)
    args = ap.parse_args()
    if args.stage == "formula":
        formula(args.dir)
    else:
        sample(args.dir, list(args.stacks), args.seed)


if __name__ == "__main__":
    main()
