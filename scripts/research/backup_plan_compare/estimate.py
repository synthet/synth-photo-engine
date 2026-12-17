"""Scale the re-scored stack sample up to the library (af-wipho). No GPU, no database.

    python .../estimate.py arms --dir <frozen> --scores <parity out dir>     # writes arm-sample-*.json
    (plan them with plans.ts)
    python .../estimate.py report --dir <frozen>                             # stratified totals, bootstrap 95% CI
    python .../estimate.py impute --dir <frozen> --draws 40                  # full-library arms for the drive plans

The planner decides every tier; this file only counts and scales. Stacks with fewer than three
photos that are not rejected cannot change tier, so they count as exact zeros.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from arms import SIZES, contested, load, write_arm  # noqa: E402

from modules.score_normalization import compute_all  # noqa: E402
from scripts.research.torch_engine.analyze import FIXED, MUSIQ, normalizers  # noqa: E402

BOOT = 2000


def rescored(scores_dir: Path) -> dict[str, dict[int, dict]]:
    """Composites per engine, with the normalization and the formula production uses."""
    norm = normalizers()
    raw: dict[str, dict[int, dict]] = {}
    for name in ("tf", "torch"):
        lines = (scores_dir / f"{name}_scores.jsonl").read_text(encoding="utf-8").splitlines()
        raw[name] = {r["id"]: r for r in map(json.loads, lines) if r["pass"] == "main"}
    out: dict[str, dict[int, dict]] = {"torch": {}, "tf": {}}
    for i, t in raw["torch"].items():
        fixed = {m: norm[m](t[m]) for m in FIXED}
        out["torch"][i] = compute_all(fixed | {m: norm[m](t[f"pyiqa_{m}"]) for m in MUSIQ})
        if i in raw["tf"]:
            out["tf"][i] = compute_all(fixed | {m: norm[m](raw["tf"][i][m]) for m in MUSIQ})
    return out


def arms(folder: Path, scores_dir: Path) -> None:
    rows, photos = load(folder)
    new = rescored(scores_dir)
    (folder / "rescored.json").write_text(json.dumps(new))
    stored = {i: p["score"] for i, p in photos.items()}
    formula = {i: compute_all(rows[i]["s"])["general"] for i in new["torch"]}
    write_arm(folder, "sample-formula", stored | formula)
    for name, scores in new.items():
        write_arm(folder, f"sample-{name}", stored | {i: s["general"] for i, s in scores.items()})
    for label, ref in (("stored", stored), ("stored inputs, current formula", formula)):
        d = np.array([new["torch"][i]["general"] - ref[i] for i in new["torch"]])
        print(json.dumps({"torch minus": label, "n": len(d), "mean": round(float(d.mean()), 4),
                          "mean_abs": round(float(np.abs(d).mean()), 4), "p95_abs": round(float(np.percentile(np.abs(d), 95)), 4)}))
    undecided = [i for i in new["torch"] if (rows[i]["pick"] or 0) == 0]
    print(json.dumps({"without_pick_decision": len(undecided),
                      "label_turns_red": sum(new["torch"][i]["label"] == "Red" != rows[i]["label"] for i in undecided)}))


def per_stack(folder: Path, arm: str, stacks: dict[int, list[int]], photos: dict, flagged: set[int]) -> dict[int, np.ndarray]:
    """[stacks changed, photos leaving the mirror, GiB leaving, GiB entering, changed drive, GiB, flagged picks leaving]"""
    was, now = (json.loads((folder / f"plan-{n}.json").read_text())["tiers"] for n in ("stored", arm))
    out = {}
    for s, members in stacks.items():
        left = [i for i in members if was[str(i)] == "mirror" != now[str(i)]]
        entered = [i for i in members if now[str(i)] == "mirror" != was[str(i)]]
        moved = [i for i in members if "mirror" not in (was[str(i)], now[str(i)]) and was[str(i)] != now[str(i)]]
        gib = [sum(photos[i]["sourceSize"] for i in x) / 2**30 for x in (left, entered, moved)]
        out[s] = np.array([bool(left), len(left), gib[0], gib[1], len(moved), gib[2], len(flagged.intersection(left))], float)
    return out


NAMES = ("stacks_changed", "left_mirror", "left_gib", "entered_gib", "changed_drive", "changed_drive_gib", "flagged_picks_left")


def report(folder: Path) -> None:
    rows, photos = load(folder)
    cohort = json.loads((folder / "cohort.json").read_text())
    stacks = contested(photos)
    flagged = {i for i in photos if rows[i]["pick"] == 1}
    rng = np.random.default_rng(980)
    result = {}
    for arm in ("sample-formula", "sample-tf", "sample-torch"):
        strata = cohort["strata"]
        drawn = {s: stacks[s] for h in strata.values() for s in h["stacks"]}
        values = per_stack(folder, arm, drawn, photos, flagged)
        total, boot, shares = np.zeros(len(NAMES)), np.zeros((BOOT, len(NAMES))), {}
        for k, h in strata.items():
            x = np.array([values[s] for s in h["stacks"]])
            total += h["population"] * x.mean(axis=0)
            fpc = np.sqrt(1 - len(x) / h["population"])  # part of each group was measured, not sampled
            for b in range(BOOT):
                m = x[rng.integers(0, len(x), len(x))].mean(axis=0)
                boot[b] += h["population"] * (x.mean(axis=0) + fpc * (m - x.mean(axis=0)))
            lo, hi = SIZES[int(k)]
            shares[f"{lo}-{hi}"] = round(float(x[:, 0].mean()), 3)
        lo, hi = np.percentile(boot, [2.5, 97.5], axis=0)
        result[arm] = {"share_of_stacks_changed_by_size": shares} | {
            n: {"estimate": round(float(t), 1), "ci95": [round(float(a), 1), round(float(b), 1)]}
            for n, t, a, b in zip(NAMES, total, lo, hi, strict=True)}
    exact = np.sum(list(per_stack(folder, "formula", stacks, photos, flagged).values()), axis=0)
    result["formula_exact"] = dict(zip(NAMES, [round(float(v), 1) for v in exact], strict=True))
    (folder / "estimate.json").write_text(json.dumps(result, indent=1))
    print(json.dumps(result, indent=1))


def impute(folder: Path, draws: int) -> None:
    """Full-library arms: an unscored stack borrows the score changes of a scored stack like it.

    Like it = same size group and main model version. A photo takes the change of the photo at the
    same relative rank, so changes shared by a whole stack stay shared. 'check' redoes this for the
    scored stacks, each borrowing from another one, to compare with what was measured.
    """
    rows, photos = load(folder)
    stacks = contested(photos)
    scored = {int(i): s["general"] for i, s in json.loads((folder / "rescored.json").read_text())["torch"].items()}
    stored = {i: p["score"] for i, p in photos.items()}

    def kind(members: list[int]) -> tuple:
        versions = [rows[i]["v"] for i in members]
        return next(k for k, (lo, hi) in enumerate(SIZES) if lo <= len(members) <= hi), max(sorted(set(versions)), key=versions.count)

    donors, by_size = defaultdict(list), defaultdict(list)
    for s, members in stacks.items():
        if all(i in scored for i in members):
            ranked = sorted(members, key=lambda i: -stored[i])
            donors[kind(members)].append((s, [scored[i] - stored[i] for i in ranked]))
            by_size[kind(members)[0]].append(donors[kind(members)][-1])

    def borrow(s: int, members: list[int], rng: random.Random, lenders: dict, spare: dict) -> dict[int, float]:
        pool = [d for d in lenders[kind(members)] if d[0] != s]
        if len(pool) < 5:
            pool = [d for d in spare[kind(members)[0]] if d[0] != s]
        change = rng.choice(pool)[1]
        ranked = sorted(members, key=lambda i: -stored[i])
        step = (len(change) - 1) / (len(ranked) - 1)
        return {i: min(1.0, max(0.0, round(stored[i] + change[round(r * step)], 4))) for r, i in enumerate(ranked)}

    for d in range(draws):
        rng = random.Random(f"980-{d}")
        # A fresh resample of the scored stacks per draw, so the spread includes the sampling error.
        lenders = defaultdict(list, {k: rng.choices(v, k=len(v)) for k, v in donors.items()})
        spare = {k: rng.choices(v, k=len(v)) for k, v in by_size.items()}
        full, check = dict(stored), dict(stored)
        for s, members in stacks.items():
            if all(i in scored for i in members):
                full.update({i: scored[i] for i in members})
                check.update(borrow(s, members, rng, lenders, spare))
            else:
                full.update(borrow(s, members, rng, lenders, spare))
        write_arm(folder, f"imputed-{d}", full)
        write_arm(folder, f"check-{d}", check)
    print(json.dumps({str(k): len(v) for k, v in donors.items()}))


def main() -> None:
    ap = argparse.ArgumentParser(description="Scale the re-scored stack sample up to the library")
    ap.add_argument("stage", choices=("arms", "report", "impute"))
    ap.add_argument("--dir", type=Path, required=True)
    ap.add_argument("--scores", type=Path)
    ap.add_argument("--draws", type=int, default=40)
    args = ap.parse_args()
    if args.stage == "arms":
        arms(args.dir, args.scores)
    elif args.stage == "report":
        report(args.dir)
    else:
        impute(args.dir, args.draws)


if __name__ == "__main__":
    main()
