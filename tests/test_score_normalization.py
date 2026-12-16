"""Tests for score normalization, especially missing model handling."""
import pytest
from modules.score_normalization import (
    DEFAULT_COMPOSITE_WEIGHTS,
    DEFAULT_PERCENTILE_ANCHORS,
    compute_all,
    compute_composites,
    reload_config,
    rescale_percentile,
)


@pytest.fixture(autouse=True)
def default_fusion_config(monkeypatch):
    """Isolate tests from live config.json fusion/anchor overrides."""
    cfg = {
        "percentile_anchors": DEFAULT_PERCENTILE_ANCHORS,
        "scoring": {"fusion": DEFAULT_COMPOSITE_WEIGHTS},
        "composite_weights": DEFAULT_COMPOSITE_WEIGHTS,
    }
    monkeypatch.setattr("modules.score_normalization._config_cache", cfg)
    yield
    reload_config()


class TestComputeCompositesWithMissingModels:
    """Test that missing models don't corrupt composite scores."""

    def test_all_models_present(self):
        """With all models present, composites should compute normally."""
        scores = {"liqe": 0.85, "ava": 0.42, "spaq": 0.61}
        result = compute_composites(scores)
        assert 0.0 <= result["general"] <= 1.0
        assert 0.0 <= result["technical"] <= 1.0
        assert 0.0 <= result["aesthetic"] <= 1.0

    def test_single_model_present(self):
        """With only one model, composites should still be reasonable."""
        scores = {"liqe": 0.85}
        result = compute_composites(scores)
        # Technical weights topiq/spaq/liqe — with only liqe present it re-normalizes to liqe.
        assert result["technical"] > 0.0
        # General weights several models — re-normalization should keep it based on liqe alone.
        assert result["general"] > 0.0

    def test_missing_model_not_zero(self):
        """Missing models should NOT pull composites toward 0 (re-normalization)."""
        # Only liqe present — high value. Every composite weights liqe, so each should
        # re-normalize to liqe's rescaled score, not collapse toward 0.
        result_partial = compute_composites({"liqe": 0.85})
        for key in ("general", "technical", "aesthetic"):
            assert result_partial[key] > 0.5, f"{key} collapsed: {result_partial[key]}"

    def test_empty_scores(self):
        """Empty scores dict should return 0 for all composites."""
        result = compute_composites({})
        assert result["general"] == 0.0
        assert result["technical"] == 0.0
        assert result["aesthetic"] == 0.0

    def test_unknown_model_ignored(self):
        """Models not in the weight config should not affect results."""
        scores = {"liqe": 0.85, "ava": 0.42, "spaq": 0.61, "unknown_model": 0.99}
        result = compute_composites(scores)
        assert 0.0 <= result["general"] <= 1.0

    def test_compute_all_with_partial_scores(self):
        """compute_all should work with partial model scores."""
        scores = {"liqe": 0.70}
        result = compute_all(scores)
        assert "general" in result
        assert "technical" in result
        assert "aesthetic" in result
        assert "rating" in result
        assert "label" in result
        assert 1 <= result["rating"] <= 5

    def test_general_not_pulled_down_by_missing(self):
        """General score with only liqe should reflect liqe quality, not be penalized."""
        # High liqe score
        scores = {"liqe": 0.95}
        result = compute_composites(scores)
        # With re-normalization, general should be based purely on liqe's rescaled score
        # It should not be ~(liqe weight) * liqe (which would happen without re-normalization)
        assert result["general"] > 0.3  # Should be substantial, not halved


class TestRescalePercentile:
    """The low tail joins the p02-p98 line, so a higher score never maps lower (af-9sb6z)."""

    @pytest.mark.parametrize("model", sorted(DEFAULT_PERCENTILE_ANCHORS))
    def test_non_decreasing_over_the_whole_range(self, model):
        a = DEFAULT_PERCENTILE_ANCHORS[model]
        eps = 1e-6
        grid = {i / 10000 for i in range(10001)}
        for anchor in (a["p02"], a["p98"]):
            grid |= {anchor - eps, anchor, anchor + eps}
        values = [rescale_percentile(s, a["p02"], a["p98"]) for s in sorted(grid)]
        assert all(later >= earlier for earlier, later in zip(values, values[1:]))
        assert values[0] == 0.0 and values[-1] == 1.0

    def test_values_below_at_and_above_the_knee(self):
        # p02 0.2, p98 0.6: the line reaches 0.15 at 0.26
        assert rescale_percentile(0.13, 0.2, 0.6) == pytest.approx(0.075)
        assert rescale_percentile(0.26, 0.2, 0.6) == pytest.approx(0.15)
        assert rescale_percentile(0.40, 0.2, 0.6) == pytest.approx(0.5)

    def test_edge_inputs(self):
        assert rescale_percentile(-0.1, 0.2, 0.6) == 0.0
        assert rescale_percentile(0.3, 0.0, 0.6) == pytest.approx(0.5)  # no tail without a positive p02
        assert rescale_percentile(0.3, 0.6, 0.6) == 0.3  # degenerate anchors
