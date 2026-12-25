"""Standalone database access: own read-only connection, no backend imports, no guessed credentials.

The live tests change nothing: every statement in them either reads or has to be refused. Where a check has to look
for a second statement, that statement is harmless too.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from modules.mcp.actions.errors import McpActionError
from modules.vexlum import catalog, policy, service
from modules.vexlum.executors import pg_standalone, sql

psycopg2 = pytest.importorskip("psycopg2")

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = {"POSTGRES_DB": "some_db", "POSTGRES_USER": "reader", "POSTGRES_PASSWORD": "secret-pw"}


@pytest.fixture
def standalone(monkeypatch):
    monkeypatch.setenv("VEXLUM_STANDALONE", "1")
    for name in ("POSTGRES_HOST", "POSTGRES_PORT", *SETTINGS):
        monkeypatch.delenv(name, raising=False)
    catalog.clear_catalog_cache()
    yield monkeypatch
    catalog.clear_catalog_cache()


@pytest.fixture
def no_connection(monkeypatch):
    monkeypatch.setattr(psycopg2, "connect", lambda *a, **k: pytest.fail("a connection was opened"))


# --------------------------------------------------------------------------- settings


@pytest.mark.parametrize("missing", sorted(SETTINGS))
@pytest.mark.parametrize("value", [None, "", "  "])
def test_incomplete_settings_never_connect(standalone, no_connection, missing, value):
    for name, setting in SETTINGS.items():
        standalone.setenv(name, setting)
    if value is None:
        standalone.delenv(missing)
    else:
        standalone.setenv(missing, value)
    for action, args in (("db.query", {"query": "SELECT 1"}), ("db.schema", {})):
        out = service.execute(action, args)
        assert (out["status"], out["code"]) == ("error", "db_not_configured")
        assert out["details"]["missing"] == [missing]


def test_status_reports_an_unconfigured_database(standalone, no_connection):
    standalone.setenv("VEXLUM_API_URL", "http://127.0.0.1:9")
    db = service.execute("system.status")["data"]["db"]
    assert db["reachable"] is False
    assert "No database is configured" in db["error"]


def test_bad_port_is_a_settings_error(standalone, no_connection):
    for name, setting in {**SETTINGS, "POSTGRES_PORT": "54x"}.items():
        standalone.setenv(name, setting)
    assert service.execute("db.schema")["code"] == "db_not_configured"


def test_unreachable_database_does_not_show_the_password(standalone):
    for name, setting in {**SETTINGS, "POSTGRES_PORT": "9"}.items():
        standalone.setenv(name, setting)
    out = service.execute("db.query", {"query": "SELECT 1"})
    assert out["code"] == "db_unavailable"
    assert "127.0.0.1:9" in out["message"]
    assert SETTINGS["POSTGRES_PASSWORD"] not in json.dumps(out)


# --------------------------------------------------------------------------- db.execute


@pytest.mark.parametrize("elevated", [False, True])
@pytest.mark.parametrize("call", [{"dry_run": True}, {}, {"confirmed": True}])
def test_execute_is_refused_without_a_connection(standalone, no_connection, elevated, call):
    for name, setting in SETTINGS.items():
        standalone.setenv(name, setting)
    if elevated:
        standalone.setenv("VEXLUM_ALLOW_ELEVATED", "1")
    args = {"query": "UPDATE images SET rating = 1 WHERE id = 1"}
    if call.get("confirmed"):
        call = {**call, "confirm_token": policy.issue_token("db.execute", args)["confirm_token"]}
    out = service.execute("db.execute", args, **call)
    assert (out["status"], out["code"]) == ("error", "not_available_standalone")
    assert "VEXLUM_ALLOW_ELEVATED" not in json.dumps(out)


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("entry", [service.execute, service.dispatch_alias])
@pytest.mark.parametrize("action", ["tool.execute_sql", "tool.get_db_schema"])
def test_backend_actions_are_refused_without_a_connection(standalone, no_connection, action, entry, dry_run):
    out = entry(action, {"query": "SELECT 1"} if action == "tool.execute_sql" else {}, dry_run=dry_run)
    assert (out["status"], out["code"]) == ("error", "not_available_standalone")


def test_every_tool_action_is_refused(standalone, no_connection):
    tools = [a["action_id"] for a in catalog.get_catalog()["actions"] if a["source"] == "tool"]
    assert len(tools) > 50
    assert {service.execute(a)["code"] for a in tools} == {"not_available_standalone"}


def test_caller_sql_reaches_postgres_only_as_a_value(standalone, monkeypatch):
    from contextlib import contextmanager

    calls = []

    class Cursor:
        description = (("x",),)
        connection = SimpleNamespace(encoding="UTF8")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def mogrify(self, query, params):
            return (query % params).encode() if params else query.encode()

        def execute(self, statement, params=None):
            calls.append((statement, params))

        def fetchmany(self, _n):
            return []

    class Connection:
        def cursor(self):
            return Cursor()

    monkeypatch.setattr(pg_standalone, "read_only_connection", contextmanager(lambda: (yield Connection())))
    sql.run_query({"query": "SELECT marker_%s", "params": [7], "max_rows": 5})
    assert [params for _, params in calls if params] == [("SELECT marker_7",), (6,)]
    assert not any("marker" in statement for statement, _ in calls)


def test_executor_itself_refuses_too(standalone, no_connection):
    with pytest.raises(McpActionError, match="not available"):
        sql.run_execute({"query": "SELECT 1"}, dry_run=True)


# --------------------------------------------------------------------------- db.schema


@pytest.mark.parametrize("args", [{}, {"table_name_prefix": "IM"}, {"max_tables": 1}])
def test_schema_has_the_backend_shape(standalone, monkeypatch, args):
    from contextlib import contextmanager

    from modules.mcp.tools import data

    rows = [("images", "id", "integer", "NO"), ("images", "note", "text", "YES"), ("jobs", "id", "integer", "NO")]
    columns = ("table_name", "column_name", "data_type", "is_nullable")

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, *_a):
            pass

        def fetchall(self):
            return rows

    class Connection:
        def cursor(self):
            return Cursor()

    class Connector:
        def query(self, *_a):
            return [dict(zip(columns, row, strict=True)) for row in rows]

    monkeypatch.setattr(pg_standalone, "read_only_connection", contextmanager(lambda: (yield Connection())))
    monkeypatch.setattr(data.db, "get_connector", lambda: Connector())
    assert sql.run_schema(args) == data.get_db_schema(**args)


# --------------------------------------------------------------------------- imports


def test_queries_and_stdio_start_do_not_import_the_backend():
    code = """
import json, sys
import psycopg2

class Cursor:
    description = [("x",)]
    connection = type("C", (), {"encoding": "UTF8"})
    def mogrify(self, q, p): return q.encode()
    def execute(self, *a): pass
    def fetchmany(self, n): return [(1,)]
    def fetchall(self): return [("t", "c", "text", "YES")]
    def __enter__(self): return self
    def __exit__(self, *a): return False

class Conn:
    def set_session(self, **k): pass
    def cursor(self): return Cursor()
    def close(self): pass

psycopg2.connect = lambda **k: Conn()
from modules.vexlum import mcp_stdio, service, worker

results = [service.execute("db.query", {"query": "SELECT 1"})["status"], service.execute("db.schema")["status"]]
started = []
create = mcp_stdio.create_server
def fake_create(**k):
    server = create(**k)
    async def run(): started.append(True)
    server.run_stdio_async = run
    return server
mcp_stdio.create_server = fake_create
mcp_stdio.run_stdio()
worker._warm()
backend = [m for m in sys.modules if m.startswith(("modules.db", "modules.mcp_server", "modules.config", "migrations"))]
print(json.dumps({"results": results, "started": started, "backend": sorted(backend)}))
"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("VEXLUM_")}
    env.update(SETTINGS, VEXLUM_STANDALONE="1", PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
    )
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"results": ["success", "success"], "started": [True], "backend": []}


# --------------------------------------------------------------------------- live PostgreSQL (image_scoring_test)


@pytest.fixture
def test_db_settings():
    from modules.db_postgres import get_pg_config
    from modules.test_db_constants import POSTGRES_TEST_DB

    cfg = get_pg_config()
    assert cfg["dbname"] == POSTGRES_TEST_DB
    return cfg


@pytest.fixture
def live(test_db_settings, standalone):
    """Point standalone vexlum at the test database. The settings are read before ``standalone`` clears them."""
    cfg = test_db_settings
    for name, key in {"HOST": "host", "PORT": "port", "DB": "dbname", "USER": "user", "PASSWORD": "password"}.items():
        standalone.setenv(f"POSTGRES_{name}", str(cfg[key]))


@pytest.mark.db
def test_live_query_reads(live):
    out = service.execute("db.query", {"query": "SELECT %s::int AS id, current_database() AS db", "params": [7]})
    assert out["status"] == "success", out
    assert out["data"]["rows"] == [{"id": 7, "db": "image_scoring_test"}]


@pytest.mark.db
@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE vexlum_ro_probe (id integer)",
        "CREATE TABLE vexlum_ro_probe AS SELECT 1 AS id",
        "CREATE SEQUENCE vexlum_ro_probe",
    ],
)
def test_live_session_refuses_writes(live, statement):
    refused = pytest.raises(psycopg2.errors.ReadOnlySqlTransaction)
    with pg_standalone.read_only_connection() as conn, conn.cursor() as cur, refused:
        cur.execute(statement)


@pytest.mark.db
@pytest.mark.parametrize("text_check", [True, False])
@pytest.mark.parametrize(
    ("query", "params"),
    [
        ("SELECT '--'; COMMIT; SELECT 2", None),
        ("SELECT '/*'; COMMIT; SELECT '*/'", None),
        ("SELECT '%s'", ["; COMMIT; SELECT "]),
        ("/* /* */ SELECT */ COPY (SELECT 1) TO STDOUT", None),
        ("SELECT '$vexlum$'; COMMIT; SELECT 2", None),
        ("COMMIT", None),
        ("DO 'BEGIN COMMIT; END'", None),
        ("SET TRANSACTION READ WRITE", None),
        ("CREATE TABLE vexlum_ro_probe (id integer)", None),
    ],
)
def test_live_query_runs_one_reading_statement_only(live, monkeypatch, text_check, query, params):
    if not text_check:
        monkeypatch.setattr(sql, "_normalize", lambda text: text)
        monkeypatch.setattr("modules.mcp.tool_support.is_mcp_read_only_sql", lambda _sql: True)
    out = service.execute("db.query", {"query": query, "params": params or []})
    assert (out["status"], out["code"]) == ("error", "validation_error"), out
    if not text_check:
        assert "cannot open" in out["message"]


@pytest.mark.db
@pytest.mark.parametrize("tail", ["", " LIMIT 0"])
def test_live_changing_with_is_refused(live, tail):
    """A data-changing WITH is a single statement, so the read-only transaction has to stop it."""
    target = "pg_catalog.pg_description"
    query = f"WITH u AS (UPDATE {target} SET description = description WHERE false RETURNING 1) SELECT * FROM u{tail}"
    with pytest.raises(psycopg2.errors.ReadOnlySqlTransaction):
        sql.run_query({"query": query})


@pytest.mark.db
def test_live_values_that_look_like_sql_still_work(live):
    out = sql.run_query({"query": "SELECT %s::text AS a, 'x%%' AS b -- end", "params": ["; COMMIT -- é"]})
    assert out["rows"] == [{"a": "; COMMIT -- é", "b": "x%"}]
    assert sql.run_query({"query": "SELECT 'x%' AS b"})["rows"] == [{"b": "x%"}]
    out = sql.run_query({"query": "SELECT generate_series(1, 9) AS n", "max_rows": 2})
    assert (out["row_count"], out["truncated"]) == (2, True)
    assert sql.run_query({"query": "SELECT 1 AS n WHERE false"}) == {
        "columns": ["n"], "rows": [], "row_count": 0, "truncated": False,
    }


@pytest.mark.db
@pytest.mark.parametrize(
    "statement", ["SET TRANSACTION READ WRITE", "SELECT set_config('transaction_read_only', 'off', false)"]
)
def test_live_session_cannot_be_made_writable(live, statement):
    refused = pytest.raises(psycopg2.Error, match="read-write")
    with pg_standalone.read_only_connection() as conn, conn.cursor() as cur, refused:
        cur.execute(statement)


@pytest.mark.db
def test_live_schema_equals_the_backend_result(live):
    from modules.mcp.tools.data import get_db_schema

    for args in ({}, {"table_name_prefix": "IMA"}, {"table_name_prefix": "no_such_"}, {"max_tables": 1}):
        assert sql.run_schema(args) == get_db_schema(**args)
