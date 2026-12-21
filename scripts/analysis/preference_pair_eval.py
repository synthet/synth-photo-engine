#!/usr/bin/env python3
"""Offline evaluation of a learned ranking on blind pairwise choices.

Reads one JSON object per line and prints a JSON report. It uses no database, model or GPU, and
nothing imports it: a passing result is evidence for a review, not a switch.

Each line is one decided pair:
  shoot, left, right, left_hash, right_hash   non-empty strings naming the shoot, photos, renditions
  delta      feature differences, left minus right
  baseline   the current ranking's margin, left minus right
  winner     1 when left won, -1 when right won
  slice      "random" or "challenge", joined from the --key file; only random pairs are scored
  left_evidence, right_evidence   optional visual evidence payloads, for --subject

Pairs that share a shoot, a photo or a rendition stay in one fold, and each such group counts once.
There is no untouched holdout: don't choose features or thresholds on this report and then quote it.

  python scripts/analysis/preference_pair_eval.py pairs.jsonl [--subject]
  python scripts/analysis/preference_pair_eval.py candidates.jsonl --sample 40 --seed 7 --key key.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from modules.score_analytics.study import connected_components

IDENTITY = ("shoot", "left", "right", "left_hash", "right_hash")
SIDES = ("left", "right")


def linked_groups(rows) -> np.ndarray:
    """Number the groups of pairs connected by a shoot, a photo or a rendition."""
    shared = defaultdict(list)
    for i, row in enumerate(rows):
        if not all(isinstance(row.get(k), str) and row[k].strip() for k in IDENTITY):
            raise ValueError(f"Pair {i}: {', '.join(IDENTITY)} must be non-empty strings")
        if row["left"] == row["right"] or row["left_hash"] == row["right_hash"]:
            raise ValueError(f"Pair {i} compares a photo with itself")
        for side in SIDES:
            shared["photo", row[side]].append(i)
            shared["rendition", row[side + "_hash"]].append(i)
    parts = connected_components(
        [{"id": i, "session": row["shoot"]} for i, row in enumerate(rows)],
        [{"image_ids": ids} for ids in shared.values()],
    )
    return np.unique([parts[i] for i in range(len(rows))], return_inverse=True)[1]


def assign_folds(groups, folds=5) -> np.ndarray:
    """Give each group, largest first, to the emptiest fold."""
    sizes = np.bincount(groups)
    if len(sizes) < 3:
        raise ValueError("Need at least three independent groups")
    if sizes.max() * 2 > len(groups):
        raise ValueError(f"One linked group holds {sizes.max()} of {len(groups)} pairs; add other shoots")
    load = np.zeros(min(folds, len(sizes)))
    fold_of = np.empty(len(sizes), dtype=int)
    for group in np.argsort(-sizes, kind="stable"):
        fold_of[group] = load.argmin()
        load[fold_of[group]] += sizes[group]
    return fold_of[groups]


def _held_out_margins(x, winner, folds) -> np.ndarray:
    margins = np.empty(len(x))
    for fold in np.unique(folds):
        test = folds == fold
        scale = np.sqrt(np.mean(x[~test] ** 2, axis=0))
        scale[scale < 1e-8] = 1
        train = x[~test] / scale
        # Each pair is seen both ways round, so swapping its sides negates the prediction.
        model = LogisticRegression(fit_intercept=False)
        model.fit(np.vstack([train, -train]), np.concatenate([winner[~test], -winner[~test]]))
        margins[test] = model.decision_function(x[test] / scale)
    return margins


def evaluate(rows, *, groups=None, trials=1000, shuffles=199, seed=42) -> dict:
    """Compare held-out predictions with the current ranking and with chance."""
    groups = linked_groups(rows) if groups is None else np.unique(groups, return_inverse=True)[1]
    folds = assign_folds(groups)
    x = np.asarray([r["delta"] for r in rows], dtype=float)
    winner = np.asarray([r["winner"] for r in rows], dtype=float)
    baseline = np.asarray([r["baseline"] for r in rows], dtype=float)
    slices = [r.get("slice") for r in rows]
    if x.ndim != 2 or not x.shape[1] or not np.isfinite(x).all() or not np.isfinite(baseline).all():
        raise ValueError("delta and baseline must be finite numbers")
    if not np.isin(winner, [-1, 1]).all():
        raise ValueError("winner must be 1 or -1")
    if not set(slices) <= {"random", "challenge"}:
        raise ValueError("Every pair needs a slice, random or challenge; join the --key file")
    scored = np.asarray(slices) == "random"
    _, scored_groups = np.unique(groups[scored], return_inverse=True)
    if len(set(scored_groups)) < 3:
        raise ValueError("Need randomly chosen pairs from at least three independent groups")

    def accuracy(margin, labels):
        # A tie earns half. Each group counts once, however many pairs it has.
        credit = (np.sign(margin[scored]) * labels[scored] + 1) / 2
        return np.bincount(scored_groups, weights=credit) / np.bincount(scored_groups)

    learned = accuracy(_held_out_margins(x, winner, folds), winner)
    current = accuracy(baseline, winner)
    gain = learned - current

    rng = np.random.default_rng(seed)
    count = len(gain)
    draws = rng.integers(0, count, (trials, count))
    lower = {"accuracy": learned[draws].mean(axis=1), "gain": gain[draws].mean(axis=1)}

    # Shuffled labels: flip the winners of a whole group together, then refit.
    null = []
    for _ in range(shuffles):
        labels = winner * rng.choice([-1, 1], groups.max() + 1)[groups]
        null_learned = accuracy(_held_out_margins(x, labels, folds), labels)
        null.append((null_learned.mean(), (null_learned - accuracy(baseline, labels)).mean()))
    null = np.asarray(null)

    def p_value(column, observed):
        return float((1 + np.sum(null[:, column] >= observed)) / (shuffles + 1))

    report = {
        "pairs": len(rows),
        "scored_pairs": int(scored.sum()),
        "groups": count,
        "accuracy": float(learned.mean()),
        "accuracy_ci95": np.quantile(lower["accuracy"], [0.025, 0.975]).tolist(),
        "chance_p": p_value(0, learned.mean()),
        "baseline_accuracy": float(current.mean()),
        "gain": float(gain.mean()),
        "gain_ci95": np.quantile(lower["gain"], [0.025, 0.975]).tolist(),
        "gain_p": p_value(1, gain.mean()),
        "shadow_only": True,
    }
    report["beats_chance"] = report["accuracy_ci95"][0] > 0.5 and report["chance_p"] < 0.05
    report["beats_baseline"] = report["gain_ci95"][0] > 0 and report["gain_p"] < 0.05
    # A ranking at chance "beats" a baseline that is worse than chance, so both are required.
    report["passes"] = report["beats_chance"] and report["beats_baseline"]
    return report


def subject_delta(row) -> list[float] | None:
    """Focus differences inside and outside the subject box, or None without usable evidence."""
    values, versions = [], set()
    for side in SIDES:
        evidence = row.get(side + "_evidence") or {}
        separation = evidence.get("separation") or {}
        focus = [separation.get(k + "_sharpness_mean") for k in ("subject", "background")]
        if (
            str(evidence.get("image_id")) != row[side]
            or evidence.get("rendition_hash") != row[side + "_hash"]
            or not evidence.get("extractor_version")
            or (evidence.get("gates") or {}).get("region") is not True
            or separation.get("mask_label") != "preview_bbox"
            or not all(type(v) in (int, float) and np.isfinite(v) and v >= 0 for v in focus)
        ):
            return None
        versions.add(evidence["extractor_version"])
        values.append(np.log1p(focus))
    return (values[0] - values[1]).tolist() if len(versions) == 1 else None


def evaluate_subject(rows, **options) -> dict:
    """Run both feature sets on the pairs whose photos both have subject evidence."""
    groups = linked_groups(rows)
    deltas = [subject_delta(row) for row in rows]
    covered = [i for i, delta in enumerate(deltas) if delta is not None]
    if not covered:
        raise ValueError("No pair has usable subject evidence for both photos")
    plain = [rows[i] for i in covered]
    subject = [{**rows[i], "delta": [*rows[i]["delta"], *deltas[i]]} for i in covered]
    return {
        "pairs": len(rows),
        "covered_pairs": len(covered),
        "without_subject": evaluate(plain, groups=groups[covered], **options),
        "with_subject": evaluate(subject, groups=groups[covered], **options),
    }


def sample_pairs(rows, size, seed) -> list[tuple[int, str]]:
    """Pick (index, slice) for blind review, half at random and half where the rankings disagree.

    The random half is drawn first, so it stays an unbiased sample of the candidates. No photo
    appears twice. The result is shorter than ``size`` when the candidates run out.
    """
    if size < 2:
        raise ValueError("Sample at least two pairs")
    rng = np.random.default_rng(seed)
    order = rng.permutation(len(rows)).tolist()
    disagree = [i for i in order if rows[i]["baseline"] * rows[i]["challenger"] < 0]
    picked, seen = [], set()
    for name, pool, target in (("random", order, size - size // 2), ("challenge", disagree, size // 2)):
        taken = 0
        for i in pool:
            photos = {(suffix, rows[i][side + suffix]) for side in SIDES for suffix in ("", "_hash")}
            if taken < target and len(photos) == 4 and not photos & seen:
                picked.append((i, name))
                seen |= photos
                taken += 1
    rng.shuffle(picked)
    return [(int(i), str(name)) for i, name in picked]


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pairs", type=Path)
    parser.add_argument("--subject", action="store_true", help="also evaluate with subject focus evidence")
    parser.add_argument("--sample", type=int, help="pick this many pairs for blind review instead")
    parser.add_argument("--key", type=Path, help="with --sample: new file that records each pair's slice")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)
    if (args.sample is None) != (args.key is None):
        parser.error("--sample and --key go together")

    with args.pairs.open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    if args.sample is None:
        print(json.dumps((evaluate_subject if args.subject else evaluate)(rows, seed=args.seed), indent=2))
        return
    picks = sample_pairs(rows, args.sample, args.seed)
    # The reviewer sees neither the slice nor the rankings. Show the sides in random order.
    with args.key.open("x", encoding="utf-8") as key:
        for index, name in picks:
            key.write(json.dumps({"pair": index, "slice": name}) + "\n")
    for index, _ in picks:
        print(json.dumps({"pair": index, "left": rows[index]["left"], "right": rows[index]["right"]}))


if __name__ == "__main__":
    main()
