"""Run SQL from a caller so that PostgreSQL itself accepts only one reading statement.

A check of the SQL text can be tricked, for example with a comment marker inside a string. This module imports
nothing from the backend, because standalone vexlum uses it too.
"""

from __future__ import annotations

from typing import Any

_OPEN_CURSOR = """
DO $readonly$
DECLARE c refcursor := 'readonly_sql_cur';
BEGIN
    OPEN c FOR EXECUTE current_setting('readonly_sql.query');
END
$readonly$
"""


class NotOneReadingStatementError(ValueError):
    """The SQL is not exactly one statement that returns rows."""


def fetch_query(cur: Any, sql: str, params: tuple[Any, ...] | None = None, limit: int | None = None) -> None:
    """Run caller SQL read-only and leave its rows (at most ``limit``) to read on ``cur``.

    ``cur`` needs a psycopg2 connection that is not in autocommit mode. The caller ends the transaction with a
    rollback, which also closes the cursor.

    Three things protect the data. The SQL reaches PostgreSQL only as a value and is opened as a cursor, which works
    for exactly one row-returning statement, so it can't end the transaction. The transaction is read-only, which
    refuses single statements that write, such as ``INSERT ... RETURNING``. The rollback undoes the little that a
    read-only transaction lets through, such as ``EXPLAIN ANALYZE CREATE TABLE ... AS``.
    """
    import psycopg2

    text = cur.mogrify(sql, params)
    if isinstance(text, bytes):
        text = text.decode(psycopg2.extensions.encodings[cur.connection.encoding])
    cur.execute("SET TRANSACTION READ ONLY")
    # The first query also makes the read-only mode final for this transaction. Cursors are planned for a quick
    # first row by default; a fraction of 1 plans them like a normal query.
    cur.execute(
        "SELECT set_config('readonly_sql.query', %s, true), set_config('cursor_tuple_fraction', '1', true)", (text,)
    )
    try:
        cur.execute(_OPEN_CURSOR)
    except psycopg2.errors.InvalidCursorDefinition as exc:
        raise NotOneReadingStatementError(
            f"Only one SELECT/WITH statement is allowed: {exc.diag.message_primary}"
        ) from exc
    if limit is None:
        cur.execute("FETCH ALL FROM readonly_sql_cur")
    else:
        cur.execute("FETCH FORWARD %s FROM readonly_sql_cur", (int(limit),))
