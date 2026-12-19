"""Offline pairwise preference evaluation: grouping, controls, coverage and blind sampling."""
import json

import numpy as np
import pytest

pytest.importorskip("sklearn")

from scripts.analysis import preference_pair_eval as ppe

FAST = {"trials": 200, "shuffles": 40}


def pair(i, shoot=None, **extra):
    return {
        "shoot": shoot or f"s{i}", "left": f"a{i}", "right": f"b{i}",
        "left_hash": f"L{i}", "right_hash": f"R{i}",
        "delta": [1.0], "baseline": 1.0, "winner": 1, "slice": "random", **extra,
    }


def signal_pairs(count=24):
    """The feature always names the winner; the baseline is right half the time."""
    rows = []
    for i in range(count):
        winner = 1 if i % 2 else -1
        rows.append(pair(i, winner=winner, delta=[2.0 * winner, 0.1], baseline=1.0))
    return rows


def noise_pairs(seed, baseline_right, groups=24, per_group=4):
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(groups * per_group):
        winner = int(rng.choice([-1, 1]))
        margin = winner if rng.random() < baseline_right else -winner
        rows.append(pair(i, shoot=f"s{i % groups}", winner=winner, baseline=margin, delta=rng.normal(size=3).tolist()))
    return rows


def test_a_real_signal_passes_on_held_out_pairs():
    report = ppe.evaluate(signal_pairs(), **FAST)
    assert report["accuracy"] == 1
    assert report["baseline_accuracy"] == 0.5
    assert report["passes"] is True
    assert report["shadow_only"] is True


def test_noise_does_not_pass_against_a_bad_baseline():
    reports = [ppe.evaluate(noise_pairs(seed, baseline_right=0.25), **FAST) for seed in range(8)]
    # Beating this baseline is easy, which is why it is not enough.
    assert sum(r["beats_baseline"] for r in reports) >= 6
    assert sum(r["passes"] for r in reports) <= 1


def test_pairs_linked_by_shoot_photo_or_rendition_share_a_group():
    rows = [pair(i) for i in range(8)]
    rows[1]["left_hash"] = rows[0]["right_hash"]
    rows[2]["left"] = rows[1]["left"]
    rows[3]["shoot"] = rows[2]["shoot"]
    groups = ppe.linked_groups(rows)
    assert len(set(groups[:4])) == 1
    assert len(set(groups)) == 5


def test_a_shoot_name_equal_to_a_photo_name_does_not_link():
    rows = [pair(0), pair(1, shoot="a0"), pair(2, left="L0")]
    assert len(set(ppe.linked_groups(rows))) == 3


def test_folds_keep_groups_whole_and_are_balanced():
    groups = np.repeat(np.arange(10), [8, 1, 1, 1, 1, 1, 1, 2, 2, 2])
    folds = ppe.assign_folds(groups)
    assert all(len(set(folds[groups == g])) == 1 for g in range(10))
    assert sorted(np.bincount(folds)) == [3, 3, 3, 3, 8]


@pytest.mark.parametrize("sizes, message", [([6, 2, 2], "One linked group"), ([2, 2], "three independent")])
def test_too_few_independent_pairs_are_refused(sizes, message):
    with pytest.raises(ValueError, match=message):
        ppe.assign_folds(np.repeat(np.arange(len(sizes)), sizes))


@pytest.mark.parametrize("change, message", [
    ({"delta": [float("nan")]}, "finite"),
    ({"winner": 0}, "winner"),
    ({"slice": "other"}, "slice"),
    ({"left": 7}, "non-empty strings"),
    ({"right": "a0"}, "with itself"),
])
def test_bad_rows_are_refused(change, message):
    rows = [pair(i) for i in range(6)]
    rows[0].update(change)
    with pytest.raises(ValueError, match=message):
        ppe.evaluate(rows, **FAST)


def test_a_pair_without_a_slice_is_refused():
    # The output of --sample has no slice. Scoring it would count the challenge pairs as random ones.
    rows = signal_pairs()
    del rows[5]["slice"]
    with pytest.raises(ValueError, match="slice"):
        ppe.evaluate(rows, **FAST)


def test_evaluate_keeps_linked_pairs_in_one_fold(monkeypatch):
    seen = []
    held_out_margins = ppe._held_out_margins

    def spy(x, winner, folds):
        seen.append(folds)
        return held_out_margins(x, winner, folds)

    monkeypatch.setattr(ppe, "_held_out_margins", spy)
    rows = noise_pairs(0, baseline_right=0.5, groups=8, per_group=4)
    groups = ppe.linked_groups(rows)
    ppe.evaluate(rows, **FAST)
    assert len(seen) == 1 + FAST["shuffles"]
    for folds in seen:
        assert len(set(folds)) > 1
        assert all(len(set(folds[groups == g])) == 1 for g in range(8))


def test_challenge_pairs_train_but_are_not_scored():
    rows = signal_pairs()
    for i in range(24, 30):
        rows.append(pair(i, delta=[2.0, 0.1], baseline=-1.0, slice="challenge"))
    report = ppe.evaluate(rows, **FAST)
    assert (report["pairs"], report["scored_pairs"], report["groups"]) == (30, 24, 24)
    assert report["baseline_accuracy"] == 0.5


def evidence(row, side, inside, **extra):
    return {
        "image_id": row[side], "rendition_hash": row[side + "_hash"], "extractor_version": "v1",
        "gates": {"region": True},
        "separation": {
            "mask_label": "preview_bbox", "subject_sharpness_mean": inside, "background_sharpness_mean": 3.0,
        },
        **extra,
    }


def with_evidence(row, left=9.0, right=4.0):
    return {**row, "left_evidence": evidence(row, "left", left), "right_evidence": evidence(row, "right", right)}


def test_subject_features_are_log_differences():
    assert ppe.subject_delta(with_evidence(pair(0))) == pytest.approx([np.log(2), 0])


@pytest.mark.parametrize("change", [
    {"rendition_hash": "stale"}, {"image_id": "other"}, {"extractor_version": "v2"}, {"gates": {"region": False}},
    {"gates": None}, {"separation": None},
])
def test_unusable_subject_evidence_is_not_covered(change):
    row = with_evidence(pair(0))
    row["right_evidence"].update(change)
    assert ppe.subject_delta(row) is None


@pytest.mark.parametrize("payload", [None, {}])
def test_absent_subject_evidence_is_not_covered(payload):
    assert ppe.subject_delta({**with_evidence(pair(0)), "left_evidence": payload}) is None
    assert ppe.subject_delta(pair(0)) is None


def test_subject_report_gives_coverage_and_compares_the_same_pairs():
    rows = []
    for i in range(30):
        winner = 1 if i % 2 else -1
        row = pair(i, winner=winner, delta=[0.0])
        rows.append(row if i >= 24 else with_evidence(row, *((9.0, 1.0) if winner > 0 else (1.0, 9.0))))
    report = ppe.evaluate_subject(rows, **FAST)
    assert (report["pairs"], report["covered_pairs"]) == (30, 24)
    assert report["without_subject"]["pairs"] == report["with_subject"]["pairs"] == 24
    assert report["without_subject"]["passes"] is False
    assert report["with_subject"]["passes"] is True
    with pytest.raises(ValueError, match="No pair"):
        ppe.evaluate_subject([pair(i) for i in range(6)], **FAST)


def candidates(count=40):
    return [pair(i, challenger=-1.0 if i < 12 else 1.0) for i in range(count)]


def test_sample_marks_slices_and_never_repeats_a_photo():
    rows = candidates()
    rows[2]["left"] = rows[0]["left"]
    picks = ppe.sample_pairs(rows, 16, seed=1)
    assert [name for _, name in picks].count("random") == 8
    assert all(i < 12 for i, name in picks if name == "challenge")
    photos = [rows[i][side] for i, _ in picks for side in ("left", "right")]
    assert len(photos) == len(set(photos))
    assert picks == ppe.sample_pairs(rows, 16, seed=1)
    assert picks != ppe.sample_pairs(rows, 16, seed=2)


def test_random_slice_is_not_tilted_towards_disagreement():
    rows = candidates()
    picked = [i for seed in range(300) for i, name in ppe.sample_pairs(rows, 16, seed) if name == "random"]
    assert np.mean(np.asarray(picked) < 12) == pytest.approx(12 / 40, abs=0.04)


def test_cli_hides_the_slice_from_the_reviewer(tmp_path, capsys):
    source, key = tmp_path / "pairs.jsonl", tmp_path / "key.jsonl"
    source.write_text("\n".join(map(json.dumps, candidates())), encoding="utf-8")
    argv = [str(source), "--sample", "8", "--seed", "3", "--key", str(key)]
    ppe.main(argv)
    blind = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    answers = [json.loads(line) for line in key.read_text(encoding="utf-8").splitlines()]
    assert all(set(row) == {"pair", "left", "right"} for row in blind)
    assert [row["pair"] for row in blind] == [row["pair"] for row in answers]
    with pytest.raises(FileExistsError):
        ppe.main(argv)
    with pytest.raises(SystemExit):
        ppe.main([str(source), "--sample", "8"])
