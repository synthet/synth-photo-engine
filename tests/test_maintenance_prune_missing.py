"""The Prune Missing Files job must not delete rows of files it only can't reach."""

import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from modules import maintenance_runner, utils
from modules.maintenance_runner import MaintenanceRunner


@pytest.fixture
def prune(monkeypatch):
    """Run the job over some paths; return the deleted paths and the last log line."""

    def run(paths, delete_ok=True, **payload):
        deleted = []
        rows = [{"id": i, "file_path": path} for i, path in enumerate(paths, 1)]
        cursor = SimpleNamespace(execute=lambda *a: None, fetchall=lambda: rows)
        db = maintenance_runner.db
        monkeypatch.setattr(db, "connection", lambda: nullcontext(SimpleNamespace(cursor=lambda: cursor)))
        monkeypatch.setattr(db, "update_job_progress", lambda *a, **k: None)
        monkeypatch.setattr(db, "delete_image", lambda path: deleted.append(path) or (delete_ok, ""))
        monkeypatch.setattr(utils, "resolve_file_path", lambda *a, **k: None)
        lines = []
        monkeypatch.setattr(maintenance_runner, "runner_emit", lambda _log, _job, text, *a, **k: lines.append(text))
        MaintenanceRunner()._action_prune_missing(1, payload)
        return deleted, lines[-1]

    return run


@pytest.fixture
def gone(tmp_path):
    (tmp_path / "other.jpg").touch()
    return str(tmp_path / "gone.jpg")


def test_only_confirmed_missing_files_are_deleted(prune, gone, tmp_path):
    (tmp_path / "mount").mkdir()  # empty, so it may be an unmounted mount point
    unreachable = str(tmp_path / "mount" / "2024" / "a.jpg")
    deleted, summary = prune([gone, unreachable, None], dry_run=False)
    assert deleted == [gone]
    assert "pruned 1 record(s), 3 scanned" in summary
    assert "Skipped 2 not confirmed missing" in summary


def test_unavailable_drive_is_skipped(prune, monkeypatch):
    from modules.mcp.tools import maintenance

    def unavailable(folder):
        raise FileNotFoundError(folder)

    monkeypatch.setattr(maintenance, "os", SimpleNamespace(path=maintenance.os.path, scandir=unavailable))
    monkeypatch.setattr(utils, "convert_path_to_local", lambda path: path)
    deleted, summary = prune(["/mnt/q/Photos/a.jpg"], dry_run=False)
    assert deleted == []
    assert "Skipped 1 not confirmed missing" in summary


@pytest.mark.parametrize("payload", [{}, {"dry_run": None}, {"dry_run": "false"}, {"dry_run": True}])
def test_nothing_is_deleted_unless_asked(prune, gone, payload):
    deleted, summary = prune([gone], **payload)
    assert deleted == []
    assert "would prune 1 record(s)" in summary


def test_failed_deletes_are_not_counted_as_pruned(prune, gone):
    _, summary = prune([gone], delete_ok=False, dry_run=False)
    assert "pruned 0 record(s)" in summary
    assert "1 could not be deleted" in summary


@pytest.mark.parametrize("body, expected", [
    ({"action": "prune_missing"}, True),
    ({"action": "prune_missing", "dry_run": False}, False),
    ({"action": "reconcile"}, False),
])
def test_start_endpoint_defaults_prune_to_a_dry_run(monkeypatch, body, expected):
    from modules import db
    from modules.api import create_api_router
    from modules.ui import security

    queued = []
    monkeypatch.setattr(security, "_check_rate_limit", lambda key: None)
    monkeypatch.setattr(db, "enqueue_job", lambda *a, **k: queued.append(k["queue_payload"]) or (7, 1))
    app = FastAPI()
    app.include_router(create_api_router())
    response = TestClient(app).post("/api/maintenance/start", json=body)
    assert response.status_code == 200, response.text
    payload = queued[0] if isinstance(queued[0], dict) else json.loads(queued[0])
    assert payload["dry_run"] is expected
