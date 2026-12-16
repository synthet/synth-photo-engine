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


def test_score_stats_gates_on_the_fusion_anchor_width():
    # TOPIQ anchors p02 0.390 / p98 0.709: width 0.319, so the gate is |delta| <= 0.0016.
    ref = {"1": 0.50, "2": 0.60, "3": 0.70}
    close = {"1": 0.5015, "2": 0.60, "3": 0.70}
    far = {"1": 0.5020, "2": 0.60, "3": 0.70}
    assert analyze.score_stats(ref, close, "topiq")["equivalent"] is True
    assert analyze.score_stats(ref, far, "topiq")["equivalent"] is False


def test_rescale_matches_score_normalization():
    from modules.score_normalization import rescale_percentile

    unit = np.array([0.0, 0.2, 0.39, 0.40, 0.43, 0.5, 0.709, 0.9])
    want = [rescale_percentile(float(u), 0.390, 0.709) for u in unit]
    assert np.allclose(analyze.rescale("topiq", unit), want)


def test_general_delta_max_weights_each_model():
    ids = ["1"]
    ref = {"1": {"liqe": 3.0, "topiq": 0.5, "arniqa": 0.6}}
    outs = {"liqe": {"1": [3.0]}, "topiq": {"1": [0.5 + 0.0319]}, "arniqa": {"1": [0.6]}}
    # +0.0319 TOPIQ = +0.1 rescaled; general weight 0.13 of 1.0
    assert abs(analyze.general_delta_max(ref, outs, ids) - 0.013) < 1e-9


def test_score_stats_flags_non_finite_outputs():
    out = analyze.score_stats({"1": 0.5, "2": 0.6}, {"1": float("nan"), "2": 0.6}, "topiq")
    assert out["n_nonfinite"] == 1 and out["equivalent"] is False


def test_emb_stats_uses_cosine_not_scale():
    ref = np.array([[1.0, 0.0], [0.0, 2.0]], dtype=np.float32)
    assert analyze.emb_stats(ref, ref * 3.0)["equivalent"] is True
    assert analyze.emb_stats(ref, np.array([[0.0, 1.0], [0.0, 2.0]], dtype=np.float32))["equivalent"] is False
