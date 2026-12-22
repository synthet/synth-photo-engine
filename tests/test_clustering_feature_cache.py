"""Feature cache entries are used only for the same input recipe and thumbnail file (af-v2kh6)."""

import os
from unittest.mock import patch

import numpy as np
from PIL import Image

from modules import clustering
from modules.clustering import ClusteringEngine


class CountingModel:
    """Returns a distinct vector per call so a cache hit and a recompute can be told apart."""

    def __init__(self):
        self.images = 0

    def predict(self, batch, verbose=0):
        out = []
        for _ in batch:
            self.images += 1
            out.append(np.full(4, float(self.images), dtype=np.float32))
        return np.array(out)


def _thumb(tmp_path, colour=(10, 20, 30), size=(64, 48)):
    path = tmp_path / "thumb.jpg"
    Image.new("RGB", size, colour).save(path)
    return str(path)


def _extract(cache_dir, path):
    engine = ClusteringEngine(cache_dir=str(cache_dir))
    engine.model = CountingModel()
    with patch.object(engine, "load_model"), \
            patch.object(clustering.db, "get_image_details", return_value={"image_hash": "h1", "hash_version": 2}):
        features, valid = engine.extract_features([path], original_paths=["/photos/a.nef"])
    assert valid == [0]
    return features[0], engine.model.images


def test_unchanged_thumbnail_is_served_from_the_cache(tmp_path):
    path = _thumb(tmp_path)
    first, computed = _extract(tmp_path / "cache", path)
    again, computed_again = _extract(tmp_path / "cache", path)
    assert computed == 1
    assert computed_again == 0
    np.testing.assert_array_equal(first, again)


def test_changed_thumbnail_is_recomputed(tmp_path):
    path = _thumb(tmp_path)
    _extract(tmp_path / "cache", path)
    _thumb(tmp_path, colour=(200, 10, 10), size=(48, 64))
    stat = os.stat(path)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    _, computed = _extract(tmp_path / "cache", path)
    assert computed == 1


def test_changed_recipe_is_recomputed(tmp_path):
    path = _thumb(tmp_path)
    _extract(tmp_path / "cache", path)
    with patch.object(clustering, "FEATURE_RECIPE", "another-recipe"):
        _, computed = _extract(tmp_path / "cache", path)
    assert computed == 1


def test_old_hash_only_entries_are_never_used(tmp_path):
    path = _thumb(tmp_path)
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    stale = np.full(4, -1.0, dtype=np.float32)
    old = {"h1\tv2": stale, "h1": stale}
    for name in ("feature_cache.npz", "feature_cache_v2.npz"):
        np.savez_compressed(cache_dir / name, cache=old)
    feature, computed = _extract(cache_dir, path)
    assert computed == 1
    assert not np.array_equal(feature, stale)
