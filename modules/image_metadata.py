"""Custom metadata of a photo: LLM output, experimental model output, vectors, notes, EXIF/XMP dumps.

One row of ``image_metadata_entries`` per photo, kind, source, name and version. Saving the same key again
replaces the entry; a new version is stored beside it. Entries with source ``user`` are the owner's own text:
they are never replaced without the ``updated_at`` that the caller read before, and never in a batch.

PostgreSQL only.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

import numpy as np
import psycopg2
import psycopg2.extras

from modules import config, db_postgres

USER_SOURCE = "user"
MAX_JSON_BYTES = 1_000_000
MAX_CONTENT_CHARS = 100_000
# Deeper JSON can be stored, but the API can't put it into a response any more.
MAX_JSON_DEPTH = 64
MAX_VECTOR_DIM = 16_000
MAX_BATCH = 500
SEARCH_CONTENT_CHARS = 1_000
SEARCH_TIMEOUT = "30s"

_KIND_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_KEY = ("image_id", "kind", "source", "name", "version")
_KEY_MATCH = " AND ".join(f"{column} = %({column})s" for column in _KEY)
_VALUES = "content = %(content)s, data = %(data)s::jsonb, provenance = %(provenance)s::jsonb, embedding = %(embedding)s::vector"
_INSERT = """
    INSERT INTO image_metadata_entries (image_id, kind, source, name, version, content, data, provenance, embedding)
    VALUES (%(image_id)s, %(kind)s, %(source)s, %(name)s, %(version)s, %(content)s, %(data)s::jsonb,
            %(provenance)s::jsonb, %(embedding)s::vector)
    ON CONFLICT (image_id, kind, source, name, version)
"""


class EntryNotFound(LookupError):
    """The photo or the entry doesn't exist."""


class EntryConflict(RuntimeError):
    """The entry exists already, or changed since the caller read it."""


class SearchTimeout(RuntimeError):
    """The search took too long."""


class PostgresRequired(RuntimeError):
    """The configured database engine isn't PostgreSQL."""


def _require_postgres() -> None:
    if config.get_database_engine() != "postgres":
        raise PostgresRequired("Custom metadata needs PostgreSQL (database.engine=postgres).")


# --- Input checks -------------------------------------------------------------------------------------------


def _clean_text(value: str) -> str:
    """PostgreSQL can't store NUL characters or half surrogate pairs."""
    return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def clean_json(value: Any, max_depth: int | None = None) -> Any:
    """The same value with every string in it cleaned. Raises ``ValueError`` when it is nested too deeply."""

    def clean(item: Any, depth: int = 1) -> Any:
        if isinstance(item, str):
            return _clean_text(item)
        if not isinstance(item, (dict, list, tuple)):
            return item
        if max_depth is not None and depth > max_depth:
            raise ValueError(f"it is nested more than {max_depth} levels deep")
        if isinstance(item, dict):
            return {_clean_text(str(k)): clean(v, depth + 1) for k, v in item.items()}
        return [clean(v, depth + 1) for v in item]

    try:
        return clean(value)
    except RecursionError:
        raise ValueError("the JSON is nested too deeply") from None


def _json_object(value: Any, field: str) -> str:
    if value is None:
        return "{}"
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be a JSON object")
    try:
        text = json.dumps(clean_json(value, MAX_JSON_DEPTH), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, RecursionError) as e:
        raise ValueError(f"{field} isn't valid JSON: {e}") from None
    if len(text.encode("utf-8")) > MAX_JSON_BYTES:
        raise ValueError(f"{field} is larger than {MAX_JSON_BYTES} bytes")
    return text


def _content(value: str | None) -> str | None:
    if value is None:
        return None
    text = _clean_text(value)
    if len(text) > MAX_CONTENT_CHARS:
        raise ValueError(f"content is longer than {MAX_CONTENT_CHARS} characters")
    return text


def _vector(value: Any) -> str | None:
    """pgvector literal. Refuses vectors for which the cosine distance isn't defined."""
    if value is None:
        return None
    try:
        with np.errstate(over="ignore", under="ignore"):
            vector = np.asarray(value, dtype=np.float32)
            norm = float(np.dot(vector, vector)) if vector.ndim == 1 else 0.0
    except (TypeError, ValueError, OverflowError):
        raise ValueError("embedding must be a list of numbers") from None
    if vector.ndim != 1 or not 1 <= vector.size <= MAX_VECTOR_DIM:
        raise ValueError(f"embedding must be a list of 1 to {MAX_VECTOR_DIM} numbers")
    if not np.isfinite(vector).all() or not np.isfinite(norm) or norm == 0.0:
        raise ValueError("embedding must hold finite numbers and must not be all zero")
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"


def _key_part(value: str | None, field: str, limit: int, required: bool = False) -> str:
    text = _clean_text(str(value or "")).strip()
    if required and not text:
        raise ValueError(f"{field} is required")
    if len(text) > limit:
        raise ValueError(f"{field} is longer than {limit} characters")
    return text


def _row(
    image_id: int, kind: str, source: str, name: str = "", version: str = "", content: str | None = None,
    data: dict | None = None, provenance: dict | None = None, embedding: Any = None,
) -> dict[str, Any]:
    kind = str(kind or "").strip()
    if not _KIND_RE.fullmatch(kind):
        raise ValueError("kind must be 1 to 64 lowercase letters, digits or underscores, starting with a letter")
    source = _key_part(source, "source", 128, required=True)
    if source.lower() == USER_SOURCE:
        source = USER_SOURCE
    name = _key_part(name, "name", 128)
    if kind == "note" and not name:
        name = uuid.uuid4().hex
    row = {
        "image_id": int(image_id), "kind": kind, "source": source, "name": name,
        "version": _key_part(version, "version", 64), "content": _content(content),
        "data": _json_object(data, "data"), "provenance": _json_object(provenance, "provenance"),
        "embedding": _vector(embedding),
    }
    if not row["content"] and row["embedding"] is None and row["data"] == "{}":
        raise ValueError("an entry needs content, data or an embedding")
    return row


# --- Database -----------------------------------------------------------------------------------------------


def _transaction(fn: Callable[[Any], Any], op_name: str) -> Any:
    """Run ``fn(cursor)`` in one transaction. Commits here, because the manager hides a failed commit."""
    _require_postgres()

    def run() -> Any:
        with db_postgres.PGConnectionManager() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                result = fn(cur)
            conn.commit()
            return result

    try:
        return db_postgres.run_with_deadlock_retry(run, op_name=op_name)
    except psycopg2.errors.ForeignKeyViolation:
        raise EntryNotFound("photo not found") from None


def _columns(*, data: bool, embedding: bool = False, short_content: bool = False) -> str:
    content = f"left(e.content, {SEARCH_CONTENT_CHARS})" if short_content else "e.content"
    columns = (
        f"e.id, e.image_id, e.kind, e.source, e.name, e.version, {content} AS content, "
        "coalesce(char_length(e.content), 0) AS content_length, e.data <> '{}'::jsonb AS has_data, "
        "vector_dims(e.embedding) AS embedding_dim, e.created_at, e.updated_at"
    )
    if data:
        columns += ", e.data, e.provenance"
    if embedding:
        columns += ", e.embedding::text AS embedding"
    return columns


def _get(cur: Any, entry_id: int, *, embedding: bool = False) -> dict[str, Any]:
    cur.execute(
        f"SELECT {_columns(data=True, embedding=embedding)} FROM image_metadata_entries e WHERE e.id = %s",
        (int(entry_id),),
    )
    row = cur.fetchone()
    if row is None:
        raise EntryNotFound("entry not found")
    entry = dict(row)
    if entry.get("embedding"):
        entry["embedding"] = json.loads(entry["embedding"])
    return entry


def upsert_entry(
    image_id: int, kind: str, source: str, *, name: str = "", version: str = "", content: str | None = None,
    data: dict | None = None, provenance: dict | None = None, embedding: Any = None,
    expected_updated_at: datetime | None = None,
) -> dict[str, Any]:
    """Create the entry with this key, or replace it completely.

    With ``expected_updated_at`` it only replaces an entry that still has this time. A ``user`` entry that
    exists needs it; without it, ``EntryConflict`` is raised. A note without a name gets a unique name.
    """
    row = _row(image_id, kind, source, name, version, content, data, provenance, embedding)

    def save(cur: Any) -> dict[str, Any]:
        if expected_updated_at is not None:
            cur.execute(
                f"UPDATE image_metadata_entries SET {_VALUES}, updated_at = clock_timestamp() "
                f"WHERE {_KEY_MATCH} AND updated_at = %(expected)s RETURNING id",
                {**row, "expected": expected_updated_at},
            )
        elif row["source"] == USER_SOURCE:
            cur.execute(_INSERT + "DO NOTHING RETURNING id", row)
        else:
            cur.execute(_INSERT + f"DO UPDATE SET {_VALUES}, updated_at = clock_timestamp() RETURNING id", row)
        saved = cur.fetchone()
        if saved is None:
            raise EntryConflict("the entry exists already, or it was changed or deleted since it was read")
        return _get(cur, saved["id"])

    return _transaction(save, "image metadata upsert")


def upsert_entries(entries: Iterable[dict[str, Any]]) -> list[int]:
    """Create or replace up to ``MAX_BATCH`` entries, all or nothing. Returns their ids in the given order.

    Each entry has the arguments of :func:`upsert_entry` except ``expected_updated_at``.
    """
    rows = []
    for index, entry in enumerate(entries):
        if index >= MAX_BATCH:
            raise ValueError(f"at most {MAX_BATCH} entries at once")
        try:
            row = _row(**entry)
        except (TypeError, ValueError) as e:
            raise ValueError(f"entry {index}: {e}") from None
        if row["source"] == USER_SOURCE:
            raise ValueError(f"entry {index}: entries with source '{USER_SOURCE}' can't be saved in a batch")
        rows.append(row)
    keys = [tuple(row[column] for column in _KEY) for row in rows]
    if len(set(keys)) != len(keys):
        raise ValueError("two entries of the batch have the same key")
    if not rows:
        return []

    def save(cur: Any) -> list[int]:
        cur.execute("SELECT id FROM images WHERE id = ANY(%s)", ([row["image_id"] for row in rows],))
        missing = sorted({row["image_id"] for row in rows} - {r["id"] for r in cur.fetchall()})
        if missing:
            raise EntryNotFound(f"photos not found: {', '.join(map(str, missing[:10]))}")
        ids: dict[tuple, int] = {}
        for key, row in sorted(zip(keys, rows, strict=True), key=lambda pair: pair[0]):  # same lock order everywhere
            cur.execute(_INSERT + f"DO UPDATE SET {_VALUES}, updated_at = clock_timestamp() RETURNING id", row)
            ids[key] = cur.fetchone()["id"]
        return [ids[key] for key in keys]

    return _transaction(save, "image metadata batch")


def get_entry(entry_id: int, *, include_embedding: bool = False) -> dict[str, Any]:
    return _transaction(lambda cur: _get(cur, entry_id, embedding=include_embedding), "image metadata get")


def list_entries(
    image_id: int, *, kind: str | None = None, source: str | None = None, include_data: bool = False,
) -> list[dict[str, Any]]:
    """Entries of one photo, newest first within a kind."""

    def read(cur: Any) -> list[dict[str, Any]]:
        cur.execute("SELECT 1 FROM images WHERE id = %s", (int(image_id),))
        if cur.fetchone() is None:
            raise EntryNotFound("photo not found")
        cur.execute(
            f"SELECT {_columns(data=include_data)} FROM image_metadata_entries e WHERE e.image_id = %(image_id)s "
            "AND (%(kind)s::text IS NULL OR e.kind = %(kind)s) AND (%(source)s::text IS NULL OR e.source = %(source)s) "
            "ORDER BY e.kind, e.updated_at DESC, e.id DESC",
            {"image_id": int(image_id), "kind": kind, "source": source},
        )
        return [dict(r) for r in cur.fetchall()]

    return _transaction(read, "image metadata list")


def update_entry(
    entry_id: int, changes: dict[str, Any], *, expected_updated_at: datetime | None = None,
) -> dict[str, Any]:
    """Change ``content``, ``data`` or ``provenance``. JSON fields are replaced, not merged."""
    checks = {
        "content": _content,
        "data": lambda value: _json_object(value, "data"),
        "provenance": lambda value: _json_object(value, "provenance"),
    }
    if not changes or not set(changes) <= set(checks):
        raise ValueError("give content, data or provenance to change")
    values = {field: checks[field](value) for field, value in changes.items()}
    assignments = ", ".join(f"{f} = %({f})s" + ("" if f == "content" else "::jsonb") for f in values)

    def save(cur: Any) -> dict[str, Any]:
        _lock_unchanged(cur, entry_id, expected_updated_at, required_for_user=True)
        cur.execute(
            f"UPDATE image_metadata_entries SET {assignments}, updated_at = clock_timestamp() WHERE id = %(id)s",
            {**values, "id": int(entry_id)},
        )
        return _get(cur, entry_id)

    return _transaction(save, "image metadata update")


def delete_entry(entry_id: int, *, expected_updated_at: datetime | None = None) -> None:
    def remove(cur: Any) -> None:
        _lock_unchanged(cur, entry_id, expected_updated_at)
        cur.execute("DELETE FROM image_metadata_entries WHERE id = %s", (int(entry_id),))

    _transaction(remove, "image metadata delete")


def _lock_unchanged(cur: Any, entry_id: int, expected: datetime | None, *, required_for_user: bool = False) -> None:
    cur.execute("SELECT source, updated_at FROM image_metadata_entries WHERE id = %s FOR UPDATE", (int(entry_id),))
    row = cur.fetchone()
    if row is None:
        raise EntryNotFound("entry not found")
    if expected is None:
        if required_for_user and row["source"] == USER_SOURCE:
            raise EntryConflict("changing a user entry needs expected_updated_at")
    elif row["updated_at"] != expected:
        raise EntryConflict("the entry was changed since it was read")


def _limited(fn: Callable[[Any], Any], op_name: str) -> Any:
    def run(cur: Any) -> Any:
        cur.execute(f"SET LOCAL statement_timeout = '{SEARCH_TIMEOUT}'")
        return fn(cur)

    try:
        return _transaction(run, op_name)
    except psycopg2.errors.QueryCanceled:
        raise SearchTimeout("the search took too long; narrow it by kind, source or version") from None


def search(
    *, kind: str | None = None, source: str | None = None, name: str | None = None, version: str | None = None,
    text: str | None = None, contains: dict | None = None, include_data: bool = False, limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], bool]:
    """Entries of all photos, newest first, and whether there are more. ``content`` is shortened."""
    where, params = ["TRUE"], {"limit": int(limit) + 1, "offset": int(offset)}
    for column, value in (("kind", kind), ("source", source), ("name", name), ("version", version)):
        if value is not None:
            where.append(f"e.{column} = %({column})s")
            params[column] = _clean_text(value)
    if text:
        where.append("e.content ILIKE %(text)s")
        params["text"] = "%" + re.sub(r"([\\%_])", r"\\\1", _clean_text(text)) + "%"
    if contains is not None:
        where.append("e.data @> %(contains)s::jsonb")
        params["contains"] = _json_object(contains, "contains")

    def read(cur: Any) -> list[dict[str, Any]]:
        cur.execute(
            f"SELECT {_columns(data=include_data, short_content=True)}, i.file_path "
            "FROM image_metadata_entries e JOIN images i ON i.id = e.image_id "
            f"WHERE {' AND '.join(where)} ORDER BY e.id DESC LIMIT %(limit)s OFFSET %(offset)s",
            params,
        )
        return [dict(r) for r in cur.fetchall()]

    rows = _limited(read, "image metadata search")
    return rows[: int(limit)], len(rows) > int(limit)


def summary() -> list[dict[str, Any]]:
    """Kinds, sources and versions that exist, with counts. ``names`` holds up to 20 names, none for user entries."""

    def read(cur: Any) -> list[dict[str, Any]]:
        cur.execute(
            """
            SELECT kind, source, version, count(*) AS entries, count(DISTINCT image_id) AS photos,
                   count(embedding) AS embeddings, max(updated_at) AS updated_at,
                   CASE WHEN source = %s THEN ARRAY[]::text[] ELSE (array_agg(DISTINCT name))[1:20] END AS names
            FROM image_metadata_entries GROUP BY kind, source, version ORDER BY kind, source, version
            """,
            (USER_SOURCE,),
        )
        return [dict(r) for r in cur.fetchall()]

    return _limited(read, "image metadata summary")


def similar(
    *, entry_id: int | None = None, embedding: Any = None, kind: str = "embedding", source: str | None = None,
    name: str = "", version: str = "", limit: int = 20,
) -> list[dict[str, Any]]:
    """Photos with the nearest vectors by cosine similarity, within one kind, source, name and version.

    Give ``entry_id``, whose own set is searched and whose photo is left out, or ``embedding`` with ``source``.
    The search is exact; vectors of another size in the same set are skipped.
    """
    if (entry_id is None) == (embedding is None):
        raise ValueError("give either entry_id or embedding")
    if embedding is not None and not source:
        raise ValueError("source is required with embedding")
    literal = _vector(embedding)

    def read(cur: Any) -> list[dict[str, Any]]:
        params = {"kind": kind, "source": source, "name": name, "version": version, "image_id": None}
        vector = literal
        if entry_id is not None:
            cur.execute(
                "SELECT image_id, kind, source, name, version, embedding::text AS embedding "
                "FROM image_metadata_entries WHERE id = %s",
                (int(entry_id),),
            )
            row = cur.fetchone()
            if row is None:
                raise EntryNotFound("entry not found")
            if row["embedding"] is None:
                raise ValueError("this entry has no embedding")
            vector = row["embedding"]
            params = {column: row[column] for column in _KEY}
        cur.execute(
            """
            SELECT e.id AS entry_id, e.image_id, i.file_path, 1 - (e.embedding <=> %(vector)s::vector) AS similarity
            FROM image_metadata_entries e JOIN images i ON i.id = e.image_id
            WHERE e.kind = %(kind)s AND e.source = %(source)s AND e.name = %(name)s AND e.version = %(version)s
              AND vector_dims(e.embedding) = vector_dims(%(vector)s::vector)
              AND (%(image_id)s::int IS NULL OR e.image_id <> %(image_id)s)
            ORDER BY e.embedding <=> %(vector)s::vector, e.id LIMIT %(limit)s
            """,
            {**params, "vector": vector, "limit": int(limit)},
        )
        return [dict(r) for r in cur.fetchall()]

    return _limited(read, "image metadata similar")


def move_entries(from_image_id: int, to_image_id: int) -> int:
    """Move all entries to another row of the same photo, before the first row is deleted.

    When both rows have an entry with the same key, user entries are both kept and the moved one gets a new
    name; of all others the newer one stays. Returns the number of moved entries.
    """
    if config.get_database_engine() != "postgres" or int(from_image_id) == int(to_image_id):
        return 0
    params = {"old": int(from_image_id), "new": int(to_image_id), "user": USER_SOURCE}
    same_key = "a.kind = b.kind AND a.source = b.source AND a.name = b.name AND a.version = b.version"

    def move(cur: Any) -> int:
        cur.execute("SELECT id FROM images WHERE id IN (%(old)s, %(new)s) ORDER BY id FOR UPDATE", params)
        cur.execute(
            "UPDATE image_metadata_entries a SET name = ltrim(left(a.name, 91) || '-' || gen_random_uuid(), '-') "
            f"FROM image_metadata_entries b WHERE a.image_id = %(old)s AND b.image_id = %(new)s AND {same_key} "
            "AND a.source = %(user)s",
            params,
        )
        for keep, drop in (("old", "new"), ("new", "old")):  # the second round drops what is left, equal times too
            newer = "AND b.updated_at > a.updated_at" if drop == "new" else ""
            cur.execute(
                f"DELETE FROM image_metadata_entries a USING image_metadata_entries b "
                f"WHERE a.image_id = %({drop})s AND b.image_id = %({keep})s AND {same_key} {newer}",
                params,
            )
        cur.execute("UPDATE image_metadata_entries SET image_id = %(new)s WHERE image_id = %(old)s", params)
        return cur.rowcount

    return _transaction(move, "image metadata move")
