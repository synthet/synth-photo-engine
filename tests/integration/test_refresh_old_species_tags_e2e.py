"""E2E: apply and undo of the species tag refresh (af-6cpk3). ``pytest.mark.postgres``."""

from __future__ import annotations

import json
import uuid

import pytest

pytestmark = [pytest.mark.postgres]

from modules import db
from scripts.maintenance import refresh_old_species_tags as cli

BOX = {"x1": 0.1, "y1": 0.1, "x2": 0.6, "y2": 0.6}
OLD_DATE = "2026-04-02 04:11:11.652341"


@pytest.fixture(autouse=True)
def _postgres_clean(postgres_test_session, clean_postgres):
    yield


def _image(rows: dict[str, tuple[str, float]], box=BOX) -> int:
    conn = db.get_connector()
    iid = int(conn.execute_returning(
        "INSERT INTO images (file_path, bird_bbox) VALUES (?, ?::jsonb) RETURNING id",
        (f"/tmp/sp-{uuid.uuid4().hex}.jpg", json.dumps(box)))[0]["id"])
    db.update_image_keywords_for_image(
        iid, ",".join(rows), source="auto",
        source_map={k.lower(): s for k, (s, _) in rows.items()},
        confidence_map={k.lower(): c for k, (_, c) in rows.items()})
    conn.execute("UPDATE image_keywords SET created_at = ?::timestamp, relevance_weight = 0.7 WHERE image_id = ?",
                 (OLD_DATE, iid))
    return iid


def _old_image() -> int:
    return _image({"birds": ("auto", 0.7), "travel": ("electron_ui", 1.0),
                   "species:Old Bird": ("auto", 1.0), "species:Other Bird": ("bioclip", 0.31)})


def _dump(iid: int) -> str:
    conn = db.get_connector()
    return json.dumps([conn.query("SELECT to_jsonb(i) AS i FROM images i WHERE id = ?", (iid,)),
                       conn.query("SELECT to_jsonb(k) AS k FROM image_keywords k WHERE image_id = ? "
                                  "ORDER BY keyword_id", (iid,))], default=str, sort_keys=True)


def _names(iid: int) -> dict[str, str]:
    return {r["keyword_norm"]: r["source"] for r in db.get_connector().query(
        "SELECT d.keyword_norm, k.source FROM image_keywords k JOIN keywords_dim d ON d.keyword_id = k.keyword_id "
        "WHERE k.image_id = ?", (iid,))}


def _changes(tmp_path, species="New Bird") -> list[tuple[dict, dict]]:
    out = tmp_path / f"{uuid.uuid4().hex}.json"
    cli.freeze(db.get_connector(), out)
    cohort = cli._load_cohort(out)
    return cli.planned_changes(cohort, {b["id"]: {
        "outcome": "named", "species": species, "confidence": 0.9123, "mode": "region"} for b in cohort})


def _apply(tmp_path, changes) -> dict:
    return cli._write_all(db.get_connector(), changes,
                          lambda tx, b, c: cli.apply_one(tx, b, c, True), tmp_path / "log.jsonl")


def _undo(tmp_path, changes) -> dict:
    return cli._write_all(db.get_connector(), changes, cli.undo_one, tmp_path / "log.jsonl")


def test_freeze_selects_only_outdated_images_with_a_box(tmp_path):
    wanted = _old_image()
    _image({"birds": ("auto", 1.0), "species:Old Bird": ("bioclip_region", 0.9)})
    _image({"birds": ("auto", 1.0), "species:Old Bird": ("electron_ui", 1.0), "species:B": ("auto", 1.0)})
    _image({"birds": ("auto", 1.0), "species:Old Bird": ("auto", 1.0)}, box={"detected": False})
    _image({"forest": ("auto", 1.0), "species:Old Bird": ("auto", 1.0)})
    out = tmp_path / "cohort.json"
    assert cli.freeze(db.get_connector(), out)["images"] == 1
    assert [b["id"] for b in cli._load_cohort(out)] == [wanted]


def test_apply_then_undo_restores_the_image_exactly(tmp_path):
    iid = _old_image()
    original = _dump(iid)
    changes = _changes(tmp_path)

    assert _apply(tmp_path, changes) == {"applied": 1}
    assert _names(iid) == {"birds": "auto", "travel": "electron_ui", "species:new bird": "bioclip_region"}
    csv = db.get_connector().query_one("SELECT keywords FROM images WHERE id = ?", (iid,))["keywords"]
    assert csv == "birds,travel,species:New Bird"
    assert cli.verify(db.get_connector(), changes) == {"new": 1, "neither": []}

    assert _undo(tmp_path, changes) == {"restored": 1}
    assert _dump(iid) == original
    assert _undo(tmp_path, changes) == {"already_old": 1}


def test_apply_can_run_again_after_a_stop(tmp_path):
    first, second = _old_image(), _old_image()
    changes = _changes(tmp_path)
    assert _apply(tmp_path, changes[:1]) == {"applied": 1}
    assert _apply(tmp_path, changes) == {"already_applied": 1, "applied": 1}
    assert _names(first) == _names(second)


@pytest.mark.parametrize("edit", [
    "UPDATE images SET bird_bbox = '{\"x1\": 0.2, \"y1\": 0.1, \"x2\": 0.6, \"y2\": 0.6}'::jsonb WHERE id = ?",
    "UPDATE images SET keywords = 'birds' WHERE id = ?",
    "UPDATE image_keywords SET source = 'electron_ui' WHERE image_id = ?",
])
def test_apply_skips_an_image_that_changed(tmp_path, edit):
    iid = _old_image()
    changes = _changes(tmp_path)
    db.get_connector().execute(edit, (iid,))
    edited = _dump(iid)
    assert _apply(tmp_path, changes) == {"changed_since_freeze": 1}
    assert _dump(iid) == edited
    if "bird_bbox" not in edit:  # a new box leaves the tags in their old state
        assert cli.verify(db.get_connector(), changes) == {"neither": [iid]}


def test_apply_leaves_managed_images_to_their_own_writer(tmp_path):
    iid = _old_image()
    changes = _changes(tmp_path)
    db.get_connector().execute(
        "INSERT INTO localization_discovery_state (image_id, legacy_positive, selection_only, species_managed) "
        "VALUES (?, TRUE, FALSE, TRUE) ON CONFLICT (image_id) DO UPDATE SET species_managed = TRUE", (iid,))
    original = _dump(iid)
    assert _apply(tmp_path, changes) == {"managed": 1}
    assert _dump(iid) == original


def test_undo_keeps_a_later_edit(tmp_path):
    iid = _old_image()
    changes = _changes(tmp_path)
    _apply(tmp_path, changes)
    db.update_image_keywords_for_image(iid, "birds,species:Hand Choice", source="electron_ui")
    edited = _dump(iid)
    assert _undo(tmp_path, changes) == {"changed_since_apply": 1}
    assert _dump(iid) == edited


def test_read_only_session_refuses_writes(tmp_path, monkeypatch):
    import psycopg2

    from modules import db_postgres

    iid = _old_image()
    original = _dump(iid)
    monkeypatch.setenv("PGOPTIONS", "")
    try:
        conn = cli._read_only_connector()
        cli.freeze(conn, tmp_path / "cohort.json")
        with pytest.raises(psycopg2.Error):
            conn.execute("UPDATE images SET keywords = '' WHERE id = ?", (iid,))
    finally:
        monkeypatch.setenv("PGOPTIONS", "")
        db_postgres.close_pool()
    assert _dump(iid) == original
