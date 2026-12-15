import pytest

from scripts.research.retrieval_eval import benchmark


def test_filtered_search():
    rows = [
        {"id": "x", "vec": [1, 0], "model": "m", "scope": "other"},
        {"id": "a", "vec": [1, 0], "model": "m", "scope": "s"},
        {"id": "old", "vec": [1, 0], "model": "legacy", "scope": "s"},
        {
            "id": "b",
            "vec": [0, 1],
            "model": "m",
            "scope": "s",
            "keywords": ["Heron"],
            "caption": "Blue heron",
        },
    ]
    report = benchmark(
        rows,
        {"vec": [1, 0], "model": "m", "scope": "s", "text": "heron", "returned": ["a"]},
        2,
    )
    assert report["exact"] == ["a", "b"]
    assert report["hybrid"][0] == "b"
    assert report["recall"] == 0.5
    assert report["shortfall"] == 1
    rows[1]["vec"] = [0, 0]
    with pytest.raises(ValueError):
        benchmark(rows, {"vec": [1, 0], "model": "m", "scope": "s", "text": "heron"}, 1)
