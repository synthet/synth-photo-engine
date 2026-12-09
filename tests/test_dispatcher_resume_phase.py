"""Resume of a multi-phase run dispatches the first unfinished phase (af-3fi7g).

Runs submitted from the gallery store the first phase as ``job_type`` (e.g.
``indexing``). After an interruption in scoring, ``resume_job_phases`` leaves
indexing completed and scoring queued, but the dispatcher routed on
``job_type`` and re-ran indexing. No database: phases and the runner call are faked.
"""
from __future__ import annotations

import pytest

from modules import job_dispatcher as jd
from modules.job_dispatcher import JobDispatcher


class _Runner:
    def __init__(self, name):
        self.name = name


@pytest.fixture
def dispatched(monkeypatch):
    calls = []

    def fake_dispatch(self, phase, runner, job_id, input_path, payload):
        calls.append((phase, runner.name))
        return "Started"

    monkeypatch.setattr(JobDispatcher, "_dispatch_to_runner", fake_dispatch)
    return calls


def _dispatcher():
    return JobDispatcher(
        indexing_runner=_Runner("indexing"),
        scoring_runner=_Runner("scoring"),
        selection_runner=_Runner("selection"),
        tagging_runner=_Runner("tagging"),
        poll_interval=5.0,
    )


def _phases(monkeypatch, rows):
    monkeypatch.setattr(jd.db, "get_job_phases", lambda job_id: rows)


def test_resumed_run_dispatches_first_unfinished_phase(monkeypatch, dispatched):
    _phases(monkeypatch, [
        {"phase_code": "indexing", "state": "completed"},
        {"phase_code": "scoring", "state": "queued"},
        {"phase_code": "culling", "state": "pending"},
    ])
    started, err = _dispatcher()._start_job({"id": 7076, "job_type": "indexing", "input_path": "/x"}, {})
    assert (started, err) == (True, None)
    assert dispatched == [("scoring", "scoring")]


def test_fresh_run_still_dispatches_its_job_type(monkeypatch, dispatched):
    _phases(monkeypatch, [
        {"phase_code": "indexing", "state": "queued"},
        {"phase_code": "scoring", "state": "pending"},
    ])
    _dispatcher()._start_job({"id": 1, "job_type": "indexing", "input_path": "/x"}, {})
    assert dispatched == [("indexing", "indexing")]


def test_alias_on_the_same_runner_keeps_job_type(monkeypatch, dispatched):
    _phases(monkeypatch, [{"phase_code": "keywords", "state": "queued"}])
    _dispatcher()._start_job({"id": 2, "job_type": "tagging", "input_path": "/x"}, {})
    assert dispatched == [("tagging", "tagging")]


def test_job_without_phase_rows_uses_job_type(monkeypatch, dispatched):
    _phases(monkeypatch, [])
    _dispatcher()._start_job({"id": 3, "job_type": "scoring", "input_path": "/x"}, {})
    assert dispatched == [("scoring", "scoring")]


def test_fresh_clustering_job_with_culling_row_keeps_clustering_runner(monkeypatch, dispatched):
    _phases(monkeypatch, [{"phase_code": "culling", "state": "queued"}])
    d = _dispatcher()
    d.clustering_runner = _Runner("clustering")
    d._start_job({"id": 4, "job_type": "clustering", "input_path": "/x"}, {})
    assert dispatched == [("clustering", "clustering")]
