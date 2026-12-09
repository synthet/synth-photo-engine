"""
Tests for modules/bird_species.py — BioCLIP 2 bird species classification.

All tests in this file are runnable without GPU or ML dependencies unless
explicitly marked with @pytest.mark.ml.

Run with:
    pytest tests/test_bird_species.py -v -m "not ml"
"""

import json
import threading
import pytest

from modules.bird_species import (
    BirdSpeciesRunner,
    BioCLIPClassifier,
    _load_default_species,
    _get_image_ids_with_species_keyword,
)


@pytest.fixture(autouse=True)
def _legacy_species_path(monkeypatch):
    """Runner unit tests cover the legacy path; authority publication has PostgreSQL proofs."""
    monkeypatch.setattr(BirdSpeciesRunner, "_process_authority_species", lambda self, *a, **k: None)


# ──────────────────────────────────────────────────────────────────────────────
# _load_default_species
# ──────────────────────────────────────────────────────────────────────────────

def test_load_default_species_returns_list():
    species = _load_default_species()
    assert isinstance(species, list)
    assert len(species) > 0


def test_load_default_species_skips_comments_and_blanks():
    species = _load_default_species()
    for name in species:
        assert not name.startswith("#"), f"Comment line leaked into species list: {name!r}"
        assert name.strip() != "", "Blank entry found in species list"


def test_load_default_species_missing_file(tmp_path, monkeypatch):
    import modules.bird_species as bs
    monkeypatch.setattr(bs, "_DEFAULT_SPECIES_LIST_PATH", tmp_path / "nonexistent.txt")
    result = bs._load_default_species()
    assert result == []


# ──────────────────────────────────────────────────────────────────────────────
# BirdSpeciesRunner — state machine
# ──────────────────────────────────────────────────────────────────────────────

def test_runner_initial_state():
    runner = BirdSpeciesRunner()
    is_running, log_text, status_msg, current, total = runner.get_status()
    assert is_running is False
    assert status_msg == "Idle"
    assert current == 0
    assert total == 0
    assert log_text == ""


def test_runner_already_running_guard():
    runner = BirdSpeciesRunner()
    runner.is_running = True
    result = runner.start_batch("/some/path")
    assert result == "Error: Already running."


def test_runner_stop_sets_stop_event():
    runner = BirdSpeciesRunner()
    assert not runner.stop_event.is_set()
    runner.stop()
    assert runner.stop_event.is_set()


def test_runner_start_batch_spawns_thread(monkeypatch):
    """start_batch() should set is_running=True and start a daemon thread."""
    runner = BirdSpeciesRunner()
    threads_started = []

    class _FakeThread:
        def __init__(self, target, name, daemon):
            self._target = target
        def start(self):
            threads_started.append(True)

    monkeypatch.setattr(threading, "Thread", _FakeThread)

    # Patch _run_batch_internal to be a no-op so the thread body doesn't execute
    monkeypatch.setattr(runner, "_run_batch_internal", lambda *a, **kw: None)

    # Patch db.create_job so we don't need a DB
    import modules.db as _db
    monkeypatch.setattr(_db, "create_job", lambda *a, **kw: 99)

    result = runner.start_batch(None, job_id=1)
    assert result == "Started"
    assert runner.is_running is True
    assert threads_started == [True]


def test_min_confidence_default_and_config(monkeypatch):
    """Abstention floor (#422): 0.5 unless config sets bird_species.min_confidence."""
    import modules.bird_species as bs
    from modules import config

    monkeypatch.setattr(config, "get_config_value", lambda key, default=None: default)
    assert bs.min_confidence() == 0.5
    monkeypatch.setattr(config, "get_config_value", lambda key, default=None: 0.7)
    assert bs.min_confidence() == 0.7


@pytest.mark.parametrize("passed, expected", [(None, 0.65), (0.2, 0.2)])
def test_start_batch_threshold_falls_back_to_min_confidence(monkeypatch, passed, expected):
    """An explicit job threshold wins; None uses the configured floor (#422)."""
    import modules.bird_species as bs
    import modules.pipeline as pipeline

    runner = BirdSpeciesRunner()
    seen = {}

    class _InlineThread:
        def __init__(self, target, name, daemon):
            self._target = target
        def start(self):
            self._target()

    monkeypatch.setattr(threading, "Thread", _InlineThread)
    monkeypatch.setattr(pipeline, "safe_runner_thread", lambda r, job_id, fn: fn())
    monkeypatch.setattr(bs, "min_confidence", lambda: 0.65)
    monkeypatch.setattr(
        runner, "_run_batch_internal",
        lambda input_path, species, threshold, *a, **kw: seen.setdefault("threshold", threshold),
    )

    runner.start_batch(None, job_id=1, threshold=passed)
    assert seen["threshold"] == expected


# ──────────────────────────────────────────────────────────────────────────────
# _resolve_inference_path — full RAW preview, not the 512px thumbnail
# ──────────────────────────────────────────────────────────────────────────────

def test_resolve_inference_path_raw_prefers_original(tmp_path):
    """RAW must go through open_image_for_ml (full preview), not the 512px thumbnail."""
    import modules.bird_species as bs

    raw = tmp_path / "DSC_0001.NEF"
    raw.write_bytes(b"stub")
    row = {"id": 1, "thumbnail_path": "/thumbs/ab/abc.jpg"}
    assert bs._resolve_inference_path(row, str(raw)) == str(raw)


def test_resolve_inference_path_raw_falls_back_to_thumb_when_missing(tmp_path, monkeypatch):
    import modules.bird_species as bs

    thumb = tmp_path / "abc.jpg"
    thumb.write_bytes(b"stub")
    monkeypatch.setattr("modules.thumbnails.get_thumb_wsl", lambda row: str(thumb))
    missing_raw = str(tmp_path / "gone.NEF")
    assert bs._resolve_inference_path({"id": 1}, missing_raw) == str(thumb)


def test_resolve_inference_path_jpeg_returns_original(tmp_path):
    import modules.bird_species as bs

    jpg = tmp_path / "bird.jpg"
    jpg.write_bytes(b"stub")
    assert bs._resolve_inference_path({"id": 1}, str(jpg)) == str(jpg)


# ──────────────────────────────────────────────────────────────────────────────
# _get_image_ids_with_species_keyword — chunking
# ──────────────────────────────────────────────────────────────────────────────

def test_get_image_ids_with_species_keyword_empty():
    result = _get_image_ids_with_species_keyword([])
    assert result == set()


def test_get_image_ids_with_species_keyword_chunking(monkeypatch):
    """Large ID lists (>900) must be split into multiple DB queries."""
    sql_calls = []

    class _FakeCursor:
        def execute(self, sql, params):
            sql_calls.append(params)
        def fetchall(self):
            return []

    class _FakeConn:
        def cursor(self):
            return _FakeCursor()
        def close(self):
            pass

    import modules.db as _db
    monkeypatch.setattr(_db, "get_db", lambda: _FakeConn())

    large_id_list = list(range(1, 1901))  # 1900 IDs → requires ≥2 chunks
    result = _get_image_ids_with_species_keyword(large_id_list)

    assert isinstance(result, set)
    # Must have issued at least 2 separate SQL calls
    assert len(sql_calls) >= 2, (
        f"Expected ≥2 SQL calls for 1900 IDs, got {len(sql_calls)}"
    )
    # No single call should have more than 900 params
    for params in sql_calls:
        assert len(params) <= 900, f"Chunk size exceeded Firebird limit: {len(params)}"


# ──────────────────────────────────────────────────────────────────────────────
# BioCLIPClassifier — construction (no ML needed)
# ──────────────────────────────────────────────────────────────────────────────

def test_bioclip_classifier_model_none_before_load(monkeypatch):
    """Model should not be loaded on instantiation."""
    pytest.importorskip("torch")  # needs the ML stack; runs in gpu-shell / coverage CI (#381)
    monkeypatch.setattr("builtins.__import__", __import__)  # no-op guard
    import torch as _torch
    monkeypatch.setattr(_torch.cuda, "is_available", lambda: False)
    clf = BioCLIPClassifier()
    assert clf.model is None
    assert clf.device == "cpu"


@pytest.mark.ml
def test_bioclip_text_feature_cache_hit():
    """Calling _get_text_features twice with the same list should reuse cached result."""
    clf = BioCLIPClassifier(device="cpu")
    clf.load_model()

    species = ["American Robin", "Bald Eagle"]
    features_a = clf._get_text_features(species)
    features_b = clf._get_text_features(species)

    assert features_a is features_b, "Expected the same cached tensor object"


@pytest.mark.ml
def test_bioclip_text_feature_cache_invalidated_on_new_list():
    """Changing the species list must invalidate the cache."""
    clf = BioCLIPClassifier(device="cpu")
    clf.load_model()

    features_a = clf._get_text_features(["American Robin"])
    features_b = clf._get_text_features(["Bald Eagle"])  # different list

    assert features_a is not features_b, "Cache should have been invalidated"


# ──────────────────────────────────────────────────────────────────────────────
# JobDispatcher routing
# ──────────────────────────────────────────────────────────────────────────────

class _DummyRunner:
    def __init__(self, is_running=False, result="Started"):
        self.is_running = is_running
        self.result = result
        self.calls = []

    def start_batch(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.result

    def get_status(self):
        return self.is_running, "", "Idle", 0, 0

    def stop(self):
        pass


def _patch_dispatcher_db_no_pg(monkeypatch):
    """Avoid live Postgres in unit tests that call JobDispatcher._tick()."""
    monkeypatch.setattr(
        "modules.job_dispatcher.db.get_running_job_for_phase_continuation",
        lambda: None,
    )
    monkeypatch.setattr(
        "modules.job_dispatcher.db.reconcile_phantom_running_job_phases",
        lambda **kw: [],
    )
    monkeypatch.setattr(
        "modules.job_dispatcher.db.count_running_pipeline_jobs",
        lambda **kw: 0,
    )
    monkeypatch.setattr("modules.job_dispatcher.db.get_queued_jobs_count", lambda: 0)


def test_dispatcher_routes_bird_species(monkeypatch):
    from modules.job_dispatcher import JobDispatcher

    bird_runner = _DummyRunner()
    dispatcher = JobDispatcher(bird_species_runner=bird_runner)

    queued_job = {
        "id": 101,
        "job_type": "bird_species",
        "input_path": "D:/Photos/Birds",
        "queue_payload": json.dumps({
            "input_path": "D:/Photos/Birds",
            "threshold": 0.15,
            "top_k": 2,
            "overwrite": True,
        }),
    }

    monkeypatch.setattr("modules.job_dispatcher.db.dequeue_next_job", lambda: queued_job)
    monkeypatch.setattr("modules.job_dispatcher.db.update_job_status", lambda *a, **kw: None)
    monkeypatch.setattr("modules.job_dispatcher.db.get_job_by_id", lambda job_id: None)
    monkeypatch.setattr(
        JobDispatcher,
        "_jit_replan_phase",
        lambda self, job_id, payload, queue_key, input_path: (payload, [1], False),
    )
    _patch_dispatcher_db_no_pg(monkeypatch)

    dispatcher._tick()

    assert len(bird_runner.calls) == 1
    _args, kwargs = bird_runner.calls[0]
    assert kwargs.get("job_id") == 101
    assert kwargs.get("threshold") == 0.15
    assert kwargs.get("top_k") == 2
    assert kwargs.get("overwrite") is True


def test_runner_missing_file_marks_skipped_not_failed(monkeypatch):
    """File-not-found at classify time must record status='skipped' (terminal at
    current executor version) so the workflow heal stops re-queuing the folder.
    Regression: bird_species heal loop on /mnt/d/Photos/Camera/lens-a/2026/2026-05-09
    where one image with last_error='File not found' kept respawning the same job.
    """
    import modules.bird_species as bs

    class _FakeClassifier:
        last_image_embedding = None
        def load_model(self):
            pass
        def classify(self, *a, **kw):
            raise AssertionError("classify must not be called when file is missing")

    runner = BirdSpeciesRunner()
    runner.classifier = _FakeClassifier()

    calls = []

    def _fake_set_status(image_id, phase_code, status, **kw):
        calls.append({"image_id": image_id, "phase_code": phase_code, "status": status, **kw})

    monkeypatch.setattr(bs, "_load_default_species", lambda: ["American Robin"])
    monkeypatch.setattr(bs, "_resolve_inference_path", lambda row, fp: "/does/not/exist/missing.jpg")
    monkeypatch.setattr(bs.os.path, "exists", lambda p: False)

    import modules.db as _db
    monkeypatch.setattr(_db, "get_images_with_keyword",
                        lambda **kw: [{"id": 162932, "file_path": "/mnt/d/Photos/missing.NEF", "keywords": "birds"}])
    monkeypatch.setattr(_db, "update_job_status", lambda *a, **kw: None)
    monkeypatch.setattr(_db, "job_should_stop_processing", lambda *a, **kw: False)
    monkeypatch.setattr(_db, "set_image_phase_status", _fake_set_status)
    bbox_writes = []
    monkeypatch.setattr(
        bs,
        "write_legacy_bird_bbox",
        lambda image_id, bbox: bbox_writes.append((image_id, bbox)) or True,
    )
    monkeypatch.setattr(bs, "_get_image_ids_with_species_keyword", lambda ids: set())

    from modules.events import event_manager
    monkeypatch.setattr(event_manager, "broadcast_threadsafe", lambda *a, **kw: None)

    runner._run_batch_internal(
        input_path="/mnt/d/Photos",
        candidate_species=None,
        threshold=0.1,
        top_k=3,
        overwrite=True,
        job_id=12345,
    )

    status_calls = [c for c in calls if c["image_id"] == 162932]
    assert len(status_calls) == 1, f"Expected one phase-status write, got {calls}"
    c = status_calls[0]
    assert c["status"] == "skipped", (
        f"Missing file must set status='skipped' (terminal); got {c['status']!r}. "
        "Using 'failed' would cause heal_workflow_bird_species to re-queue indefinitely."
    )
    assert c.get("skip_reason") == "file_missing"
    assert c.get("executor_version") == bs.BIRD_SPECIES_RUNNER_VERSION
    assert bbox_writes == [(162932, {"detected": False, "error": "file_missing"})]


def test_runner_writes_bioclip_species_confidence_maps(monkeypatch):
    import modules.bird_species as bs

    class _FakeClassifier:
        last_image_embedding = None
        last_bbox = None

        def classify(self, *args, **kwargs):
            self.last_bbox = {"x1": 10, "y1": 10, "x2": 60, "y2": 60, "conf": 0.9, "img_w": 100, "img_h": 100}  # a found box (#869: no box means no species)
            return [("American Robin", 0.82), ("Mallard", 0.09)]

    runner = BirdSpeciesRunner()
    runner.classifier = _FakeClassifier()
    helper_calls = []
    status_calls = []
    bbox_writes = []

    import modules.db as _db

    monkeypatch.setattr(bs.os.path, "exists", lambda p: True)
    monkeypatch.setattr(bs, "_resolve_inference_path", lambda row, fp: fp)
    monkeypatch.setattr(_db, "get_images_with_keyword", lambda **kw: [{
        "id": 42,
        "file_path": "/photos/bird.jpg",
        "keywords": "birds,travel,species:Old Match",
    }])
    monkeypatch.setattr(_db, "update_image_keywords_for_image", lambda *args, **kw: helper_calls.append((args, kw)))
    monkeypatch.setattr(_db, "set_image_phase_status", lambda *args, **kw: status_calls.append((args, kw)))
    monkeypatch.setattr(
        bs,
        "write_legacy_bird_bbox",
        lambda image_id, bbox: bbox_writes.append((image_id, bbox)) or True,
    )

    runner._run_batch_internal(
        input_path="/photos",
        candidate_species=["American Robin", "Mallard"],
        threshold=0.1,
        top_k=3,
        overwrite=True,
        job_id=None,
    )

    assert len(helper_calls) == 1
    args, kwargs = helper_calls[0]
    assert args[0] == 42
    merged_keywords = args[1]
    assert "birds" in merged_keywords
    assert "travel" in merged_keywords
    assert "species:Old Match" not in merged_keywords
    assert "species:American Robin" in merged_keywords
    assert "species:Mallard" in merged_keywords
    assert kwargs["source"] == "auto"
    assert kwargs["confidence_map"] == {
        "species:american robin": 0.82,
        "species:mallard": 0.09,
    }
    assert kwargs["source_map"] == {
        "species:american robin": "bioclip",
        "species:mallard": "bioclip",
    }
    assert any(args[2] == "done" for args, _ in status_calls)
    assert bbox_writes == [(42, {"x1": 10, "y1": 10, "x2": 60, "y2": 60, "conf": 0.9, "img_w": 100, "img_h": 100})]


def test_runner_preserves_birds_when_legacy_keywords_empty(monkeypatch):
    """Normalized birds tag must survive when images.keywords CSV is stale/empty."""
    import modules.bird_species as bs

    class _FakeClassifier:
        last_image_embedding = None
        last_bbox = None

        def classify(self, *args, **kwargs):
            self.last_bbox = {"x1": 10, "y1": 10, "x2": 60, "y2": 60, "conf": 0.9, "img_w": 100, "img_h": 100}  # a found box (#869: no box means no species)
            return [("American Robin", 0.82)]

    runner = BirdSpeciesRunner()
    runner.classifier = _FakeClassifier()
    helper_calls = []

    import modules.db as _db

    monkeypatch.setattr(bs.os.path, "exists", lambda p: True)
    monkeypatch.setattr(bs, "_resolve_inference_path", lambda row, fp: fp)
    monkeypatch.setattr(_db, "get_images_with_keyword", lambda **kw: [{
        "id": 42,
        "file_path": "/photos/bird.jpg",
        "keywords": "",
    }])
    monkeypatch.setattr(
        _db,
        "get_resolved_image_keywords",
        lambda image_id, legacy_fallback=None, hide_internal=True: "birds,travel",
    )
    monkeypatch.setattr(_db, "update_image_keywords_for_image", lambda *args, **kw: helper_calls.append((args, kw)))
    monkeypatch.setattr(_db, "set_image_phase_status", lambda *args, **kw: None)
    monkeypatch.setattr(bs, "write_legacy_bird_bbox", lambda *a, **k: True)

    runner._run_batch_internal(
        input_path="/photos",
        candidate_species=["American Robin"],
        threshold=0.1,
        top_k=1,
        overwrite=True,
        job_id=None,
    )

    assert len(helper_calls) == 1
    merged_keywords = helper_calls[0][0][1]
    assert "birds" in merged_keywords
    assert "travel" in merged_keywords
    assert "species:American Robin" in merged_keywords


def test_runner_no_match_writes_ips_only(monkeypatch):
    import modules.bird_species as bs

    class _FakeClassifier:
        last_image_embedding = None
        last_bbox = None

        def classify(self, *args, **kwargs):
            self.last_bbox = {"detected": False}
            return []

    runner = BirdSpeciesRunner()
    runner.classifier = _FakeClassifier()
    kw_calls = []
    status_calls = []

    import modules.db as _db

    monkeypatch.setattr(bs.os.path, "exists", lambda p: True)
    monkeypatch.setattr(bs, "_resolve_inference_path", lambda row, fp: fp)
    monkeypatch.setattr(_db, "get_images_with_keyword", lambda **kw: [{
        "id": 7,
        "file_path": "/photos/bird.jpg",
        "keywords": "birds",
    }])
    monkeypatch.setattr(_db, "update_image_keywords_for_image", lambda *a, **k: kw_calls.append((a, k)))
    monkeypatch.setattr(_db, "set_image_phase_status", lambda *a, **k: status_calls.append((a, k)))
    monkeypatch.setattr(bs, "write_legacy_bird_bbox", lambda *a, **k: True)

    runner._run_batch_internal(
        input_path="/photos",
        candidate_species=["American Robin"],
        threshold=0.1,
        top_k=1,
        overwrite=True,
        job_id=None,
    )

    assert kw_calls == []
    assert len(status_calls) == 1
    assert status_calls[0][0][2] == "skipped"


def test_runner_persists_detector_unavailable_sentinel_and_retries(monkeypatch):
    """When YOLO is unavailable, bird_bbox is not left NULL, no whole-frame species is written and
    the image is left retryable (#869)."""
    import modules.bird_species as bs

    class _FakeClassifier:
        last_image_embedding = None
        last_bbox = None

        def classify(self, *args, **kwargs):
            self.last_bbox = {"detected": False, "error": "detector_unavailable"}
            return [("Mourning Dove", 0.9847)]

    runner = BirdSpeciesRunner()
    runner.classifier = _FakeClassifier()
    bbox_writes = []
    helper_calls = []

    import modules.db as _db

    monkeypatch.setattr(bs.os.path, "exists", lambda p: True)
    monkeypatch.setattr(bs, "_resolve_inference_path", lambda row, fp: fp)
    monkeypatch.setattr(
        _db,
        "get_images_with_keyword",
        lambda **kw: [{"id": 206163, "file_path": "/photos/dove.NEF", "keywords": "birds"}],
    )
    monkeypatch.setattr(
        _db,
        "update_image_keywords_for_image",
        lambda *args, **kw: helper_calls.append((args, kw)),
    )
    status_calls = []
    monkeypatch.setattr(_db, "set_image_phase_status", lambda *a, **kw: status_calls.append((a, kw)))
    monkeypatch.setattr(
        bs,
        "write_legacy_bird_bbox",
        lambda image_id, bbox: bbox_writes.append((image_id, bbox)) or True,
    )

    runner._run_batch_internal(
        input_path="/photos",
        candidate_species=["Mourning Dove"],
        threshold=0.1,
        top_k=1,
        overwrite=True,
        job_id=None,
    )

    assert bbox_writes == [(206163, {"detected": False, "error": "detector_unavailable"})]
    assert helper_calls == []
    assert [c[0][2] for c in status_calls if c[0][0] == 206163] == ["failed"]


def test_classify_sets_detector_unavailable_when_ensure_returns_none(monkeypatch):
    """classify() must set last_bbox even when the detector never loads."""
    pytest.importorskip("torch")  # needs the ML stack; runs in gpu-shell / coverage CI (#381)
    from PIL import Image

    import modules.bird_species as bs
    from modules.bird_detection import bbox_scan_failed
    from modules.rendition import DecodeRoute

    clf = bs.BioCLIPClassifier(device="cpu")
    monkeypatch.setattr(clf, "_ensure_detector", lambda: None)
    monkeypatch.setattr(clf, "load_model", lambda: None)
    monkeypatch.setattr(
        "modules.thumbnails.open_oriented_rendition_for_ml",
        lambda path: (Image.new("RGB", (64, 64)), DecodeRoute.DIRECT),
    )

    class _Feat:
        def norm(self, dim=-1, keepdim=True):
            return self

        def __truediv__(self, other):
            return self

        def __matmul__(self, other):
            return self

        def __mul__(self, other):
            return self

        def softmax(self, dim=-1):
            return self

        def __getitem__(self, idx):
            return self

        def tolist(self):
            return [0.99]

        @property
        def T(self):
            return self

    class _ModelOk:
        def encode_image(self, t):
            return _Feat()

    class _Tensor:
        def unsqueeze(self, n):
            return self

        def to(self, device):
            return self

    clf.model = _ModelOk()
    monkeypatch.setattr(clf, "preprocess", lambda img: _Tensor())
    monkeypatch.setattr(clf, "_get_text_features", lambda names: _Feat())
    monkeypatch.setattr(
        "modules.embeddings_extract.extract_bioclip_image_features",
        lambda *a, **k: None,
    )

    import sys
    import types

    fake_torch = types.ModuleType("torch")

    class _NoGrad:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    fake_torch.no_grad = lambda: _NoGrad()
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    out = clf.classify("/tmp/x.jpg", ["Mourning Dove"], threshold=0.1, top_k=1)
    assert out == [("Mourning Dove", 0.99)]
    assert clf.last_bbox == bbox_scan_failed("detector_unavailable")


# ──────────────────────────────────────────────────────────────────────────────
# top_k default — single highest-scoring species (BioCLIP argmax)
# ──────────────────────────────────────────────────────────────────────────────

def test_classify_default_top_k_is_one():
    import inspect
    sig = inspect.signature(BioCLIPClassifier.classify)
    assert sig.parameters["top_k"].default == 1


def test_start_batch_default_top_k_is_one():
    import inspect
    sig = inspect.signature(BirdSpeciesRunner.start_batch)
    assert sig.parameters["top_k"].default == 1


def test_bird_species_request_default_top_k_is_one():
    from modules.api import BirdSpeciesStartRequest
    assert BirdSpeciesStartRequest.model_fields["top_k"].default == 1


def test_dispatcher_bird_species_default_top_k_is_one(monkeypatch):
    """When the queue payload omits top_k, the dispatcher must pass top_k=1."""
    from modules.job_dispatcher import JobDispatcher

    bird_runner = _DummyRunner()
    dispatcher = JobDispatcher(bird_species_runner=bird_runner)

    queued_job = {
        "id": 202,
        "job_type": "bird_species",
        "input_path": "D:/Photos/Birds",
        "queue_payload": json.dumps({"input_path": "D:/Photos/Birds"}),  # no top_k
    }

    monkeypatch.setattr("modules.job_dispatcher.db.dequeue_next_job", lambda: queued_job)
    monkeypatch.setattr("modules.job_dispatcher.db.update_job_status", lambda *a, **kw: None)
    monkeypatch.setattr("modules.job_dispatcher.db.get_job_by_id", lambda job_id: None)
    monkeypatch.setattr(
        JobDispatcher,
        "_jit_replan_phase",
        lambda self, job_id, payload, queue_key, input_path: (payload, [1], False),
    )
    _patch_dispatcher_db_no_pg(monkeypatch)

    dispatcher._tick()

    assert len(bird_runner.calls) == 1
    _args, kwargs = bird_runner.calls[0]
    assert kwargs.get("top_k") == 1


def test_dispatcher_bird_species_runner_busy_blocks_dequeue(monkeypatch):
    from modules.job_dispatcher import JobDispatcher

    bird_runner = _DummyRunner(is_running=True)
    dispatcher = JobDispatcher(bird_species_runner=bird_runner)

    def _should_not_dequeue():
        raise AssertionError("dequeue_next_job must not be called while bird_species runner is busy")

    monkeypatch.setattr("modules.job_dispatcher.db.dequeue_next_job", _should_not_dequeue)

    assert dispatcher._any_runner_busy() is True
    assert dispatcher._get_active_runner() == "bird_species"
    dispatcher._tick()  # must not raise


# ──────────────────────────────────────────────────────────────────────────────
# bird-box-only repair pass — bbox is a product of the bird_species phase, so a
# birds-tagged image that never got a box still owes work even when its species
# are already assigned. That repair must not re-run BioCLIP or touch keywords.
# ──────────────────────────────────────────────────────────────────────────────

class _FakeDetector:
    """Stand-in for BirdDetector: records the images it was handed."""

    def __init__(self, box=None):
        self.box = box
        self.calls = 0

    def detect_best_box(self, img):
        self.calls += 1
        return self.box


class _NoClassifyClassifier:
    last_image_embedding = None

    def __init__(self, detector):
        self._detector = detector

    def _ensure_detector(self):
        return self._detector

    def load_model(self):
        raise AssertionError("BioCLIP must not be loaded for a box-only rescan")

    def classify(self, *a, **kw):
        raise AssertionError("classify must not be called for a box-only rescan")


def _patch_bbox_only_batch(monkeypatch, rows, *, species_complete=True):
    """Wire up the minimum db/runtime surface for a box-only ``_run_batch_internal``."""
    from PIL import Image

    import modules.bird_species as bs
    import modules.db as _db
    from modules.events import event_manager

    writes = {"bbox": [], "status": [], "keywords": []}

    monkeypatch.setattr(bs, "_load_default_species", lambda: ["American Robin"])
    monkeypatch.setattr(bs, "_resolve_inference_path", lambda row, fp: fp)
    monkeypatch.setattr(bs.os.path, "exists", lambda p: True)
    monkeypatch.setattr("modules.thumbnails.open_oriented_for_ml", lambda p: Image.new("RGB", (40, 30)))

    monkeypatch.setattr(_db, "get_images_with_keyword", lambda **kw: rows)
    monkeypatch.setattr(_db, "update_job_status", lambda *a, **kw: None)
    monkeypatch.setattr(_db, "job_should_stop_processing", lambda *a, **kw: False)
    monkeypatch.setattr(
        _db, "is_image_bird_species_complete", lambda image_id, **kw: species_complete
    )
    monkeypatch.setattr(
        bs,
        "write_legacy_bird_bbox",
        lambda image_id, bbox: writes["bbox"].append((image_id, bbox)) or True,
    )
    monkeypatch.setattr(
        _db,
        "set_image_phase_status",
        lambda *a, **kw: writes["status"].append((a, kw)),
    )
    monkeypatch.setattr(
        _db,
        "update_image_keywords_for_image",
        lambda *a, **kw: writes["keywords"].append((a, kw)),
    )
    monkeypatch.setattr(event_manager, "broadcast_threadsafe", lambda *a, **kw: None)
    return writes


def test_bbox_gap_on_species_complete_image_takes_detector_only_path(monkeypatch):
    """A classified image with no box is rescanned, not re-classified."""
    box = {"x1": 1, "y1": 2, "x2": 9, "y2": 8, "conf": 0.8,
           "img_w": 40, "img_h": 30, "area_frac": 0.04}
    detector = _FakeDetector(box=box)
    runner = BirdSpeciesRunner()
    runner.classifier = _NoClassifyClassifier(detector)

    rows = [{"id": 7, "file_path": "/mnt/d/Photos/a.jpg", "bird_bbox": None}]
    writes = _patch_bbox_only_batch(monkeypatch, rows)

    runner._run_batch_internal(
        input_path="/mnt/d/Photos",
        candidate_species=None,
        threshold=0.1,
        top_k=1,
        overwrite=False,
        job_id=None,
    )

    assert detector.calls == 1
    assert writes["bbox"] == [(7, box)]
    assert writes["keywords"] == [], "box-only rescan must not write keywords"
    assert writes["status"] == [], "box-only rescan must not change phase status"


def test_bbox_only_pass_skips_terminal_failures_and_retries_transient(monkeypatch):
    """``detector_unavailable`` is retried; ``decode_error`` is left alone."""
    detector = _FakeDetector(box=None)
    runner = BirdSpeciesRunner()
    runner.classifier = _NoClassifyClassifier(detector)

    rows = [
        {"id": 1, "file_path": "/a.jpg",
         "bird_bbox": {"detected": False, "error": "detector_unavailable"}},
        {"id": 2, "file_path": "/b.jpg",
         "bird_bbox": {"detected": False, "error": "decode_error: boom"}},
        {"id": 3, "file_path": "/c.jpg", "bird_bbox": {"detected": False}},
    ]
    writes = _patch_bbox_only_batch(monkeypatch, rows)
    monkeypatch.setattr(
        "modules.phases_policy.explain_phase_run_decision",
        lambda *a, **kw: {"should_run": False, "reason": "already_done_current_executor"},
    )

    runner._run_batch_internal(
        input_path="/mnt/d/Photos",
        candidate_species=None,
        threshold=0.1,
        top_k=1,
        overwrite=False,
        job_id=None,
    )

    # Only the retryable row is rescanned, and it now holds a final answer so the
    # auto-drive queue converges instead of re-offering it every tick.
    assert detector.calls == 1
    assert writes["bbox"] == [(1, {"detected": False})]


def test_bbox_gap_on_unclassified_image_still_goes_to_classification(monkeypatch):
    """A birds-tagged image that never got species must not be diverted to box-only."""
    detector = _FakeDetector(box=None)
    runner = BirdSpeciesRunner()
    runner.classifier = _NoClassifyClassifier(detector)

    rows = [{"id": 5, "file_path": "/a.jpg", "bird_bbox": None}]
    _patch_bbox_only_batch(monkeypatch, rows, species_complete=False)
    monkeypatch.setattr(
        "modules.phases_policy.explain_phase_run_decision",
        lambda *a, **kw: {"should_run": True, "reason": "missing_bird_species_data"},
    )

    processed = []
    monkeypatch.setattr(
        runner,
        "_process_bird_species_image_row",
        lambda row, **kw: (processed.append(row["id"]) or (1, 0)),
    )

    runner._run_batch_internal(
        input_path="/mnt/d/Photos",
        candidate_species=None,
        threshold=0.1,
        top_k=1,
        overwrite=False,
        job_id=None,
    )

    assert processed == [5]
    assert detector.calls == 0


def test_bbox_only_pass_without_detector_writes_nothing(monkeypatch):
    """Fail-open must not stamp sentinels that would drop the row out of the queue."""
    class _NoDetector(_NoClassifyClassifier):
        def _ensure_detector(self):
            return None

    runner = BirdSpeciesRunner()
    runner.classifier = _NoDetector(None)

    rows = [{"id": 9, "file_path": "/a.jpg", "bird_bbox": None}]
    writes = _patch_bbox_only_batch(monkeypatch, rows)

    runner._run_batch_internal(
        input_path="/mnt/d/Photos",
        candidate_species=None,
        threshold=0.1,
        top_k=1,
        overwrite=False,
        job_id=None,
    )

    assert writes["bbox"] == [], "an unavailable detector must leave the row queued"


def test_decode_for_species_records_and_logs_a_fallback_route(monkeypatch, caplog):
    """#870: classify records which rendition it decoded, and logs a fallback."""
    import logging

    from PIL import Image

    import modules.bird_species as bs
    from modules.rendition import DecodeRoute

    routes = iter([DecodeRoute.RAW_JPG_FROM_RAW, DecodeRoute.RAW_EMBEDDED_PREVIEW])
    monkeypatch.setattr(
        "modules.thumbnails.open_oriented_rendition_for_ml",
        lambda path: (Image.new("RGB", (4, 4)), next(routes)),
    )
    with caplog.at_level(logging.INFO, logger="modules.bird_species"):
        assert bs._decode_for_species("a.nef")[1] == "raw_jpgfromraw"
        assert not [r for r in caplog.records if "fallback" in r.getMessage()]
        assert bs._decode_for_species("a.nef")[1] == "raw_preview"
    assert [r for r in caplog.records if "fallback route raw_preview" in r.getMessage()]
