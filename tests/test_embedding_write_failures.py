"""Embedding writers must not report rows as saved when the database write failed.

A fake connection pool stands in for PostgreSQL, and small stubs replace the model code, so neither
a database nor the ML packages are needed.
"""

from __future__ import annotations

import contextlib
import sys
import types

import numpy as np
import pytest

pytest.importorskip("psycopg2")

from psycopg2 import OperationalError

from modules import db_legacy, db_postgres, embedding_spaces, maintenance_runner

IDS = [11, 12]


class _Connection:
    """Cursor and connection in one. ``fail`` names the step that raises: "execute", "commit" or None."""

    fail = None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def cursor(self, **_kwargs):
        return self

    def execute(self, sql, params=None):
        if self.fail == "execute":
            raise OperationalError("statement failed")

    def commit(self):
        if self.fail == "commit":
            raise OperationalError("server closed the connection unexpectedly")

    def rollback(self):
        pass


@pytest.fixture
def conn(monkeypatch):
    fake = _Connection()
    pool = types.SimpleNamespace(getconn=lambda: fake, putconn=lambda _conn: None)
    monkeypatch.setattr(db_postgres, "_pool", pool)
    monkeypatch.setattr(db_postgres, "register_vector", lambda _conn: None)
    monkeypatch.setattr(db_legacy, "get_connector", lambda: types.SimpleNamespace(type="postgres"))
    monkeypatch.setattr(db_legacy, "_get_db_engine", lambda: "postgres")
    monkeypatch.setattr(db_legacy, "_write_legacy_image_embedding_column", lambda: False)
    monkeypatch.setattr(embedding_spaces, "get_default_embedding_space_id", lambda: 1)
    monkeypatch.setattr(embedding_spaces, "get_embedding_space_id", lambda _code: 1)
    return fake


@pytest.fixture
def photos(tmp_path):
    rows = []
    for image_id in IDS:
        path = tmp_path / f"{image_id}.jpg"
        path.write_bytes(b"x")
        rows.append({"id": image_id, "file_path": str(path)})
    return rows


def _stub_module(monkeypatch, name, **attributes):
    module = types.ModuleType(name)
    vars(module).update(attributes)
    monkeypatch.setitem(sys.modules, name, module)


class _Engine:
    def extract_features(self, paths):
        return np.zeros((len(paths), 4), dtype=np.float32), list(range(len(paths)))


FAILURES = pytest.mark.parametrize("fail", ["execute", "commit"])
PAIRS = [(image_id, np.zeros(4, dtype=np.float32).tobytes()) for image_id in IDS]


# --- db.update_image_embeddings_batch ---


def test_batch_returns_the_number_of_stored_rows(conn):
    assert db_legacy.update_image_embeddings_batch(PAIRS) == 2
    assert db_legacy.update_image_embeddings_batch([]) == 0


@FAILURES
def test_batch_returns_zero_after_a_failed_write(conn, fail):
    conn.fail = fail
    assert db_legacy.update_image_embeddings_batch(PAIRS) == 0


def test_batch_returns_zero_when_there_is_nowhere_to_write(conn, monkeypatch):
    monkeypatch.setattr(embedding_spaces, "get_default_embedding_space_id", lambda: None)
    assert db_legacy.update_image_embeddings_batch(PAIRS) == 0


# --- Maintenance backfills ---


@pytest.fixture
def run_backfill(monkeypatch, photos):
    """Run one backfill action. Returns its last stats and the image ids whose folders were touched."""
    db = maintenance_runner.db
    monkeypatch.setattr(db, "update_job_progress", lambda *a, **k: None)
    monkeypatch.setattr(db, "update_job_log", lambda *a, **k: None)
    monkeypatch.setattr(db, "get_images_missing_embeddings", lambda **k: photos)
    monkeypatch.setattr(db, "get_images_missing_embedding_for_space", lambda *a, **k: photos)
    monkeypatch.setattr(maintenance_runner, "runner_emit", lambda *a, **k: None)
    monkeypatch.setattr("modules.utils.resolve_file_path", lambda path, _image_id: path)
    touched = []
    monkeypatch.setattr(
        "modules.pipeline_tool_folder_touch.touch_folders_for_image_ids",
        lambda _tool, image_ids: touched.extend(image_ids),
    )

    def run(action):
        runner = maintenance_runner.MaintenanceRunner()
        stats = []
        monkeypatch.setattr(runner, "_emit_backfill_stats", lambda _job, _label, values: stats.append(values))
        getattr(runner, action)(1, {})
        return stats[-1], touched

    return run


@pytest.fixture
def mobilenet(monkeypatch):
    _stub_module(monkeypatch, "modules.clustering", ClusteringEngine=_Engine, CLUSTER_VERSION="test")


@pytest.fixture
def clip(monkeypatch):
    class _Scorer:
        device = "cpu"
        model_name = "test"

        def load_model(self):
            pass

        def processor(self, **_kwargs):
            return {}

        def model(self, **_kwargs):
            return None

    vector = np.zeros(embedding_spaces.CLIP_IMAGE_DIM, dtype=np.float32)
    _stub_module(monkeypatch, "torch", no_grad=contextlib.nullcontext)
    _stub_module(monkeypatch, "modules.tagging", KeywordScorer=_Scorer)
    _stub_module(
        monkeypatch, "modules.embeddings_extract", extract_clip_image_features_from_outputs=lambda _outputs: vector
    )
    monkeypatch.setattr("modules.thumbnails.open_image_for_ml", lambda _path: None)


def test_mobilenet_backfill_counts_stored_rows(conn, mobilenet, run_backfill):
    stats, touched = run_backfill("_action_backfill_embeddings")
    assert (stats["embeddings_written"], stats["batch_errors_approx"], touched) == (2, 0, IDS)


@FAILURES
def test_mobilenet_backfill_does_not_count_a_failed_write(conn, mobilenet, run_backfill, fail):
    conn.fail = fail
    stats, touched = run_backfill("_action_backfill_embeddings")
    assert (stats["embeddings_written"], stats["batch_errors_approx"], touched) == (0, 2, [])


def test_clip_backfill_counts_stored_rows(conn, clip, run_backfill):
    stats, touched = run_backfill("_action_backfill_clip_vectors")
    assert (stats["embeddings_written"], stats["per_image_errors"], touched) == (2, 0, IDS)


@FAILURES
def test_clip_backfill_does_not_count_a_failed_write(conn, clip, run_backfill, fail):
    conn.fail = fail
    stats, touched = run_backfill("_action_backfill_clip_vectors")
    assert (stats["embeddings_written"], stats["per_image_errors"], touched) == (0, 2, [])


# --- scripts/maintenance/populate_missing_embeddings.py ---


@pytest.fixture
def populate(monkeypatch, mobilenet, photos):
    _stub_module(monkeypatch, "modules.similar_search", EMBEDDING_DIM=4)
    from scripts.maintenance import populate_missing_embeddings as script

    monkeypatch.setattr(script.db, "init_db", lambda: None)
    monkeypatch.setattr(script.db, "get_images_missing_embeddings", lambda **k: photos)
    monkeypatch.setattr(script, "_resolve_image_path", lambda row: row["file_path"])
    monkeypatch.setattr(sys, "argv", ["populate_missing_embeddings.py", "--batch-size", "2"])
    return script


def test_populate_script_reports_success(conn, populate, caplog):
    with caplog.at_level("INFO", logger=populate.logger.name):
        assert populate.main() == 0
    assert "Updated=2, Skipped=0, Errors=0" in caplog.text


@FAILURES
def test_populate_script_fails_when_a_batch_was_not_stored(conn, populate, caplog, fail):
    conn.fail = fail
    with caplog.at_level("INFO", logger=populate.logger.name):
        assert populate.main() == 1
    assert "Updated=0, Skipped=0, Errors=2" in caplog.text


# --- POST /api/db/images/batch-embeddings ---


@pytest.fixture
def client():
    pytest.importorskip("httpx")
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from modules import api_db

    app = fastapi.FastAPI()
    app.include_router(api_db.router)
    return TestClient(app)


BODY = [{"image_id": image_id, "embedding": [0.0, 0.0]} for image_id in IDS]


@pytest.mark.parametrize("body", [BODY, []])
def test_endpoint_reports_success(conn, client, body):
    response = client.post("/api/db/images/batch-embeddings", json=body)
    assert (response.status_code, response.json()) == (200, {"success": True})


@FAILURES
def test_endpoint_reports_a_failed_write(conn, client, fail):
    conn.fail = fail
    response = client.post("/api/db/images/batch-embeddings", json=BODY)
    assert response.status_code == 500
    assert response.json() == {"detail": "Stored 0 of 2 embeddings"}
