"""A resumed run becomes visible as queued together with its reset phases (af-h32d7)."""

import pytest

from modules import db

pytestmark = pytest.mark.postgres


@pytest.fixture(autouse=True)
def _clean(postgres_test_session, clean_postgres):
    yield


@pytest.mark.parametrize(
    "status, resume", [("interrupted", db.requeue_job), ("failed", db.restart_failed_job)]
)
def test_dispatcher_never_sees_a_queued_run_with_unreset_phases(monkeypatch, status, resume):
    job = db.create_job("/resume/test", phase_code="indexing", job_type="indexing", status="running")
    db.create_job_phases(job, ["indexing", "scoring", "culling"])
    db.set_job_phase_state(job, "indexing", "completed")
    db.get_connector().execute("UPDATE jobs SET status = ? WHERE id = ?", (status, job))
    db.get_connector().execute(
        "UPDATE job_phases SET state = ? WHERE job_id = ? AND phase_code = 'scoring'", (status, job)
    )
    reset = db.resume_job_phases
    seen = []

    def observed(job_id, **kwargs):
        # A read outside the transaction is what the dispatcher would see at this moment.
        seen.append((db.get_job(job_id)["status"], db.get_queued_jobs_count()))
        return reset(job_id, **kwargs)

    monkeypatch.setattr(db, "resume_job_phases", observed)
    resume(job)

    assert seen == [(status, 0)]
    assert db.dequeue_next_job()["id"] == job
    states = {p["phase_code"]: p["state"] for p in db.get_job_phases(job)}
    assert states == {"indexing": "completed", "scoring": "queued", "culling": "pending"}
