"""PostgreSQL enforces one reading statement for db.query, execute_sql and read /api/db/query calls.

The live tests change no data: every statement either reads or has to be refused, and where a trick needs a second
statement, that statement is harmless. They use only the test database.
"""

from __future__ import annotations

import contextlib

import pytest

psycopg2 = pytest.importorskip("psycopg2")

from modules import db_legacy, db_postgres
from modules.mcp.tools import data
from modules.readonly_sql import NotOneReadingStatementError, fetch_query
from modules.vexlum.executors import sql as vexlum_sql

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
def test_database():
    from modules.test_db_constants import POSTGRES_TEST_DB

    with db_postgres.PGConnectionManager() as conn:
        assert conn.info.dbname == POSTGRES_TEST_DB


@pytest.fixture
def no_text_checks(monkeypatch):
    monkeypatch.setattr(vexlum_sql, "_normalize", lambda text: text)
    monkeypatch.setattr("modules.mcp.tool_support.is_mcp_read_only_sql", lambda _sql: True)
    monkeypatch.setattr("modules.mcp.tool_support.mcp_sql_single_statement", lambda _sql: (True, None))
    monkeypatch.setattr("modules.mcp.tool_support.strip_sql_comments_for_mcp", lambda text: text)
    monkeypatch.setattr(db_legacy, "validate_readonly_sql_for_api", lambda _sql: None)
    monkeypatch.setattr(db_legacy, "_count_placeholders_firebird_style", lambda text: text.count("?"))


def _vexlum(query, params=None):
    return vexlum_sql.run_query({"query": query.replace("?", "%s"), "params": params or []})["rows"]


def _mcp(query, params=None):
    out = data.execute_sql(query, params)
    if "error" in out:
        raise RuntimeError(out["error"])
    return out["rows"]


def _api(query, params=None):
    return db_legacy.execute_readonly_sql_for_api(query, params)


PATHS = pytest.mark.parametrize("run", [_vexlum, _mcp, _api])
NOT_ONE_READING_STATEMENT = [
    ("SELECT $$?$$", ["$$; COMMIT; SELECT $$"]),
    ("SELECT '--'; COMMIT; SELECT 2", None),
    ("SELECT '/*'; COMMIT; SELECT '*/'", None),
    ("/* /* */ SELECT */ COPY (SELECT 1) TO STDOUT", None),
    ("COMMIT", None),
    ("SET TRANSACTION READ WRITE", None),
]


@PATHS
@pytest.mark.parametrize(("query", "params"), NOT_ONE_READING_STATEMENT)
def test_refused_with_the_text_checks(run, query, params):
    if run is _mcp and query.startswith("SELECT '/*'"):
        assert run(query, params) == [{"?column?": " "}]  # execute_sql cuts the comment out, one SELECT is left
        return
    with pytest.raises(Exception):  # noqa: B017 - each path reports it in its own way
        run(query, params)


@PATHS
@pytest.mark.parametrize(("query", "params"), NOT_ONE_READING_STATEMENT)
def test_refused_by_postgres_alone(run, no_text_checks, query, params):
    with pytest.raises(Exception, match="cannot open"):
        run(query, params)


@PATHS
@pytest.mark.parametrize(
    "query",
    [
        "WITH u AS (UPDATE pg_catalog.pg_description SET description = '' WHERE false RETURNING 1) SELECT * FROM u",
        "UPDATE pg_catalog.pg_description SET description = '' WHERE false RETURNING 1",
        "SELECT lo_create(0)",
    ],
)
def test_single_statements_that_write_are_refused(run, no_text_checks, query):
    with pytest.raises(Exception, match="read-only transaction|forbidden pattern"):
        run(query)


@PATHS
def test_what_a_read_only_transaction_lets_through_is_rolled_back(run, no_text_checks):
    """PostgreSQL doesn't refuse this one. It leaves nothing, because the statement can't commit."""
    try:
        run("EXPLAIN ANALYZE CREATE TABLE readonly_probe AS SELECT 1 AS id")
    except RuntimeError as exc:
        assert "forbidden pattern" in str(exc)
    assert db_postgres.execute_select("SELECT to_regclass('readonly_probe') AS t") == [{"t": None}]


@PATHS
def test_the_next_user_gets_a_clean_connection(run, monkeypatch):
    """One pooled connection serves everything here, so leftovers would show."""
    with db_postgres.PGConnectionManager() as only:
        monkeypatch.setattr(db_postgres, "get_pg_connection", lambda: only)
        monkeypatch.setattr(db_postgres, "release_pg_connection", lambda _conn: None)
        for query, params in (NOT_ONE_READING_STATEMENT[0], ("SELECT no_such_column", None), ("SELECT 1 AS a", None)):
            with contextlib.suppress(Exception):
                run(query, params)
            assert only.info.transaction_status == psycopg2.extensions.TRANSACTION_STATUS_IDLE
            assert only.autocommit is False
            with db_postgres.PGConnectionManager() as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT current_setting('transaction_read_only'), current_setting('cursor_tuple_fraction'),"
                    " coalesce(current_setting('readonly_sql.query', true), ''), (SELECT count(*) FROM pg_cursors)"
                )
                assert cur.fetchone() == ("off", "0.1", "", 0)


@PATHS
@pytest.mark.parametrize(
    ("query", "params", "rows"),
    [
        ("SELECT 1 AS a, 'x' AS b", None, [{"a": 1, "b": "x"}]),
        ("SELECT CAST(? AS text) AS a", ["; COMMIT -- é"], [{"a": "; COMMIT -- é"}]),
        ("WITH t AS (SELECT 5 AS n) SELECT n FROM t WHERE n = ?", [5], [{"n": 5}]),
        ("SELECT 1 AS a WHERE 1 = 2", None, []),
    ],
)
def test_valid_queries_still_work(run, query, params, rows):
    assert run(query, params) == rows


def test_execute_sql_still_counts_all_rows():
    out = data.execute_sql("SELECT generate_series(1, 150) AS n")
    assert (out["columns"], out["row_count"], len(out["rows"]), out["truncated"]) == (["n"], 150, 100, True)


def test_api_still_limits_rows():
    query = "SELECT generate_series(1, 50) AS n"
    assert len(db_legacy.execute_readonly_sql_for_api(query, max_rows=7)) == 7


def test_same_values_as_a_plain_select():
    query = "SELECT 1.5::numeric AS a, now()::date AS b, ARRAY[1,2] AS c, '{\"k\": 1}'::jsonb AS d, NULL AS e, true AS f"
    assert db_postgres.execute_readonly_select(query) == db_postgres.execute_select(query)


def test_error_is_a_value_error_for_the_api():
    refused = pytest.raises(NotOneReadingStatementError)
    with db_postgres.PGConnectionManager() as conn, conn.cursor() as cur, refused:
        fetch_query(cur, "SELECT 1; SELECT 2")
    assert issubclass(NotOneReadingStatementError, ValueError)  # the route answers 400 for it
