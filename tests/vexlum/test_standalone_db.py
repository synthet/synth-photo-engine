"""Standalone database access: own read-only connection, no backend imports, no guessed credentials.

The live tests change nothing: every statement in them either reads or has to be refused.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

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
def test_live_postgres_refuses_writes_without_the_text_check(live, monkeypatch, statement):
    from modules.mcp import tool_support

    monkeypatch.setattr(tool_support, "is_mcp_read_only_sql", lambda _sql: True)
    with pytest.raises(psycopg2.errors.ReadOnlySqlTransaction):
        sql.run_query({"query": statement})


@pytest.mark.db
@pytest.mark.parametrize(
    "statement", ["SET TRANSACTION READ WRITE", "SELECT set_config('transaction_read_only', 'off', false)"]
)
def test_live_session_cannot_be_made_writable(live, statement):
    with pg_standalone.read_only_connection() as conn, conn.cursor() as cur:
        with pytest.raises(psycopg2.Error, match="read-write"):
            cur.execute(statement)


@pytest.mark.db
def test_live_schema_equals_the_backend_result(live):
    from modules.mcp.tools.data import get_db_schema

    for args in ({}, {"table_name_prefix": "IMA"}, {"table_name_prefix": "no_such_"}, {"max_tables": 1}):
        assert sql.run_schema(args) == get_db_schema(**args)
