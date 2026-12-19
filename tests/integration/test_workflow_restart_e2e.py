"""POST /api/workflow-runs/{id}/restart resumes the stage that stopped (af-2i0od)."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from modules import api, db
from modules.job_dispatcher import JobDispatcher

pytestmark = pytest.mark.postgres

STAGES = ["indexing", "scoring", "culling"]


class _Runner:
    def __init__(self, name):
        self.name = name


@pytest.fixture(autouse=True)
def _clean(postgres_test_session, clean_postgres):
    yield


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(api.create_api_router())
    with TestClient(app) as client:
        yield client


def stopped_run(status):
    job = db.create_job("/restart/test", phase_code="indexing", job_type="indexing", status="running")
    db.create_job_phases(job, STAGES)
    conn = db.get_connector()
    for code, state in zip(STAGES, ("completed", status, "pending")):
        conn.execute("UPDATE job_phases SET state = ? WHERE job_id = ? AND phase_code = ?", (state, job, code))
    conn.execute("UPDATE jobs SET status = ? WHERE id = ?", (status, job))
    return job


def started_stage(monkeypatch):
    started = []
    monkeypatch.setattr(
        JobDispatcher, "_dispatch_to_runner",
        lambda self, phase, runner, job_id, input_path, payload: started.append((job_id, phase)) or "Started",
    )
    job = db.dequeue_next_job()
    assert job is not None, "nothing was queued"
    dispatcher = JobDispatcher(indexing_runner=_Runner("i"), scoring_runner=_Runner("s"), selection_runner=_Runner("c"))
    assert dispatcher._start_job(job, {}) == (True, None)
    return started[0]


@pytest.mark.parametrize("status", ["interrupted", "paused"])
def test_restart_resumes_the_stage_that_stopped(client, monkeypatch, status):
    job = stopped_run(status)
    response = client.post(f"/api/workflow-runs/{job}/restart", json={"reason": "test"})
    assert response.status_code == 200
    assert response.json()["data"]["job"]["status"] == "queued"
    assert [p["state"] for p in db.get_job_phases(job)] == ["completed", "queued", "pending"]
    assert started_stage(monkeypatch) == (job, "scoring")


def test_restart_of_a_completed_run_is_refused(client):
    job = stopped_run("interrupted")
    db.get_connector().execute("UPDATE jobs SET status = 'completed' WHERE id = ?", (job,))
    assert client.post(f"/api/workflow-runs/{job}/restart", json={}).status_code == 409
    assert db.get_job(job)["status"] == "completed"
