"""Offline exact cosine and rank-fusion comparison over a permitted export."""

import argparse
import json
import re
from pathlib import Path

import numpy as np


def _vector(values):
    v = np.asarray(values, dtype=float)
    norm = np.linalg.norm(v)
    if v.ndim != 1 or not np.isfinite(norm) or norm == 0:
        raise ValueError("Need a finite, nonzero embedding")
    return v / norm


def benchmark(rows, query, k):
    if k < 1 or not query["model"] or not query["scope"]:
        raise ValueError("Specify a model, scope and positive page size")
    text = query["text"].strip().casefold()
    tokens = set(re.findall(r"\w+", text))
    vector = _vector(query["vec"])
    cosine, lexical, exact_tags = {}, {}, {}
    for row in rows:
        if (row["scope"], row["model"]) != (query["scope"], query["model"]):
            continue
        key = str(row["id"])
        if key in cosine:
            raise ValueError("Duplicate retrieval ID")
        cosine[key] = float(_vector(row["vec"]) @ vector)
        if text and text in {kw.casefold() for kw in row.get("keywords", [])}:
            exact_tags[key] = 1
        matched = tokens.intersection(
            re.findall(r"\w+", row.get("caption", "").casefold())
        )
        if matched:
            lexical[key] = len(matched)

    def order(scores):
        return sorted(scores, key=lambda item: (-scores[item], item))

    fused = {}
    for channel in (cosine, lexical, exact_tags):
        for rank, key in enumerate(order(channel), 1):
            fused[key] = fused.get(key, 0) + 1 / (60 + rank)
    exact = order(cosine)[:k]
    got = [str(key) for key in query.get("returned", [])[:k]]
    if len(got) != len(set(got)) or not set(got).issubset(cosine):
        raise ValueError("Returned IDs outside eligible set or duplicated")
    return {
        "exact": exact,
        "hybrid": order(fused)[:k],
        "shortfall": len(exact) - len(got),
        "recall": len(set(got).intersection(exact)) / len(exact) if exact else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    data = json.loads(args.fixture.read_text(encoding="utf8"))
    print(json.dumps([benchmark(data["rows"], q, args.limit) for q in data["queries"]]))
