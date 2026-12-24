import numpy as np

from modules.keyword_relevance import accept_independent
from modules.visual_evidence.grids import separation_metrics


def test_subject_measurement():
    y, x = np.indices((80, 80))
    mask = x < 40
    grey = ((x + y) % 2) * np.where(mask, 100, 10)
    assert separation_metrics(grey, mask)[2] > 10
    assert separation_metrics(grey, None) == (None, None, None)
    assert separation_metrics(grey, mask & False) == (None, None, None)


def test_stable_keywords():
    assert accept_independent(["a"], [0.35], 0.25) == ["a"]
    assert accept_independent(["a", "b", "c"], [0.35, 0.1, 0.1], 0.25) == ["a"]
