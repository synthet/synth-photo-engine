"""Custom metadata entries against real PostgreSQL (af-1bg5x). ``pytest.mark.postgres``."""

from __future__ import annotations

import importlib.util
import json
import math
from datetime import timedelta
from pathlib import Path

import pytest

pytestmark = [pytest.mark.postgres]

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from modules import db, db_postgres, indexing_runner  # noqa: E402
from modules import image_metadata as store  # noqa: E402
from modules.api.routers.image_metadata import create_image_metadata_router  # noqa: E402

MISSING = 2_000_000_000
NUL, HALF_PAIR, OWL = chr(0), chr(0xD800), chr(0x1F989)


@pytest.fixture(autouse=True)
def _postgres_clean(postgres_test_session, clean_postgres):
    yield


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(create_image_metadata_router(), prefix="/api")
    return TestClient(app, raise_server_exceptions=False)


def _photo(path: str, image_hash: str | None = None) -> int:
    row = db.get_connector().execute_returning(
        "INSERT INTO images (file_path, image_hash, hash_version) VALUES (?, ?, 1) RETURNING id", (path, image_hash))
    return int(row[0]["id"])


@pytest.fixture
def photo() -> int:
    return _photo("/tmp/meta.jpg")


def _note(image_id: int, text: str, name: str = "n", **extra) -> dict:
    return store.upsert_entry(image_id, "note", "user", name=name, content=text, **extra)


def _count() -> int:
    return db_postgres.execute_select_one("SELECT count(*) AS n FROM image_metadata_entries")["n"]


# --- Table ---------------------------------------------------------------------------------------------------


def _table_definition() -> dict:
    return {
        "columns": db_postgres.execute_select(
            "SELECT column_name, udt_name, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_name = 'image_metadata_entries' ORDER BY ordinal_position"),
        "constraints": db_postgres.execute_select(
            "SELECT conname, pg_get_constraintdef(oid) AS definition FROM pg_constraint "
            "WHERE conrelid = to_regclass('image_metadata_entries') ORDER BY conname"),
        "indexes": db_postgres.execute_select(
            "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'image_metadata_entries' ORDER BY indexname"),
    }


def test_migration_and_startup_make_the_same_table():
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine
    from sqlalchemy.engine import URL

    path = Path(__file__).resolve().parents[2] / "migrations/versions/0051_image_metadata_entries.py"
    spec = importlib.util.spec_from_file_location("metadata_0051", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert (migration.revision, migration.down_revision) == ("0051", "0050")
    cfg = db_postgres.get_pg_config()
    assert cfg["dbname"] == db_postgres.POSTGRES_TEST_DB
    engine = create_engine(URL.create("postgresql+psycopg2", cfg["user"], cfg["password"], cfg["host"], cfg["port"],
                                      cfg["dbname"]))

    def run(step):
        with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
            step()

    from_startup = _table_definition()
    assert len(from_startup["columns"]) == 12
    try:
        run(migration.upgrade)  # the app made the table first: nothing changes
        assert _table_definition() == from_startup
        run(migration.downgrade)
        assert _table_definition()["columns"] == []
        run(migration.upgrade)
        assert _table_definition() == from_startup
    finally:
        run(migration.upgrade)
        engine.dispose()


# --- Saving --------------------------------------------------------------------------------------------------


def test_same_version_replaces_and_new_version_is_added(photo):
    first = store.upsert_entry(photo, "llm_output", "model-a", name="caption", version="1", content="old",
                               data={"a": 1}, provenance={"prompt": "p"}, embedding=[1, 0])
    again = store.upsert_entry(photo, "llm_output", "model-a", name="caption", version="1", content="new")
    assert again["id"] == first["id"] and again["content"] == "new"
    assert again["data"] == {} and again["provenance"] == {} and again["embedding_dim"] is None
    assert again["created_at"] == first["created_at"] and again["updated_at"] > first["updated_at"]
    store.upsert_entry(photo, "llm_output", "model-a", name="caption", version="2", content="newer")
    assert {(e["version"], e["content"]) for e in store.list_entries(photo)} == {("1", "new"), ("2", "newer")}


def test_deleting_the_photo_deletes_its_entries(photo):
    _note(photo, "x")
    db.get_connector().execute("DELETE FROM images WHERE id = ?", (photo,))
    assert _count() == 0


def test_user_entry_is_replaced_only_with_the_time_that_was_read(photo):
    note = _note(photo, "first")
    with pytest.raises(store.EntryConflict):
        _note(photo, "second")
    with pytest.raises(store.EntryConflict):
        store.upsert_entry(photo, "note", " User ", name="n", content="second")
    changed = _note(photo, "second", expected_updated_at=note["updated_at"])
    assert changed["id"] == note["id"] and changed["content"] == "second"
    with pytest.raises(store.EntryConflict):
        _note(photo, "third", expected_updated_at=note["updated_at"])
    assert store.get_entry(note["id"])["content"] == "second"


def test_note_without_a_name_gets_its_own(photo):
    assert _note(photo, "a", name="")["name"] != _note(photo, "b", name="")["name"]
    assert _count() == 2


def test_text_that_postgres_cannot_store_is_cleaned(photo):
    entry = store.upsert_entry(photo, "llm_output", "m", content=f"a{NUL}b{HALF_PAIR}",
                               data={f"k{NUL}": [f"x{NUL}{HALF_PAIR}"]})
    assert entry["content"] == "ab?" and entry["data"] == {"k": ["x?"]}


@pytest.mark.parametrize("bad", [
    {"kind": "Bad Kind"}, {"source": " "}, {"source": "s" * 129}, {"version": "v" * 65},
    {"content": "x" * (store.MAX_CONTENT_CHARS + 1)}, {"content": None}, {"content": ""},
    {"data": {"x": math.nan}}, {"data": {"x": "y" * store.MAX_JSON_BYTES}}, {"provenance": [1]},
    {"embedding": []}, {"embedding": [0.0, 0.0]}, {"embedding": [1.0, math.inf]}, {"embedding": [1e39]},
    {"embedding": [1e30]}, {"embedding": [1e-40]}, {"embedding": ["x"]}, {"embedding": [[1.0]]},
    {"embedding": [1.0] * 16_001},
])
def test_invalid_input_is_refused(photo, bad):
    entry = {"kind": "llm_output", "source": "m", "content": "ok"} | bad
    with pytest.raises(ValueError):
        store.upsert_entry(photo, **entry)
    assert _count() == 0


def test_longest_key_fits_the_index(photo):
    entry = store.upsert_entry(photo, "k" * 64, OWL * 128, name=OWL * 128, version=OWL * 64, content="x")
    assert len(entry["name"]) == 128


def test_batch_is_all_or_nothing_and_keeps_the_order(photo):
    other = _photo("/tmp/meta2.jpg")
    rows = [{"image_id": i, "kind": "model_output", "source": "m", "data": {"p": i}} for i in (other, photo)]
    ids = store.upsert_entries(rows)
    assert [store.get_entry(i)["image_id"] for i in ids] == [other, photo]
    assert store.upsert_entries(rows) == ids and store.upsert_entries([]) == []
    new = {"image_id": photo, "kind": "model_output", "source": "new", "content": "x"}
    for bad, error in (
        (new | {"image_id": MISSING}, store.EntryNotFound),
        (new, ValueError),  # twice the same key
        (new | {"source": "user"}, ValueError),
        (new | {"kind": "?"}, ValueError),
        ({"kind": "x"}, ValueError),
    ):
        with pytest.raises(error):
            store.upsert_entries([new, bad])
    with pytest.raises(ValueError):
        store.upsert_entries([new | {"name": str(i)} for i in range(store.MAX_BATCH + 1)])
    assert _count() == 2


# --- Reading -------------------------------------------------------------------------------------------------


def test_search_and_summary(photo):
    store.upsert_entry(photo, "llm_output", "m", version="1", content="An OWL at 100%_x", data={"tags": ["owl"], "n": 1})
    store.upsert_entry(photo, "llm_output", "m", content="b" * 5000, data={"tags": ["fox"]})
    _note(photo, "private")

    def found(**query):
        return [(e["kind"], e["version"]) for e in store.search(**query)[0]]

    assert found(text="owl") == found(text="100%_") == found(contains={"tags": ["owl"]}) == [("llm_output", "1")]
    assert found(text="1%0") == [] and found(version="", kind="llm_output") == [("llm_output", "")]
    long = store.search(source="m", version="")[0][0]
    assert len(long["content"]) == 1000 and long["content_length"] == 5000
    assert long["has_data"] and "data" not in long and long["file_path"] == "/tmp/meta.jpg"
    page, more = store.search(limit=2)
    assert len(page) == 2 and more
    assert store.search(limit=2, offset=2)[1] is False
    sets = {(s["kind"], s["version"]): s for s in store.summary()}
    assert sets[("llm_output", "1")]["entries"] == 1 and sets[("llm_output", "1")]["names"] == [""]
    assert sets[("note", "")]["names"] == []


def test_similar_ignores_other_sizes_and_other_sets(photo):
    near, far, other = (_photo(f"/tmp/sim{i}.jpg") for i in range(3))
    key = {"kind": "embedding", "source": "tower"}
    mine = store.upsert_entry(photo, **key, embedding=[1, 0, 0])
    store.upsert_entry(near, **key, embedding=[0.9, 0.1, 0])
    store.upsert_entry(far, **key, embedding=[0, 1, 0])
    store.upsert_entry(other, **key, embedding=[1.0] * 1500)
    store.upsert_entry(other, "embedding", "another", embedding=[1, 0, 0])
    matches = store.similar(entry_id=mine["id"])
    assert [m["image_id"] for m in matches] == [near, far]
    assert matches[0]["similarity"] > 0.99 and abs(matches[1]["similarity"]) < 1e-6
    assert [m["image_id"] for m in store.similar(embedding=[2, 0, 0], source="tower", limit=1)] == [photo]
    note = _note(photo, "x")
    for bad in ({}, {"entry_id": mine["id"], "embedding": [1]}, {"embedding": [1]}, {"entry_id": note["id"]}):
        with pytest.raises(ValueError):
            store.similar(**bad)


def test_a_slow_search_is_stopped(photo, monkeypatch):
    monkeypatch.setattr(store, "SEARCH_TIMEOUT", "20ms")
    with pytest.raises(store.SearchTimeout):
        store._limited(lambda cur: cur.execute("SELECT pg_sleep(2)"), "test")
    monkeypatch.undo()
    assert db_postgres.execute_select_one("SHOW statement_timeout")["statement_timeout"] == "0"


# --- Merging two rows of one photo ---------------------------------------------------------------------------


def _merge(track_id: int, hash_row_id: int, path: str) -> int:
    existing = db.get_connector().query_one("SELECT * FROM images WHERE id = ?", (hash_row_id,))
    by_path = db.get_connector().query_one("SELECT * FROM images WHERE id = ?", (track_id,))
    return indexing_runner._resolve_split_brain_collision(
        track_id=track_id, hash_row_id=hash_row_id, file_path=path, image_hash="h", hash_version=1,
        existing=existing, existing_by_path=by_path, log=lambda *a, **k: None)


@pytest.mark.parametrize("path_row_hash, survivor", [(None, "hash"), ("stale", "path")])
def test_merge_keeps_the_entries_of_both_rows(path_row_hash, survivor):
    path_row, hash_row = _photo("/tmp/new.nef", path_row_hash), _photo("/tmp/old.nef", "h")
    kept, dropped = (hash_row, path_row) if survivor == "hash" else (path_row, hash_row)
    _note(dropped, "note of the deleted row")
    _note(kept, "note of the kept row")
    _note(dropped, "only on the deleted row", name="own")
    store.upsert_entry(dropped, "xmp", "exiftool", data={"from": "deleted, older"})
    store.upsert_entry(kept, "exif", "exiftool", data={"from": "kept, older"})
    store.upsert_entry(kept, "xmp", "exiftool", data={"from": "kept, newer"})
    store.upsert_entry(dropped, "exif", "exiftool", data={"from": "deleted, newer"})

    assert _merge(path_row, hash_row, "/tmp/new.nef") == kept

    assert db.get_connector().query_one("SELECT id FROM images WHERE id = ?", (dropped,)) is None
    entries = store.list_entries(kept, include_data=True)
    assert sorted(e["content"] for e in entries if e["kind"] == "note") == [
        "note of the deleted row", "note of the kept row", "only on the deleted row"]
    assert {e["kind"]: e["data"] for e in entries if e["kind"] != "note"} == {
        "exif": {"from": "deleted, newer"}, "xmp": {"from": "kept, newer"}}


def test_a_failed_move_deletes_nothing(monkeypatch):
    path_row, hash_row = _photo("/tmp/new.nef", "stale"), _photo("/tmp/old.nef", "h")
    _note(hash_row, "keep me")

    def fail(*_):
        raise RuntimeError("no database")

    monkeypatch.setattr(indexing_runner.image_metadata, "move_entries", fail)
    _merge(path_row, hash_row, "/tmp/new.nef")
    assert store.list_entries(hash_row)[0]["content"] == "keep me"


# --- REST API ------------------------------------------------------------------------------------------------


def test_api_note_life_cycle(client, photo):
    url = f"/api/images/{photo}/metadata"
    note = client.put(url, json={"kind": "note", "source": "user", "content": "hello"}).json()
    assert note["name"] and note["content"] == "hello"
    replace = {"kind": "note", "source": "user", "name": note["name"], "content": "x"}
    assert client.put(url, json=replace).status_code == 409
    one = f"/api/metadata/{note['id']}"
    assert client.patch(one, json={"content": "x"}).status_code == 409
    changed = client.patch(one, json={"content": "edited", "expected_updated_at": note["updated_at"]})
    assert changed.status_code == 200 and changed.json()["content"] == "edited"
    stale = client.patch(one, json={"content": "lost", "expected_updated_at": note["updated_at"]})
    assert stale.status_code == 409
    assert client.get(url).json()["entries"][0]["content"] == "edited"
    assert client.delete(one, params={"expected_updated_at": note["updated_at"]}).status_code == 409
    assert client.delete(one, params={"expected_updated_at": changed.json()["updated_at"]}).json()["deleted"] is True
    assert client.get(one).status_code == client.delete(one).status_code == 404


def test_api_batch_search_similar_and_summary(client, photo):
    entry = {"image_id": photo, "kind": "embedding", "source": "tower", "data": {"k": 1}, "embedding": [1, 2]}
    ids = client.post("/api/metadata/batch", json={"entries": [entry]}).json()["ids"]
    listed = client.get(f"/api/images/{photo}/metadata").json()["entries"][0]
    assert listed["data"] is None and listed["has_data"] and listed["embedding_dim"] == 2
    assert client.get(f"/api/metadata/{ids[0]}", params={"include_embedding": True}).json()["embedding"] == [1, 2]
    found = client.get("/api/metadata", params={"contains": '{"k": 1}', "include_data": True}).json()
    assert found["entries"][0]["data"] == {"k": 1} and found["has_more"] is False
    match = client.post("/api/metadata/similar", json={"embedding": [1, 2], "source": "tower"}).json()["matches"][0]
    assert match["image_id"] == photo and match["similarity"] == pytest.approx(1)
    assert client.get("/api/metadata/summary").json()["sets"][0]["embeddings"] == 1


def test_api_errors(client, photo):
    url = f"/api/images/{photo}/metadata"
    ok = {"kind": "llm_output", "source": "m", "content": "x"}
    assert client.get(f"/api/images/{MISSING}/metadata").status_code == 404
    assert client.put(f"/api/images/{MISSING}/metadata", json=ok).status_code == 404
    assert client.get("/api/images/99999999999/metadata").status_code == 422
    batch = client.post("/api/metadata/batch", json={"entries": [ok | {"image_id": photo}, ok | {"image_id": MISSING}]})
    assert batch.status_code == 404 and str(MISSING) in batch.json()["detail"] and _count() == 0
    for body in ({}, ok | {"kind": "A b"}, ok | {"typo": 1}, ok | {"embedding": [0]}, {"kind": "note", "source": "user"},
                 ok | {"expected_updated_at": "2026-01-01T00:00:00"}):
        assert client.put(url, json=body).status_code == 422, body
    nan = client.put(url, content='{"kind":"x","source":"m","data":{"a":NaN}}',
                     headers={"content-type": "application/json"})
    assert nan.status_code == 422
    for contains in ("{", "[1]", '"a"'):
        assert client.get("/api/metadata", params={"contains": contains}).status_code == 422
    entry = client.put(url, json=ok).json()
    assert client.patch(f"/api/metadata/{entry['id']}", json={}).status_code == 422
    assert client.patch(f"/api/metadata/{entry['id']}", json={"content": "y"}).json()["content"] == "y"


HALF_EMOJI = chr(92) + "ud83e"  # as raw JSON: half of a character, as in text that was cut


def _send(client, method: str, url: str, body: str):
    return client.request(method, url, content=body, headers={"content-type": "application/json"})


def test_api_cleans_text_cut_inside_an_emoji(client, photo):
    entry = '"kind": "llm_output", "source": "m", "content": "owl %s", "data": {"%s": ["%s"]}' % ((HALF_EMOJI,) * 3)
    put = _send(client, "PUT", f"/api/images/{photo}/metadata", "{%s}" % entry)
    assert put.status_code == 200 and put.json()["content"] == "owl ?" and put.json()["data"] == {"?": ["?"]}
    batch = _send(client, "POST", "/api/metadata/batch", '{"entries": [{"image_id": %d, %s}]}' % (photo, entry))
    assert batch.json() == {"ids": [put.json()["id"]]}
    patch = _send(client, "PATCH", f"/api/metadata/{put.json()['id']}", '{"content": "%s"}' % HALF_EMOJI)
    assert patch.json()["content"] == "?"
    similar = _send(client, "POST", "/api/metadata/similar", '{"source": "%s", "embedding": [1]}' % HALF_EMOJI)
    assert similar.status_code == 200 and similar.json() == {"matches": []}


@pytest.mark.parametrize("body", [
    '{"kind": "x", "data": {"a": NaN}}',  # source is missing, and the answer can't repeat NaN
    '{"kind": "x", "source": "m", "data": {"a": %s1%s}}' % ("[" * 900, "]" * 900),
    '{"kind": "x", "source": "m", "data": {"a": %s1%s}}' % ("[" * 5000, "]" * 5000),
    '{"kind": "%s", "source": "m", "content": "x"}' % HALF_EMOJI,
    '{"%s": 1}' % HALF_EMOJI, '["%s"]' % HALF_EMOJI, '"%s"' % HALF_EMOJI, "{", "",
])
def test_api_refuses_broken_bodies_without_a_server_error(client, photo, body):
    for method, url in (("PUT", f"/api/images/{photo}/metadata"), ("POST", "/api/metadata/batch"),
                        ("POST", "/api/metadata/similar"), ("PATCH", "/api/metadata/1")):
        status = _send(client, method, url, body).status_code
        assert status in (400, 404, 422) or (status == 200 and "[[[" in body), (method, url, status)


def _nested(levels):
    """A JSON object with this many levels of nesting."""
    return json.loads('{"a": ' + "[" * (levels - 1) + "1" + "]" * (levels - 1) + "}")


@pytest.mark.parametrize("field", ["data", "provenance"])
@pytest.mark.parametrize("levels", [store.MAX_JSON_DEPTH + 1, 150, 400])
def test_api_refuses_deep_json_before_it_is_stored(client, photo, field, levels):
    note = _note(photo, "before")
    deep = {field: _nested(levels)}
    new = {"kind": "deep", "source": "m", **deep}
    assert client.put(f"/api/images/{photo}/metadata", json=new).status_code == 422
    assert client.post("/api/metadata/batch", json={"entries": [{**new, "image_id": photo}]}).status_code == 422
    assert client.patch(f"/api/metadata/{note['id']}", json={
        "content": "after", "expected_updated_at": note["updated_at"].isoformat(), **deep}).status_code == 422
    assert [e["content"] for e in store.list_entries(photo)] == ["before"]


def test_api_reads_back_the_deepest_allowed_json(client, photo):
    deep = _nested(store.MAX_JSON_DEPTH)
    body = {"kind": "deep", "source": "m", "data": deep, "provenance": deep}
    put = client.put(f"/api/images/{photo}/metadata", json=body)
    assert put.status_code == 200
    batch = {"entries": [{**body, "image_id": photo, "version": "2"}]}
    assert client.post("/api/metadata/batch", json=batch).status_code == 200
    assert client.get(f"/api/metadata/{put.json()['id']}").json()["data"] == deep
    for url, params in ((f"/api/images/{photo}/metadata", {}), ("/api/metadata", {"kind": "deep"})):
        answer = client.get(url, params={**params, "include_data": True})
        assert answer.status_code == 200
        assert [e["data"] for e in answer.json()["entries"]] == [deep, deep]


@pytest.mark.parametrize("contains", ["[" * 5000, '{"a":' * 1500 + "1" + "}" * 1500, "NaN", '{"a": NaN}'])
def test_api_refuses_broken_filters(client, contains):
    assert client.get("/api/metadata", params={"contains": contains}).status_code == 422


def test_conflict_compares_the_exact_time(photo):
    note = _note(photo, "x")
    with pytest.raises(store.EntryConflict):
        store.update_entry(note["id"], {"content": "y"},
                           expected_updated_at=note["updated_at"] + timedelta(microseconds=1))
