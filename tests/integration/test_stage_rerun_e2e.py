"""Re-running one stage of an ended run requeues the run (af-a60gw)."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from modules import db
from modules.api.routers import electron_runs_lifecycle as lifecycle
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
    app.include_router(lifecycle.create_electron_runs_lifecycle_router())
    with TestClient(app) as client:
        yield client


def ended_run(status, *stage_states, stage_images=(1,)):
    """A run that ended; each stage keeps the image list it processed, as the dispatcher saves it."""
    payload = {"input_path": "/rerun/test", "resolved_image_ids_by_stage": {s: list(stage_images) for s in STAGES}}
    job = db.create_job(
        "/rerun/test", phase_code="indexing", job_type="indexing", status="running", queue_payload=payload,
    )
    db.create_job_phases(job, STAGES)
    conn = db.get_connector()
    for code, state in zip(STAGES, stage_states):
        conn.execute("UPDATE job_phases SET state = ? WHERE job_id = ? AND phase_code = ?", (state, job, code))
    conn.execute(
        "UPDATE jobs SET status = ?, finished_at = CURRENT_TIMESTAMP, log = 'boom' WHERE id = ?", (status, job),
    )
    return job


def states(job):
    return [p["state"] for p in db.get_job_phases(job)]


def dispatch_next(monkeypatch):
    """Dequeue and start the next run; return (job id, phase, runner)."""
    started = []

    def fake(self, phase, runner, job_id, input_path, payload):
        started.append((job_id, phase, runner.name))
        return "Started"

    monkeypatch.setattr(JobDispatcher, "_dispatch_to_runner", fake)
    job = db.dequeue_next_job()
    assert job is not None, "nothing was queued"
    dispatcher = JobDispatcher(
        indexing_runner=_Runner("indexing"), scoring_runner=_Runner("scoring"), selection_runner=_Runner("selection"),
    )
    assert dispatcher._start_job(job, {}) == (True, None)
    return started[0]


@pytest.mark.parametrize(
    "status, before, after",
    [
        ("completed", ("completed", "completed", "completed"), ["completed", "queued", "completed"]),
        ("failed", ("completed", "failed", "pending"), ["completed", "queued", "pending"]),
        ("interrupted", ("completed", "interrupted", "pending"), ["completed", "queued", "pending"]),
    ],
)
def test_rerun_starts_the_chosen_stage_of_an_ended_run(client, monkeypatch, status, before, after):
    job = ended_run(status, *before)
    assert client.post(f"/runs/{job}/stages/scoring/retry").status_code == 200
    row = db.get_job(job)
    assert (row["status"], row["finished_at"]) == ("queued", None)
    assert row["log"] == "Re-running stage scoring"
    assert states(job) == after
    assert dispatch_next(monkeypatch) == (job, "scoring", "scoring")


def test_completed_run_ends_again_after_the_chosen_stage(client, monkeypatch):
    job = ended_run("completed", "completed", "completed", "completed")
    client.post(f"/runs/{job}/stages/scoring/retry")
    dispatch_next(monkeypatch)
    db.update_job_status(job, "running")
    db.update_job_status(job, "completed")
    assert db.get_job(job)["status"] == "completed"
    assert states(job) == ["completed", "completed", "completed"]


def test_unfinished_stages_follow_a_rerun_of_an_earlier_one(client, monkeypatch):
    job = ended_run("failed", "completed", "failed", "pending")
    assert client.post(f"/runs/{job}/stages/indexing/retry").status_code == 200
    assert states(job) == ["queued", "pending", "pending"]
    assert dispatch_next(monkeypatch) == (job, "indexing", "indexing")


@pytest.mark.parametrize("stage, status, reason", [("scoring", "cancelled", "cancelled"), ("keywords", "completed", "no stage")])
def test_rerun_is_refused_with_a_reason(client, stage, status, reason):
    job = ended_run(status, "completed", "completed", "completed")
    response = client.post(f"/runs/{job}/stages/{stage}/retry")
    assert response.status_code == 409
    assert reason in response.json()["detail"].lower()
    assert db.get_job(job)["status"] == status
    assert states(job) == ["completed", "completed", "completed"]


def test_rerun_waits_for_an_unfinished_earlier_stage(client):
    job = ended_run("failed", "completed", "failed", "completed")
    response = client.post(f"/runs/{job}/stages/culling/retry")
    assert response.status_code == 409
    assert "'scoring' is unfinished" in response.json()["detail"]
    assert db.get_job(job)["status"] == "failed"
    assert states(job) == ["completed", "failed", "completed"]


def test_rerun_with_nothing_stale_is_refused(client):
    """A stage that had no images is planned again; with nothing stale the runner would never start."""
    job = ended_run("completed", "completed", "completed", "completed", stage_images=())
    response = client.post(f"/runs/{job}/stages/scoring/retry")
    assert response.status_code == 409
    assert "nothing to re-run" in response.json()["detail"].lower()
    assert db.get_job(job)["status"] == "completed"
    assert states(job) == ["completed", "completed", "completed"]


def test_a_failed_work_check_does_not_block_the_rerun(client, monkeypatch):
    def broken(*args):
        raise ValueError("planner down")

    monkeypatch.setattr(JobDispatcher, "stage_has_work", staticmethod(broken))
    job = ended_run("completed", "completed", "completed", "completed", stage_images=())
    assert client.post(f"/runs/{job}/stages/scoring/retry").status_code == 200
    assert db.get_job(job)["status"] == "queued"


def test_rerun_hands_the_saved_images_to_the_runner(client, monkeypatch):
    job = ended_run("completed", "completed", "completed", "completed", stage_images=(7, 8))
    assert client.post(f"/runs/{job}/stages/scoring/retry").status_code == 200
    seen = []
    monkeypatch.setattr(
        "modules.job_dispatcher.JobDispatcher._dispatch_to_runner",
        lambda self, phase, runner, job_id, input_path, payload: seen.append(
            JobDispatcher._explicit_stage_resolved_ids(JobDispatcher._fresh_payload(job_id, payload), "scoring")
        ) or "Started",
    )
    job_row = db.dequeue_next_job()
    dispatcher = JobDispatcher(scoring_runner=_Runner("scoring"), indexing_runner=_Runner("indexing"))
    assert dispatcher._start_job(job_row, {}) == (True, None)
    assert seen == [[7, 8]]


def test_rerun_of_an_unknown_run_is_not_found(client):
    assert client.post("/runs/999999/stages/scoring/retry").status_code == 404


def test_rerun_on_an_active_run_waits_for_the_current_stage(client):
    job = ended_run("running", "completed", "completed", "running")
    assert client.post(f"/runs/{job}/stages/scoring/retry").status_code == 200
    assert db.get_job(job)["status"] == "running"
    assert db.get_running_job_for_phase_continuation()["_active_phase_code"] == "culling"
    db.update_job_status(job, "completed")
    assert db.get_job(job)["status"] == "running"
    assert db.get_running_job_for_phase_continuation()["_active_phase_code"] == "scoring"
