"""Read-only PostgreSQL access for standalone vexlum, without the backend's database layer."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from modules.mcp.actions.errors import McpActionError, ValidationError

CONNECT_TIMEOUT_SECONDS = 5
_OPEN_CURSOR = """
DO $vexlum$
DECLARE c refcursor := 'vexlum_cur';
BEGIN
    OPEN c FOR EXECUTE current_setting('vexlum.query');
END
$vexlum$
"""
_REQUIRED = ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD")


class DatabaseNotConfiguredError(McpActionError):
    code = "db_not_configured"


class DatabaseUnavailableError(McpActionError):
    code = "db_unavailable"


class StandaloneUnavailableError(McpActionError):
    code = "not_available_standalone"


def refuse_execute() -> None:
    """``db.execute`` writes, and even its dry run runs the statement before it rolls back."""
    raise StandaloneUnavailableError(
        "db.execute is not available in standalone vexlum, dry run included. Its database connection is read-only. "
        "Use an api.* action, or run vexlum from the repository."
    )


def refuse_backend_action(action_id: str) -> None:
    """``tool.*`` actions run backend code, which reads its own config and falls back to default credentials."""
    raise StandaloneUnavailableError(
        f"{action_id} is not available in standalone vexlum, because it needs the backend code. "
        "Use an api.* action, or run vexlum from the repository."
    )


def connection_settings() -> dict[str, Any]:
    """Settings from the environment. Nothing is guessed except the local host and the standard port."""
    missing = [name for name in _REQUIRED if not (os.environ.get(name) or "").strip()]
    if missing:
        raise DatabaseNotConfiguredError(
            "No database is configured for standalone vexlum. Set " + ", ".join(missing) + ".",
            details={"missing": missing},
        )
    port = (os.environ.get("POSTGRES_PORT") or "5432").strip()
    if not port.isdigit():
        raise DatabaseNotConfiguredError("POSTGRES_PORT must be a number.", details={"invalid": ["POSTGRES_PORT"]})
    return {
        "host": (os.environ.get("POSTGRES_HOST") or "127.0.0.1").strip(),
        "port": int(port),
        "dbname": os.environ["POSTGRES_DB"].strip(),
        "user": os.environ["POSTGRES_USER"].strip(),
        "password": os.environ["POSTGRES_PASSWORD"],
    }


@contextmanager
def read_only_connection() -> Iterator[Any]:
    """One connection per call. PostgreSQL refuses writes on it, whatever the SQL text check let through."""
    import psycopg2

    settings = connection_settings()
    try:
        conn = psycopg2.connect(
            **settings,
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            application_name="vexlum-standalone",
            options="-c default_transaction_read_only=on",
            client_encoding="UTF8",
        )
    except (psycopg2.OperationalError, UnicodeDecodeError) as exc:  # localized messages may not be UTF-8
        raise DatabaseUnavailableError(
            f"PostgreSQL did not accept a connection at {settings['host']}:{settings['port']}.",
            details={"error": str(exc).strip() if isinstance(exc, psycopg2.Error) else type(exc).__name__},
        ) from exc
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            # After its first query, a read-only transaction can't be switched to read-write any more.
            cur.execute("SELECT 1")
        yield conn
    finally:
        conn.close()  # discards the transaction


def fetch_query(cur: Any, sql: str, params: tuple[Any, ...] | None, limit: int) -> None:
    """Run caller SQL and leave up to ``limit`` rows to read on ``cur``.

    The SQL reaches PostgreSQL only as a value, never as a command. PostgreSQL opens it as a cursor, which
    works for exactly one row-returning statement, so it can't end the read-only transaction.
    """
    import psycopg2

    text = cur.mogrify(sql, params)
    cur.execute("SELECT set_config('vexlum.query', %s, true)", (text.decode("utf-8"),))
    try:
        cur.execute(_OPEN_CURSOR)
    except psycopg2.errors.InvalidCursorDefinition as exc:
        raise ValidationError(f"db.query runs exactly one SELECT/WITH statement: {exc.diag.message_primary}") from exc
    cur.execute("FETCH FORWARD %s FROM vexlum_cur", (int(limit),))


def read_schema(
    table_name_prefix: str | None = None, max_tables: int = 200, max_column_rows: int = 8000
) -> dict[str, Any]:
    """Same result as the backend's ``get_db_schema`` (``modules/mcp/tools/data.py``)."""
    from modules.mcp import tool_support as ts

    prefix = (table_name_prefix or "").strip().lower()
    max_tables = max(1, min(int(max_tables), 500))
    max_column_rows = max(100, min(int(max_column_rows), 50_000))
    where, params = "table_schema = 'public'", []
    if prefix:
        where += " AND LOWER(table_name) LIKE LOWER(%s)"
        params.append(f"{prefix}%")
    with read_only_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns"
            f" WHERE {where} ORDER BY table_name, ordinal_position LIMIT %s",
            (*params, max_column_rows),
        )
        rows = cur.fetchall()

    tables: dict[str, list[dict[str, Any]]] = {}
    for table, column, data_type, is_nullable in rows:
        tables.setdefault(str(table), []).append(
            {"column": column, "data_type": data_type, "is_nullable": is_nullable}
        )
    names = sorted(tables)
    shown = {name: tables[name] for name in names[:max_tables]}
    return ts.sanitize_for_mcp(
        {
            "database_engine": "postgres",
            "table_count": len(shown),
            "tables": shown,
            "truncated_tables": len(names) > max_tables,
            "table_name_prefix": prefix or None,
        }
    )
