"""E2E: a recorded "remove" is checked against the threshold T again before it is carried out (af-zccva).

``pytest.mark.postgres``. The agent's JSON contract is stubbed; the gates, the actions and the database are real.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from unittest.mock import MagicMock, patch

import pytest

pytestmark = [pytest.mark.postgres]

from modules import db  # noqa: E402
from modules import localization_auto_select as auto  # noqa: E402
from modules.agent_cull import actions, fingerprint  # noqa: E402
from modules.agent_cull.cli_adapter import MockAgentCullProvider  # noqa: E402
from modules.agent_cull.config import AgentCullConfig  # noqa: E402
from modules.agent_cull.discovery import ReviewUnit  # noqa: E402
from modules.agent_cull.discovery_db import load_unit_rows  # noqa: E402
from modules.agent_cull.repository import list_recommendations_for_group  # noqa: E402
from modules.agent_cull.service import run_agent_review_for_unit  # noqa: E402
from modules.bird_species_eligibility import build_bird_species_keyword_csv  # noqa: E402
from modules.localization import write_run  # noqa: E402
from modules.localization_selection import revoke_selection  # noqa: E402

V1 = "synthet/bird-detect-v0/bird_detect_v1.pt"
STALE = {"ok": False, "error": "stale_group_state"}


@pytest.fixture(autouse=True)
def cfg(postgres_test_session, clean_postgres, monkeypatch):
    monkeypatch.setattr(auto, "settings", lambda: {"enabled": True, "min_confidence": 0.8})
    cfg = replace(AgentCullConfig(), enabled=True, allow_metadata_only_remove=True)
    monkeypatch.setattr(actions, "load_agent_cull_config", lambda: cfg)
    monkeypatch.setattr(fingerprint, "load_agent_cull_config", lambda: cfg)
    return cfg


def _image(stack_id: int, pick: int, keywords: str) -> int:
    iid = int(db.get_connector().execute_returning(
        "INSERT INTO images (file_path, bird_bbox, stack_id, pick_status, score_general) "
        "VALUES (?, ?::jsonb, ?, ?, 0.5) RETURNING id",
        (f"/tmp/cull-{uuid.uuid4().hex}.jpg", json.dumps({"detected": False}), stack_id, pick))[0]["id"])
    db.update_image_keywords_for_image(iid, keywords, source="auto")
    write_run({"image_id": iid, "detector_key": "bird", "detector_version": V1, "detector_config_hash": "h",
               "coord_space": "display_normalized", "display_width": 1000, "display_height": 500,
               "status": "detected", "is_retryable": False, "is_current": True},
              [{"conf": 0.9, "rank": 0, "region": (0.1, 0.2, 0.5, 0.6)}], publish=True)
    return iid


def _review(cfg, *rejected_keywords: str) -> tuple[int, list[int]]:
    """Review one picked hawk against photos the agent wants removed. Returns group id and rejected ids."""
    sid = int(db.get_connector().execute_returning("INSERT INTO stacks (name) VALUES ('s') RETURNING id", ())[0]["id"])
    picked = _image(sid, 1, "birds, species:Hawk")
    rejected = [_image(sid, -1, kw) for kw in rejected_keywords]
    ids = (picked, *rejected)
    unit = ReviewUnit(review_unit_key=f"stack:{sid}", stack_id=sid, sub_stack_id=None, image_ids=ids,
                      picked_ids=(picked,), rejected_ids=tuple(rejected), neutral_ids=(), usable_ids=ids,
                      hierarchy_tier="substack")
    response = {"group_decision": "apply_removals", "confidence": 0.99, "summary": "s", "vision_used": True,
                "viewed_image_ids": list(ids), "rejected_image_decisions": [
                    {"image_id": i, "decision": "remove", "confidence": 0.99, "reason": "dup",
                     "better_alternatives": [picked], "risk_flags": []} for i in rejected]}
    rows = load_unit_rows(unit)
    for row in rows.values():
        row["usable"] = True
    with patch("modules.agent_cull.service.validate_raw_agent_response",
               return_value=MagicMock(ok=True, data=response)), \
         patch("modules.agent_cull.service.build_prompt", return_value="p"):
        out = run_agent_review_for_unit(unit, rows, cfg, dry_run=False, provider=MockAgentCullProvider("{}"))
    return int(out["group_id"]), rejected


def _rec(group_id: int, image_id: int) -> dict:
    return next(r for r in list_recommendations_for_group(group_id) if int(r["image_id"]) == image_id)


def _fall_below_threshold(image_id: int) -> None:
    """Revoke the selection below T and clear the label the way the species runner does when it abstains."""
    assert revoke_selection(image_id, auto.BELOW_CONFIDENCE)["status"] == "revoked"
    cleared = build_bird_species_keyword_csv(image_id, new_species=[])
    db.update_image_keywords_for_image(image_id, cleared, source="auto", scope="species")


def _exists(image_id: int) -> bool:
    return db.get_connector().query_one("SELECT id FROM images WHERE id = ?", (image_id,)) is not None


def test_a_remove_recorded_before_the_label_was_lost_is_not_carried_out(cfg):
    group, (photo,) = _review(cfg, "birds, species:Hawk")
    assert _rec(group, photo)["final_decision"] == "remove"
    _fall_below_threshold(photo)
    assert actions.apply_candidates_action(group) == STALE
    assert actions.approve_action(group) == STALE
    assert actions.delete_approved_action(group) == STALE
    assert _exists(photo)


def test_an_approved_remove_is_not_deleted_after_the_label_is_lost(cfg):
    group, (photo,) = _review(cfg, "birds, species:Hawk")
    assert actions.approve_action(group)["updated"] == 1
    _fall_below_threshold(photo)
    assert actions.delete_approved_action(group) == STALE
    assert _exists(photo)


def test_a_photo_that_never_had_a_label_is_protected_once_it_falls_below(cfg):
    group, (photo,) = _review(cfg, "birds")
    assert actions.approve_action(group)["updated"] == 1
    assert revoke_selection(photo, auto.BELOW_CONFIDENCE)["status"] == "revoked"
    assert actions.delete_approved_action(group) == STALE
    assert _exists(photo)


def test_rejecting_the_protected_photo_releases_the_rest_of_the_group(cfg):
    group, (lost, other) = _review(cfg, "birds, species:Hawk", "birds, species:Hawk")
    assert actions.approve_action(group)["updated"] == 2
    _fall_below_threshold(lost)
    assert actions.delete_approved_action(group) == STALE
    assert actions.reject_action(group, recommendation_ids=[int(_rec(group, lost)["id"])])["updated"] == 1
    assert [d["image_id"] for d in actions.delete_approved_action(group)["deleted"]] == [other]
    assert _exists(lost) and not _exists(other)


def test_a_remove_that_still_holds_is_carried_out(cfg):
    group, (photo,) = _review(cfg, "birds, species:Hawk")
    assert actions.apply_candidates_action(group)["ok"] is True
    assert actions.approve_action(group)["updated"] == 1
    assert [d["image_id"] for d in actions.delete_approved_action(group)["deleted"]] == [photo]
    assert not _exists(photo)


def test_a_photo_whose_species_label_was_its_only_keyword_is_protected(cfg):
    group, (photo,) = _review(cfg, "species:Hawk")
    assert actions.approve_action(group)["updated"] == 1
    _fall_below_threshold(photo)
    assert actions.delete_approved_action(group) == STALE
    assert _exists(photo)
