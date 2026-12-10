"""Scoring an image whose required model keeps failing (af-zd136).

A result where one required model returned ``failed`` stores only its per-model rows,
counts consecutive partial attempts in ``image_phase_status.last_error``, and after
three attempts with evidence that the model works on other images skips scoring with a
reason that the re-targeting selectors exclude until it expires. No database: the db
calls are stubbed.
"""
from __future__ import annotations

import datetime
import queue
import threading

import pytest

from modules import db_legacy, phases_policy, pipeline
from modules import score_normalization as snorm
from modules.phases import (
    REQUIRED_MODEL_FAILED_SKIP_TTL_DAYS,
    PhaseCode,
    PhaseExecutor,
    PhaseRegistry,
    PhaseStatus,
)

REQUIRED = ("liqe", "spaq", "topiq")


class _Collector:
    def __init__(self):
        self.failures, self.skips, self.after = [], [], []

    def record_failure(self, image_id, error):
        self.failures.append((image_id, error))

    def record_skip(self, image_id, reason):
        self.skips.append((image_id, reason))

    def record_after(self, image_id, after):
        self.after.append((image_id, after))


@pytest.fixture
def env(monkeypatch):
    """Stub every db/xmp call the ResultWorker makes; ``events`` keeps their order."""
    events = []
    state = {"last_error": None, "evidence": True}
    monkeypatch.setattr(snorm, "get_required_scoring_models", lambda: REQUIRED)
    monkeypatch.setattr(
        pipeline.db, "get_image_phase_status",
        lambda iid, code: {"status": "running", "last_error": state["last_error"]},
    )

    def _evidence(iid, models):
        events.append(("evidence", iid, list(models)))
        return state["evidence"]

    monkeypatch.setattr(pipeline.db, "required_models_succeeded_elsewhere", _evidence)
    monkeypatch.setattr(
        pipeline.db, "_write_image_model_scores",
        lambda iid, result, version: events.append(("ims", iid, version)),
    )
    monkeypatch.setattr(
        pipeline.db, "set_image_phase_status",
        lambda iid, code, status, **kw: events.append(("status", iid, status, kw)),
    )
    monkeypatch.setattr(pipeline.db, "upsert_image", lambda *a, **k: events.append(("upsert",)))
    monkeypatch.setattr(
        pipeline.xmp, "write_metadata_unified", lambda **k: events.append(("xmp",)) or True,
    )
    worker = pipeline.ResultWorker(None, None, threading.Event(), scorer_instance=object())
    collector = _Collector()
    worker.report_collector = collector
    return worker, collector, events, state


def _job(**statuses):
    models = {name: {"status": "success", "score": 50.0, "normalized_score": 0.5} for name in REQUIRED}
    for name, status in statuses.items():
        models[name] = {"status": status, "score": None, "error": "boom"}
    return pipeline.ImageJob(
        image_path="/x/a.jpg", job_id=9, status="success", image_id=5,
        result={"models": models, "summary": {"weighted_scores": {}}, "version": "2.0"},
    )


def _status_events(events):
    return [e for e in events if e[0] == "status"]


def test_first_partial_fails_with_counter_one_and_writes_only_model_rows(env):
    worker, collector, events, _ = env
    worker.process(_job(spaq="failed"))

    assert ("ims", 5, "2.0") in events
    assert not [e for e in events if e[0] in ("upsert", "xmp", "evidence")]
    [(_, iid, status, kw)] = _status_events(events)
    assert (iid, status) == (5, PhaseStatus.FAILED)
    assert kw["error"] == "partial_required_models:1:spaq"
    assert collector.failures == [(5, "partial_required_models:1:spaq")]
    assert collector.after == []


def test_third_partial_with_evidence_skips(env):
    worker, collector, events, state = env
    state["last_error"] = "partial_required_models:2:liqe"
    worker.process(_job(topiq="failed", spaq="failed"))

    kinds = [e[0] for e in events]
    assert kinds.index("evidence") < kinds.index("ims")  # read before own rows are rewritten
    assert ("evidence", 5, ["spaq", "topiq"]) in events
    [(_, _, status, kw)] = _status_events(events)
    assert status == PhaseStatus.SKIPPED
    assert kw["skip_reason"] == "required_model_failed:spaq,topiq"
    assert kw["error"] == "partial_required_models:3:spaq,topiq"
    assert collector.skips == [(5, "required_model_failed:spaq,topiq")]
    assert "upsert" not in kinds and "xmp" not in kinds


def test_third_partial_without_evidence_fails_with_counter_three(env):
    worker, collector, events, state = env
    state["last_error"] = "partial_required_models:2:spaq"
    state["evidence"] = False
    worker.process(_job(spaq="failed"))

    [(_, _, status, kw)] = _status_events(events)
    assert status == PhaseStatus.FAILED
    assert kw["error"] == "partial_required_models:3:spaq"
    assert collector.failures == [(5, "partial_required_models:3:spaq")]


def test_second_partial_does_not_ask_for_evidence(env):
    worker, _, events, state = env
    state["last_error"] = "partial_required_models:1:spaq"
    worker.process(_job(spaq="failed"))

    assert not [e for e in events if e[0] == "evidence"]
    [(_, _, status, kw)] = _status_events(events)
    assert (status, kw["error"]) == (PhaseStatus.FAILED, "partial_required_models:2:spaq")


def test_unrelated_previous_error_restarts_the_counter(env):
    worker, _, events, state = env
    state["last_error"] = "Scoring failed: CUDA out of memory"
    worker.process(_job(spaq="failed"))
    [(_, _, _, kw)] = _status_events(events)
    assert kw["error"] == "partial_required_models:1:spaq"


def test_full_success_after_partials_goes_done(env):
    worker, collector, events, state = env
    state["last_error"] = "partial_required_models:2:spaq"
    worker.process(_job())

    kinds = [e[0] for e in events]
    assert "upsert" in kinds and "xmp" in kinds and "ims" not in kinds
    [(_, _, status, kw)] = _status_events(events)
    assert status == PhaseStatus.DONE
    assert "error" not in kw  # DONE without error clears last_error in set_image_phase_status
    assert collector.failures == [] and collector.skips == []


@pytest.mark.parametrize("statuses", [{"spaq": "not_loaded"}, {"arniqa": "failed"}])
def test_not_loaded_or_non_required_failure_keeps_the_full_path(env, statuses):
    worker, _, events, _ = env
    job = _job()
    for name, status in statuses.items():
        job.result["models"][name] = {"status": status, "score": None}
    worker.process(job)

    assert "upsert" in [e[0] for e in events]
    [(_, _, status, _)] = _status_events(events)
    assert status == PhaseStatus.DONE


def test_all_models_failed_still_goes_to_the_failed_handler(env):
    worker, collector, events, _ = env
    job = _job(liqe="failed", spaq="failed", topiq="failed")
    job.status, job.error = "failed", "All models failed"
    worker.process(job)

    [(_, _, status, kw)] = _status_events(events)
    assert (status, kw["error"]) == (PhaseStatus.FAILED, "All models failed")
    assert "ims" not in [e[0] for e in events]
    assert collector.failures == [(5, "All models failed")]


# --- policy and prep --------------------------------------------------------


@pytest.fixture
def _registry():
    PhaseRegistry._executors.clear()
    PhaseRegistry.register(PhaseExecutor(code=PhaseCode.SCORING, executor_version="5.2.0"))
    yield
    PhaseRegistry._executors.clear()


def _skipped(monkeypatch, reason, age_days, version="5.2.0"):
    row = {
        "status": "skipped", "executor_version": version, "skip_reason": reason,
        "updated_at": datetime.datetime.now() - datetime.timedelta(days=age_days),
    }
    monkeypatch.setattr(phases_policy.db, "get_image_phase_statuses", lambda iid: {"scoring": row})


@pytest.mark.parametrize("age_days, should_run, reason", [
    (1, False, phases_policy.REQUIRED_MODEL_FAILED_SKIP_ACTIVE),
    (REQUIRED_MODEL_FAILED_SKIP_TTL_DAYS + 1, True, "required_model_failed_expired"),
])
def test_policy_expires_required_model_skip(monkeypatch, _registry, age_days, should_run, reason):
    _skipped(monkeypatch, "required_model_failed:spaq", age_days)
    decision = phases_policy.explain_phase_run_decision(1, PhaseCode.SCORING)
    assert (decision["should_run"], decision["reason"]) == (should_run, reason)


def test_policy_other_skips_unchanged(monkeypatch, _registry):
    _skipped(monkeypatch, "no_tags_produced", REQUIRED_MODEL_FAILED_SKIP_TTL_DAYS + 5)
    decision = phases_policy.explain_phase_run_decision(1, PhaseCode.SCORING)
    assert (decision["should_run"], decision["reason"]) == (False, "already_skipped_current_executor")


def test_policy_executor_change_still_reruns_required_model_skip(monkeypatch, _registry):
    _skipped(monkeypatch, "required_model_failed:spaq", 1, version="5.1.0")
    decision = phases_policy.explain_phase_run_decision(1, PhaseCode.SCORING)
    assert (decision["should_run"], decision["reason"]) == (True, "executor_version_changed")


def test_prep_leaves_an_active_required_model_skip_untouched(monkeypatch):
    writes = []
    monkeypatch.setattr(pipeline.db, "set_image_phase_status", lambda *a, **k: writes.append((a, k)))
    monkeypatch.setattr(
        phases_policy, "explain_phase_run_decision",
        lambda *a, **k: {"should_run": False, "reason": phases_policy.REQUIRED_MODEL_FAILED_SKIP_ACTIVE},
    )
    out = queue.Queue()
    worker = pipeline.PrepWorker(None, out, threading.Event(), scorer_ref=None)
    job = pipeline.ImageJob(image_path="/x/a.jpg", job_id=None, image_id=5, thumbnail_path="/x/t.jpg")

    assert worker._apply_scoring_prep(job) is False
    assert writes == []
    assert (job.status, job.skip_reason) == ("skipped", phases_policy.REQUIRED_MODEL_FAILED_SKIP_ACTIVE)
    assert out.get_nowait() is job


# --- SQL ---------------------------------------------------------------------


class _SqlConn:
    def __init__(self, one=None):
        self.sql, self.one = [], one

    def query(self, sql, params=None):
        self.sql.append(sql)
        return []

    def query_one(self, sql, params=None):
        self.sql.append((sql, params))
        return self.one


@pytest.fixture
def pg_conn(monkeypatch):
    conn = _SqlConn()
    monkeypatch.setattr(db_legacy, "_get_db_engine", lambda: "postgres")
    monkeypatch.setattr(db_legacy, "get_connector", lambda: conn)
    monkeypatch.setattr(snorm, "get_required_scoring_models", lambda: REQUIRED)
    return conn


def _excludes(sql):
    return "ips_rmf.skip_reason LIKE 'required_model_failed:%'" in sql and "NOT EXISTS" in sql


def test_retargeting_selectors_exclude_required_model_skips(pg_conn):
    db_legacy.get_incomplete_records(limit=5)
    db_legacy.count_incomplete_records()
    db_legacy.get_incomplete_image_ids_under_folder("/mnt/d/x")
    sqls = [s if isinstance(s, str) else s[0] for s in pg_conn.sql]
    assert len(sqls) == 3 and all(_excludes(s) for s in sqls)
    assert "ips_rmf.image_id = images.id" in sqls[0]
    assert "ips_rmf.image_id = i.id" in sqls[2]


def test_folder_scored_check_excludes_required_model_skips(pg_conn, monkeypatch, tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"x")
    monkeypatch.setattr(db_legacy, "get_or_create_folder", lambda p: 1)
    monkeypatch.setattr(db_legacy, "set_folder_scored", lambda p, v: None)
    db_legacy.check_and_update_folder_status(str(tmp_path))
    assert _excludes(pg_conn.sql[0])


def test_incomplete_predicate_itself_is_unchanged(pg_conn):
    # phantom_score_finalize negates it, and is_image_scoring_complete mirrors it.
    assert "required_model_failed" not in db_legacy.get_phase_incomplete_sql("scoring", "i")
    assert "required_model_failed" not in db_legacy._incomplete_images_where_sql("i")


@pytest.mark.parametrize(
    "row, expected",
    [({"ok": 40, "bad": 1}, True), ({"ok": 3, "bad": 9}, False), ({"ok": 0, "bad": 0}, False), (None, False)],
)
def test_evidence_query(pg_conn, row, expected):
    pg_conn.one = row
    assert db_legacy.required_models_succeeded_elsewhere(5, ["spaq", "topiq"]) is expected
    sql, params = pg_conn.sql[0]
    assert "image_id <> ?" in sql and "is_shadow = FALSE" in sql
    assert params[:2] == ("spaq", 5)
    age = datetime.datetime.now() - params[2]
    assert datetime.timedelta(days=REQUIRED_MODEL_FAILED_SKIP_TTL_DAYS - 1) < age
    assert age <= datetime.timedelta(days=REQUIRED_MODEL_FAILED_SKIP_TTL_DAYS, seconds=5)


def test_exclusion_respects_executor_version(pg_conn):
    from modules.phases import SCORING_EXECUTOR_VERSION

    sql = db_legacy._required_model_failed_skip_exclusion_sql("i")
    assert f"ips_rmf.executor_version = '{SCORING_EXECUTOR_VERSION}'" in sql


def test_repeated_heal_only_passes_end_in_a_skip(env, pg_conn, monkeypatch):
    """Passes that score only the stuck image (no other scoring in between) still stop.

    The evidence comes from other images' existing rows, which do not change between
    passes, so the third consecutive partial attempt skips.
    """
    worker, collector, events, state = env
    pg_conn.one = {"ok": 120, "bad": 2}  # static: nothing else is scored between passes
    monkeypatch.setattr(
        pipeline.db, "required_models_succeeded_elsewhere", db_legacy.required_models_succeeded_elsewhere,
    )
    outcomes = []
    for _ in range(3):
        events.clear()
        worker.process(_job(spaq="failed"))
        [(_, _, status, kw)] = _status_events(events)
        outcomes.append(status)
        state["last_error"] = kw["error"]
    assert outcomes == [PhaseStatus.FAILED, PhaseStatus.FAILED, PhaseStatus.SKIPPED]
    assert collector.skips == [(5, "required_model_failed:spaq")]


def test_evidence_is_false_off_postgres(monkeypatch):
    monkeypatch.setattr(db_legacy, "_get_db_engine", lambda: "firebird")
    assert db_legacy.required_models_succeeded_elsewhere(5, ["spaq"]) is False
