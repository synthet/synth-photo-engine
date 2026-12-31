"""A failed COMMIT has to reach the caller of ``PGConnectionManager(commit=True)``.

A fake pool and a fake connection stand in for PostgreSQL, so no database is needed.
"""

from __future__ import annotations

import logging

import pytest

pytest.importorskip("psycopg2")

from psycopg2 import DatabaseError, InterfaceError, OperationalError

from modules import db_legacy, db_postgres, embedding_spaces


class _Cursor:
    rowcount = 1

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def execute(self, sql, params=None):
        pass

    def fetchone(self):
        return {"id": 1}


class _Connection:
    """Each commit takes the next entry of ``commit_errors``; None, or an empty list, means it works."""

    def __init__(self):
        self.commit_errors = []
        self.rollback_error = None
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, **_kwargs):
        return _Cursor()

    def commit(self):
        self.commits += 1
        error = self.commit_errors.pop(0) if self.commit_errors else None
        if error is not None:
            raise error

    def rollback(self):
        self.rollbacks += 1
        if self.rollback_error is not None:
            raise self.rollback_error


class _Pool:
    def __init__(self, conn):
        self.conn = conn
        self.taken = 0
        self.released = []

    def getconn(self):
        self.taken += 1
        return self.conn

    def putconn(self, conn):
        self.released.append(conn)


@pytest.fixture
def conn():
    return _Connection()


@pytest.fixture
def pool(conn, monkeypatch):
    fake = _Pool(conn)
    monkeypatch.setattr(db_postgres, "_pool", fake)
    monkeypatch.setattr(db_postgres, "register_vector", lambda _conn: None)
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    return fake


def _lost_connection():
    return OperationalError("server closed the connection unexpectedly")


def test_failed_commit_leaves_the_block_and_releases_the_connection(conn, pool):
    error = _lost_connection()
    conn.commit_errors = [error]

    with pytest.raises(OperationalError) as caught:
        with db_postgres.PGConnectionManager(commit=True):
            pass

    assert caught.value is error
    assert pool.released == [conn]


def test_failed_rollback_does_not_hide_the_failed_commit(conn, pool, caplog):
    error = _lost_connection()
    conn.commit_errors = [error]
    conn.rollback_error = InterfaceError("connection already closed")

    with caplog.at_level(logging.WARNING, logger=db_postgres.logger.name):
        with pytest.raises(OperationalError) as caught:
            with db_postgres.PGConnectionManager(commit=True):
                pass

    assert caught.value is error
    assert "rollback failed" in caplog.text
    assert pool.released == [conn]


@pytest.mark.parametrize("commit", [True, False])
def test_failed_rollback_does_not_hide_an_error_from_the_block(conn, pool, caplog, commit):
    conn.rollback_error = InterfaceError("connection already closed")
    error = ValueError("raised inside the block")

    with caplog.at_level(logging.WARNING, logger=db_postgres.logger.name):
        with pytest.raises(ValueError) as caught:
            with db_postgres.PGConnectionManager(commit=commit):
                raise error

    assert caught.value is error
    assert conn.commits == 0
    assert "rollback failed" in caplog.text
    assert pool.released == [conn]


def test_failed_rollback_after_a_read_is_only_logged(conn, pool, caplog):
    conn.rollback_error = InterfaceError("connection already closed")

    with caplog.at_level(logging.WARNING, logger=db_postgres.logger.name):
        with db_postgres.PGConnectionManager():
            pass

    assert "rollback failed" in caplog.text
    assert pool.released == [conn]


def test_successful_commit_does_not_roll_back(conn, pool):
    with db_postgres.PGConnectionManager(commit=True):
        pass

    assert (conn.commits, conn.rollbacks) == (1, 0)
    assert pool.released == [conn]


WRITERS = pytest.mark.parametrize("write", [db_postgres.execute_write, db_postgres.execute_write_returning])


@WRITERS
def test_writers_raise_and_do_not_repeat_a_commit_with_unknown_result(conn, pool, write):
    """After a lost connection the data may be stored or not, so a second try could write it twice."""
    conn.commit_errors = [_lost_connection()]

    with pytest.raises(OperationalError):
        write("UPDATE images SET rating = 1")

    assert conn.commits == 1
    assert pool.released == [conn]


@WRITERS
def test_writers_retry_a_deadlock_at_commit(conn, pool, write):
    """PostgreSQL has rolled the transaction back, so running it again is safe."""
    conn.commit_errors = [DatabaseError("deadlock detected"), None]

    assert write("UPDATE images SET rating = 1")

    assert conn.commits == 2
    assert pool.taken == len(pool.released) == 2


@pytest.mark.parametrize(("commit_fails", "stored"), [(False, 2), (True, 0)])
def test_embedding_batch_does_not_count_rows_of_a_failed_commit(conn, pool, monkeypatch, commit_fails, stored):
    space = embedding_spaces.CLIP_IMAGE_SPACE_CODE
    vector = [0.0] * embedding_spaces.CLIP_IMAGE_DIM
    monkeypatch.setattr(db_legacy, "_get_db_engine", lambda: "postgres")
    monkeypatch.setattr(embedding_spaces, "get_embedding_space_id", lambda _code: 1)
    if commit_fails:
        conn.commit_errors = [_lost_connection()]

    rows = [(1, vector, "test"), (2, vector, "test")]

    assert db_legacy.update_image_embeddings_batch_for_space(space, rows) == stored
    assert conn.commits == 1
    assert pool.released == [conn]
