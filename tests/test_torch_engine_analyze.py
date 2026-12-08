"""Unit tests for the T-2 analysis helpers (scripts/research/torch_engine/analyze.py)."""

import importlib.util
from pathlib import Path

import numpy as np

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "research" / "torch_engine" / "analyze.py"
_spec = importlib.util.spec_from_file_location("torch_engine_analyze", _PATH)
analyze = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(analyze)


def test_spearman_is_rank_based_and_handles_ties():
    a = np.array([1.0, 2.0, 2.0, 4.0])
    assert analyze.rankdata(a).tolist() == [1.0, 2.5, 2.5, 4.0]
    assert analyze.spearman(np.array([1.0, 2.0, 3.0]), np.array([10.0, 20.0, 90.0])) == 1.0


def test_wilson_interval_contains_the_rate():
    lo, hi = analyze.wilson(5, 1000)
    assert lo < 0.005 < hi
    assert hi < 0.012
    assert analyze.wilson(0, 1000)[0] < 1e-12


def test_fit_line_recovers_a_linear_map():
    x = np.linspace(0, 10, 50)
    slope, intercept = analyze.fit_line(x, 2.0 * x + 1.0)
    assert abs(slope - 2.0) < 1e-9 and abs(intercept - 1.0) < 1e-9


def test_composite_stats_counts_rating_changes_by_direction():
    ref = [{"technical": 0.5, "aesthetic": 0.5, "general": 0.5, "rating": 3, "label": "Green"}] * 3
    got = [dict(ref[0]), dict(ref[0], general=0.75, rating=4), dict(ref[0], general=0.25, rating=1, label="Red")]
    out = analyze.composite_stats(ref, got)
    assert (out["rating"]["changed"], out["rating"]["up"], out["rating"]["down"]) == (2, 1, 1)
    assert out["rating"]["max_step"] == 2
    assert out["label"]["changed"] == 1
    assert abs(out["general"]["max_abs"] - 0.25) < 1e-12


def test_normalizers_match_production_ranges():
    norm = analyze.normalizers()
    assert norm["spaq"](55.5) == 0.555
    assert norm["ava"](5.5) == 0.5
    assert norm["liqe"](3.0) == 0.5
