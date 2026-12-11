"""JIT replan for indexing must see files that have no ``images`` row yet (af-mbq98).

``plan_phase`` only sees registered images, so a fresh folder planned to an empty indexing
queue and the dispatcher skipped the phase ("no stale/missing work"). The submit endpoint
already checks ``scope_has_unregistered_files`` (#712); the dispatcher now does the same.
"""

import json

import pytest

from modules.job_dispatcher import JobDispatcher

SCOPE = "/root/isolated-webui/images"


@pytest.fixture
def jit_env(monkeypatch):
    """Real ``_jit_replan_phase`` with planner, claims and DB stubbed."""
    env = {"planned": [], "unregistered": False, "scope_checks": []}

    monkeypatch.setattr("modules.job_dispatcher.db.get_job_by_id", lambda job_id: None)
    monkeypatch.setattr("modules.job_dispatcher.db.update_job_payload", lambda *a, **k: None)
    monkeypatch.setattr(
        "modules.run_phase_planner.plan_phase",
        lambda scope_paths, queue_key, job_id=None, dry_run=False: list(env["planned"]),
    )

    def _unregistered(scope_paths):
        env["scope_checks"].append(list(scope_paths))
        return env["unregistered"]

    monkeypatch.setattr("modules.run_phase_planner.scope_has_unregistered_files", _unregistered)
    monkeypatch.setattr(
        "modules.phase_work_claims.claim_image_phases",
        lambda job_id, queue_key, ids: {"claimed": list(ids)},
    )
    env["running"] = []
    monkeypatch.setattr(
        "modules.phase_work_claims.mark_claims_running",
        lambda job_id, queue_key, ids=None: env["running"].append((job_id, queue_key, list(ids or []))),
    )
    return env


def _replan(queue_key="indexing"):
    payload = {"input_path": SCOPE, "scope_paths": [SCOPE]}
    return JobDispatcher()._jit_replan_phase(92, payload, queue_key, SCOPE)


def test_indexing_with_unregistered_files_is_not_skipped(jit_env):
    jit_env["unregistered"] = True

    _payload, scoped, skip_phase = _replan()

    assert skip_phase is False
    assert scoped is None  # None = the indexing runner discovers the folder's files itself
    assert jit_env["scope_checks"] == [[SCOPE]]


def test_indexing_with_every_file_registered_still_skips(jit_env):
    jit_env["unregistered"] = False

    _payload, scoped, skip_phase = _replan()

    assert skip_phase is True
    assert scoped == []


def test_indexing_with_planned_work_and_no_new_files_keeps_the_planned_ids(jit_env):
    jit_env["planned"] = [5, 6]
    jit_env["unregistered"] = False

    _payload, scoped, skip_phase = _replan()

    assert (scoped, skip_phase) == ([5, 6], False)


def test_indexing_with_planned_work_and_new_files_scans_the_folder(jit_env):
    """af-lpczr: stale registered images plus new files are one folder scan, not the IDs only."""
    jit_env["planned"] = [5, 6]
    jit_env["unregistered"] = True

    _payload, scoped, skip_phase = _replan()

    assert (scoped, skip_phase) == (None, False)
    assert jit_env["scope_checks"] == [[SCOPE]]
    # The planned images stay claimed by this job while the folder scan runs; the job's end
    # releases them (release_claims_for_job), as for a run with an ID list.
    assert jit_env["running"] == [(92, "indexing", [5, 6])]


@pytest.mark.parametrize(
    "scope, root",
    [
        ("D:\\Photos\\2026\\", "D:/Photos/2026"),  # separators and a trailing slash
        ("d:/Photos/2026", "D:/Photos/2026"),  # drive-letter case
        ("/mnt/d/Photos/2026", "D:\\Photos\\2026"),  # WSL and Windows forms of one folder
    ],
)
def test_one_folder_written_two_ways_still_scans_the_folder(jit_env, scope, root):
    """af-7747u: the one-folder check compares canonical paths, not raw strings."""
    jit_env["planned"] = [5, 6]
    jit_env["unregistered"] = True
    payload = {"input_path": root, "scope_paths": [scope]}

    _payload, scoped, skip_phase = JobDispatcher()._jit_replan_phase(92, payload, "indexing", root)

    assert (scoped, skip_phase) == (None, False)


def test_several_scope_folders_keep_the_planned_ids(jit_env):
    """A folder scan covers input_path only, so with several scope folders the IDs stay."""
    jit_env["planned"] = [5, 6]
    jit_env["unregistered"] = True
    payload = {"input_path": SCOPE, "scope_paths": [SCOPE, "/other/folder"]}

    _payload, scoped, skip_phase = JobDispatcher()._jit_replan_phase(92, payload, "indexing", SCOPE)

    assert (scoped, skip_phase) == ([5, 6], False)


def test_other_phases_do_not_look_for_unregistered_files(jit_env):
    jit_env["unregistered"] = True

    _payload, scoped, skip_phase = _replan("scoring")

    assert (scoped, skip_phase) == ([], True)
    assert jit_env["scope_checks"] == []


def test_unregistered_check_failure_keeps_the_old_skip(jit_env, monkeypatch):
    def _boom(scope_paths):
        raise OSError("mount gone")

    monkeypatch.setattr("modules.run_phase_planner.scope_has_unregistered_files", _boom)

    _payload, scoped, skip_phase = _replan()

    assert (scoped, skip_phase) == ([], True)


def test_dispatcher_starts_folder_indexing_for_unregistered_files(jit_env, monkeypatch):
    """End to end through ``_tick``: the indexing runner gets a folder scan, not a skip."""
    jit_env["unregistered"] = True

    class Runner:
        is_running = False

        def __init__(self):
            self.calls = []

        def start_batch(self, *args, **kwargs):
            self.calls.append((args, kwargs))
            return "Started"

    indexing_runner = Runner()
    dispatcher = JobDispatcher(indexing_runner=indexing_runner)
    queued_job = {
        "id": 92,
        "job_type": "indexing",
        "input_path": SCOPE,
        "queue_payload": json.dumps({
            "input_path": SCOPE,
            "scope_paths": [SCOPE],
            "run_mode": "process_stale_or_missing",
        }),
    }
    monkeypatch.setattr("modules.job_dispatcher.db.dequeue_next_job", lambda: queued_job)
    monkeypatch.setattr("modules.job_dispatcher.db.update_job_status", lambda *a, **k: None)
    monkeypatch.setattr("modules.job_dispatcher.db.set_job_phase_state", lambda *a, **k: None)
    monkeypatch.setattr("modules.job_dispatcher.db.reconcile_delegated_jobs", lambda: None)
    monkeypatch.setattr("modules.job_dispatcher.db.get_job_phases", lambda job_id: [])
    monkeypatch.setattr("modules.job_dispatcher.db.get_running_job_for_phase_continuation", lambda: None)
    monkeypatch.setattr("modules.job_dispatcher.db.reconcile_phantom_running_job_phases", lambda **kw: [])
    monkeypatch.setattr("modules.job_dispatcher.db.count_running_pipeline_jobs", lambda **kw: 0)
    monkeypatch.setattr(JobDispatcher, "_make_collector", staticmethod(lambda *a, **k: None))

    dispatcher._tick()

    assert len(indexing_runner.calls) == 1
    args, kwargs = indexing_runner.calls[0]
    assert args[0] == SCOPE
    assert kwargs["resolved_image_ids"] is None
