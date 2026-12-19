"""E2E: spec 09's automatic selection rule inside write_run (#867). ``pytest.mark.postgres``."""

from __future__ import annotations

import json
import uuid

import pytest

pytestmark = [pytest.mark.postgres]

from modules import db  # noqa: E402
from modules import localization_auto_select as auto  # noqa: E402
from modules.localization import write_run  # noqa: E402
from modules.localization_selection import active_selection, revoke_selection, select_region  # noqa: E402

V1 = "synthet/bird-detect-v0/bird_detect_v1.pt"
V0 = "synthet/bird-detect-v0/bird_detect_v0.pt"
SENTINEL = {"detected": False}


@pytest.fixture(autouse=True)
def _postgres_clean(postgres_test_session, clean_postgres, monkeypatch):
    monkeypatch.setattr(auto, "settings", lambda: {"enabled": True, "min_confidence": None})
    yield


def _image() -> int:
    row = db.get_connector().execute_returning(
        "INSERT INTO images (file_path, bird_bbox) VALUES (?, ?::jsonb) RETURNING id",
        (f"/tmp/auto-{uuid.uuid4().hex}.jpg", json.dumps(SENTINEL)))
    return int(row[0]["id"])


def _run(image_id: int, *, version: str = V1, publish: bool = True, status: str = "detected",
         boxes=((0.1, 0.2, 0.5, 0.6, 0.9),)) -> int:
    run = {"image_id": image_id, "detector_key": "bird", "detector_version": version,
           "detector_config_hash": "h", "coord_space": "display_normalized", "display_width": 1000,
           "display_height": 500, "status": status, "is_retryable": False, "is_current": publish}
    regions = [{"conf": c, "rank": i, "region": (x1, y1, x2, y2)} for i, (x1, y1, x2, y2, c) in enumerate(boxes)]
    return write_run(run, regions if status == "detected" else [], publish=publish)


def _decisions(image_id: int) -> list[str]:
    rows = db.get_connector().query(
        "SELECT reason FROM image_localization_selection_decisions WHERE image_id = ? ORDER BY id", (image_id,))
    return [r["reason"] for r in rows]


def test_a_v1_run_gets_an_active_selection_in_the_same_write():
    iid = _image()
    run_id = _run(iid)
    sel = active_selection(iid)
    assert sel is not None and sel["selected_by"] == auto.selected_by(None)
    assert int(sel["localization_run_id"]) == run_id and sel["evidence"]["run_id"] == run_id
    assert _decisions(iid) == []


def test_a_v0_run_is_declined_and_recorded():
    iid = _image()
    _run(iid, version=V0)
    assert active_selection(iid) is None and _decisions(iid) == ["not_v1"]


def test_a_newer_run_supersedes_the_rules_own_selection():
    iid = _image()
    first = _run(iid)
    second = _run(iid, boxes=((0.2, 0.2, 0.6, 0.6, 0.95),))
    sel = active_selection(iid)
    assert int(sel["localization_run_id"]) == second != first
    revoked = db.get_connector().query_one(
        "SELECT revoked_reason FROM image_localization_selections WHERE image_id = ? AND localization_run_id = ?",
        (iid, first))
    assert revoked["revoked_reason"] == "superseded"


def test_another_selectors_selection_is_never_replaced():
    iid = _image()
    artifact = _run(iid, publish=False)
    region = db.get_connector().query_one(
        "SELECT id FROM image_regions WHERE localization_run_id = ? AND rank = 0", (artifact,))["id"]
    assert select_region(iid, int(region), "v1_regate_rule/3:abc")["status"] == "selected"
    _run(iid)
    assert active_selection(iid)["selected_by"] == "v1_regate_rule/3:abc"
    assert _decisions(iid) == ["other_selection_active"]


def test_no_detection_is_recorded_without_a_selection():
    iid = _image()
    _run(iid, status="no_detection")
    assert active_selection(iid) is None and _decisions(iid) == ["no_detection"]


def _old_box(image_id: int) -> None:
    db.get_connector().execute(
        "UPDATE images SET bird_bbox = ?::jsonb WHERE id = ?",
        (json.dumps({"x1": 1, "y1": 2, "x2": 30, "y2": 40, "conf": 0.3, "img_w": 1000, "img_h": 500}), image_id))


def _stored_input(image_id: int) -> dict:
    from modules.bird_species import stored_box_input

    return stored_box_input(image_id, {"mode": "legacy"})


def test_species_ignores_the_older_box_after_a_revoke_below_threshold():
    iid = _image()
    _old_box(iid)
    _run(iid)
    assert revoke_selection(iid, auto.BELOW_CONFIDENCE)["status"] == "revoked"
    choice = _stored_input(iid)
    assert choice["mode"] == "full_frame" and choice["below_threshold"] is True


def test_species_uses_the_older_box_after_a_full_rollback():
    iid = _image()
    _old_box(iid)
    _run(iid)
    revoke_selection(iid, "auto_select_revoke")
    assert _stored_input(iid)["mode"] == "stored_box"


@pytest.mark.parametrize("status", ["retryable_error", "no_detection"])
def test_species_still_ignores_the_older_box_after_a_later_run_without_a_box(status):
    iid = _image()
    _old_box(iid)
    _run(iid)
    revoke_selection(iid, auto.BELOW_CONFIDENCE)
    _run(iid, status=status)
    assert _stored_input(iid)["below_threshold"] is True


def _select_rank0(image_id: int, run_id: int) -> None:
    region = db.get_connector().query_one(
        "SELECT id FROM image_regions WHERE localization_run_id = ? AND rank = 0", (run_id,))["id"]
    assert select_region(image_id, int(region), "owner")["status"] == "selected"


def test_a_newer_selection_clears_the_revoke_below_threshold():
    iid = _image()
    _old_box(iid)
    run_id = _run(iid)
    revoke_selection(iid, auto.BELOW_CONFIDENCE)
    _select_rank0(iid, run_id)
    assert _stored_input(iid)["mode"] == "stored_box"
    revoke_selection(iid, "auto_select_revoke")
    assert _stored_input(iid)["mode"] == "stored_box"


def test_species_uses_the_selected_box_after_a_run_declined_below_threshold(monkeypatch):
    iid = _image()
    monkeypatch.setattr(auto, "settings", lambda: {"enabled": True, "min_confidence": 0.95})
    run_id = _run(iid)
    assert _decisions(iid) == [auto.BELOW_CONFIDENCE]
    _select_rank0(iid, run_id)
    assert _stored_input(iid)["mode"] == "stored_box"


def _threshold(monkeypatch, value, *, enabled=True) -> None:
    monkeypatch.setattr(auto, "settings", lambda: {"enabled": enabled, "min_confidence": value})


LOW = ((0.1, 0.2, 0.5, 0.6, 0.4),)


def test_species_ignores_the_older_box_after_a_decline_below_threshold(monkeypatch):
    iid = _image()
    _old_box(iid)
    _threshold(monkeypatch, 0.6)
    _run(iid, boxes=LOW)
    assert _decisions(iid) == [auto.BELOW_CONFIDENCE]
    assert _stored_input(iid)["below_threshold"] is True


def test_species_ignores_the_box_restored_when_a_newer_run_is_declined(monkeypatch):
    iid = _image()
    _old_box(iid)
    _threshold(monkeypatch, 0.6)
    _run(iid)
    _run(iid, boxes=LOW)
    assert active_selection(iid) is None
    assert _stored_input(iid)["below_threshold"] is True


@pytest.mark.parametrize("status", ["retryable_error", "terminal_error", "disabled"])
def test_a_decline_below_threshold_survives_a_later_error_run(monkeypatch, status):
    iid = _image()
    _old_box(iid)
    _threshold(monkeypatch, 0.6)
    _run(iid, boxes=LOW)
    _run(iid, status=status)
    assert _stored_input(iid)["below_threshold"] is True


def test_a_decline_does_not_outlive_a_lowered_threshold(monkeypatch):
    iid = _image()
    _old_box(iid)
    _threshold(monkeypatch, 0.6)
    run_id = _run(iid, boxes=LOW)
    _threshold(monkeypatch, 0.3)
    assert _stored_input(iid)["mode"] == "stored_box"
    _select_rank0(iid, run_id)
    revoke_selection(iid, "auto_select_revoke")
    assert _stored_input(iid)["mode"] == "stored_box"


def test_a_decline_does_not_outlive_turning_the_rule_off(monkeypatch):
    iid = _image()
    _old_box(iid)
    _threshold(monkeypatch, 0.6)
    _run(iid, boxes=LOW)
    _threshold(monkeypatch, 0.6, enabled=False)
    assert _stored_input(iid)["mode"] == "stored_box"


def test_a_rolled_back_selection_on_a_newer_run_ends_an_older_decline(monkeypatch):
    iid = _image()
    _old_box(iid)
    _threshold(monkeypatch, 0.6)
    _run(iid, boxes=LOW)
    _run(iid)
    assert auto.is_own(active_selection(iid))
    revoke_selection(iid, "auto_select_revoke")
    assert _stored_input(iid)["mode"] == "stored_box"
    _run(iid, boxes=LOW)
    assert _stored_input(iid)["below_threshold"] is True


def test_a_decline_after_a_rollback_on_the_same_run_is_honoured(monkeypatch):
    iid = _image()
    _old_box(iid)
    run_id = _run(iid, boxes=LOW)
    revoke_selection(iid, "auto_select_revoke")
    assert _stored_input(iid)["mode"] == "stored_box"
    _threshold(monkeypatch, 0.6)
    run = db.get_connector().query_one("SELECT * FROM image_localization_runs WHERE id = ?", (run_id,))
    db.get_connector().run_transaction(lambda tx: auto.apply(tx, run, run_id, min_confidence=0.6))
    assert _decisions(iid) == [auto.BELOW_CONFIDENCE]
    assert _stored_input(iid)["below_threshold"] is True


def test_another_selectors_revoked_selection_does_not_end_a_decline(monkeypatch):
    iid = _image()
    _old_box(iid)
    _threshold(monkeypatch, 0.6)
    _run(iid, boxes=LOW)
    _select_rank0(iid, _run(iid, publish=False))
    assert _stored_input(iid)["mode"] == "stored_box"
    revoke_selection(iid, "owner_revoke")
    assert _stored_input(iid)["below_threshold"] is True


@pytest.mark.parametrize("kw", [{"version": V0, "boxes": LOW}, {"status": "no_detection"},
                                {"boxes": ((0.1, 0.1, 0.12, 0.12, 0.4),)}])
def test_other_decline_reasons_keep_the_stored_box(monkeypatch, kw):
    iid = _image()
    _old_box(iid)
    _threshold(monkeypatch, 0.6)
    _run(iid, **kw)
    assert active_selection(iid) is None and auto.BELOW_CONFIDENCE not in _decisions(iid)
    assert _stored_input(iid)["mode"] == "stored_box"


def test_species_still_uses_a_stored_box_without_any_selection_history():
    iid = _image()
    _old_box(iid)
    assert _stored_input(iid)["mode"] == "stored_box"


def test_a_rule_failure_rolls_back_only_the_rule(monkeypatch):
    def half_then_fail(tx, run, run_id, **kw):
        tx.execute("INSERT INTO image_localization_selection_decisions (localization_run_id, image_id, rule_sha, "
                   "reason) VALUES (?, ?, 'x', 'partial')", (run_id, run["image_id"]))
        raise RuntimeError("rule broke")

    monkeypatch.setattr(auto, "apply", half_then_fail)
    iid = _image()
    run_id = _run(iid)
    current = db.get_connector().query_one(
        "SELECT id FROM image_localization_runs WHERE image_id = ? AND is_current", (iid,))
    assert int(current["id"]) == run_id
    assert _decisions(iid) == [] and active_selection(iid) is None


def test_agent_cull_keeps_unlabelled_photos_below_threshold(monkeypatch):
    from modules.agent_cull.config import AgentCullConfig
    from modules.agent_cull.service import species_withheld_ids

    monkeypatch.setattr(auto, "settings", lambda: {"enabled": True, "min_confidence": 0.8})
    revoked, declined, selected = _image(), _image(), _image()
    _run(revoked)
    assert revoke_selection(revoked, auto.BELOW_CONFIDENCE)["status"] == "revoked"
    _run(declined, boxes=((0.1, 0.2, 0.5, 0.6, 0.5),))
    _run(selected)
    ids = (revoked, declined, selected)
    validated = {"rejected_image_decisions": [{"image_id": i, "decision": "remove"} for i in ids]}
    rows = {i: {"keywords": "birds"} for i in ids}
    assert species_withheld_ids(AgentCullConfig(), validated, rows) == {revoked, declined}

    rows[declined] = {"keywords": "species:Hawk"}
    assert species_withheld_ids(AgentCullConfig(), validated, rows) == {revoked}
