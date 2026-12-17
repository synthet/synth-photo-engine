"""Put the plan comparisons of af-wipho into one results file. No GPU, no database.

    python scripts/research/backup_plan_compare/summarize.py --dir <frozen> --draws 20 --out results.json
"""
from __future__ import annotations

import argparse
import json
import sys
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from arms import contested, load  # noqa: E402
from compare import compare  # noqa: E402


def spread(values: list[float]) -> dict:
    return {"mean": round(sum(values) / len(values), 1), "min": min(values), "max": max(values)}


def merge(results: list) -> object:
    """Same-shaped nested results -> the mean, lowest and highest of every number."""
    first = results[0]
    if isinstance(first, dict):
        return {k: merge([r[k] for r in results]) for k in first}
    if isinstance(first, list):
        return spread([len(r) for r in results])
    return spread(results)


def between_drives(folder: Path, photos: dict, arm: str) -> dict:
    """Photos that are not rejected and on no drive while some drives still hold the old selection."""
    base, new = (json.loads((folder / f"plan-{n}.json").read_text()) for n in ("stored", arm))
    names = [d["name"] for d in base["drives"]]
    old, fresh = ([set(d["held"]) for d in p["drives"]] for p in (base, new))
    wanted = {int(i) for i, t in new["tiers"].items() if t != "rejected"}
    out = {}
    for done in [c for n in range(1, len(names)) for c in combinations(range(len(names)), n)]:
        held = set().union(*(fresh[k] if k in done else old[k] for k in range(len(names))))
        bare = wanted - held
        out[" + ".join(names[k] for k in done)] = {"photos": len(bare), "gib": round(sum(photos[i]["sourceSize"] for i in bare) / 2**30, 2)}
    return out


def picks_losing_mirror(folder: Path, rows: dict, arm: str) -> list[int]:
    was, now = (json.loads((folder / f"plan-{n}.json").read_text())["tiers"] for n in ("stored", arm))
    return sorted(int(i) for i in was if was[i] == "mirror" != now[i] and rows[int(i)]["pick"] == 1)


def main() -> None:
    ap = argparse.ArgumentParser(description="Put the plan comparisons of af-wipho into one results file")
    ap.add_argument("--dir", type=Path, required=True)
    ap.add_argument("--draws", type=int, default=20)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    rows, photos = load(args.dir)
    scored = json.loads((args.dir / "rescored.json").read_text())["torch"]
    by_version: dict[str, dict[str, int]] = {}
    plans = {n: json.loads((args.dir / f"plan-{n}.json").read_text())["tiers"] for n in ("stored", "sample-torch", "sample-tf")}
    for members in contested(photos).values():
        versions = {rows[i]["v"] for i in members}
        row = by_version.setdefault(versions.pop() if len(versions) == 1 else "mixed",
                                    {"contested_stacks": 0, "sampled": 0, "changed_torch": 0, "changed_tf": 0})
        row["contested_stacks"] += 1
        if all(str(i) in scored for i in members):
            row["sampled"] += 1
            for arm in ("torch", "tf"):
                row[f"changed_{arm}"] += any(plans["stored"][str(i)] == "mirror" != plans[f"sample-{arm}"][str(i)] for i in members)

    drives = json.loads((args.dir / "drives.json").read_text(encoding="utf-8"))
    size = {p["relPath"].replace("\\", "/").lower(): p["sourceSize"] for p in photos.values()}
    for d in drives:
        on_drive = {r["relPath"].replace("\\", "/").lower(): r["size"] for r in d["residents"]}
        d["other_version_kept"] = sum(k in size and size[k] != n for k, n in on_drive.items())
        d["not_in_library"] = sum(k not in size for k in on_drive)
    edited = sorted({e[0] for e in json.loads((args.dir / "edits.json").read_text())})
    stacks = contested(photos)
    results = {
        "drives": [{k: v for k, v in d.items() if k != "residents"} | {"residents": len(d["residents"])} for d in drives],
        "library": {"photos": len(photos), "contested_stacks": len(contested(photos)),
                    "contested_photos": sum(map(len, contested(photos).values()))},
        "sample": json.loads((args.dir / "estimate.json").read_text()),
        "sample_by_score_version": by_version,
        "formula_only": compare(args.dir, "stored", "formula"),
        "formula_and_labels": compare(args.dir, "stored", "formula-labels"),
        "rescore_measured_stacks_only": compare(args.dir, "stored", "sample-torch"),
        "imputation_check": merge([compare(args.dir, "stored", f"check-{d}") for d in range(args.draws)]),
        "hand_edited": {i: {"in_plan": i in photos, "rejected": i in photos and photos[i]["rejected"],
                             "contested_stack": i in photos and photos[i]["stackId"] in stacks, "rescored": str(i) in scored,
                             "tier_stored": plans["stored"].get(str(i)), "tier_rescored": plans["sample-torch"].get(str(i))} for i in edited},
        "no_copy_until_every_drive_is_updated": {
            "formula_only": between_drives(args.dir, photos, "formula"),
            "rescore_measured_stacks_only": between_drives(args.dir, photos, "sample-torch"),
            "rescore_imputed_library": merge([between_drives(args.dir, photos, f"imputed-{d}") for d in range(args.draws)])},
        "flagged_picks_losing_mirror_ids": {"formula_only": picks_losing_mirror(args.dir, rows, "formula"),
                                            "rescore_measured_stacks_only": picks_losing_mirror(args.dir, rows, "sample-torch")},
        "rescore_imputed_library": merge([compare(args.dir, "stored", f"imputed-{d}") for d in range(args.draws)]),
    }
    args.out.write_text(json.dumps(results, indent=1) + "\n")


if __name__ == "__main__":
    main()
