"""Unit tests for the ONNX engine study's analysis helpers (af-cbrl3). numpy only, no GPU."""

import importlib.util
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1] / "scripts" / "research" / "onnx_engines"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


analyze = _load("analyze")


def test_rankdata_averages_ties():
    assert analyze.rankdata(np.array([3.0, 1.0, 3.0, 2.0])).tolist() == [2.5, 0.0, 2.5, 1.0]


def test_spearman_of_a_monotonic_map_is_one():
    a = np.array([0.1, 0.4, 0.2, 0.9])
    assert analyze.spearman(a, a ** 3) == 1.0
    assert analyze.spearman(a, -a) == -1.0


def test_score_stats_applies_the_gate_on_the_score_span():
    ref = {"1": 1.0, "2": 2.0, "3": 3.0}
    close = {"1": 1.0 + 0.01, "2": 2.0, "3": 3.0}  # 0.01 / 4 = 0.0025 <= 0.005
    far = {"1": 1.0 + 0.04, "2": 2.0, "3": 3.0}  # 0.04 / 4 = 0.01 > 0.005
    assert analyze.score_stats(ref, close, "liqe")["equivalent"] is True
    assert analyze.score_stats(ref, far, "liqe")["equivalent"] is False


def test_score_stats_flags_non_finite_outputs():
    out = analyze.score_stats({"1": 0.5, "2": 0.6}, {"1": float("nan"), "2": 0.6}, "topiq")
    assert out["n_nonfinite"] == 1 and out["equivalent"] is False


def test_emb_stats_uses_cosine_not_scale():
    ref = np.array([[1.0, 0.0], [0.0, 2.0]], dtype=np.float32)
    assert analyze.emb_stats(ref, ref * 3.0)["equivalent"] is True
    assert analyze.emb_stats(ref, np.array([[0.0, 1.0], [0.0, 2.0]], dtype=np.float32))["equivalent"] is False
