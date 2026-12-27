"""Custom metadata entries: rules that need no database (af-1bg5x)."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from fastapi import FastAPI

from modules import image_metadata as store
from modules.api import create_api_router, create_public_api_router
from modules.api.routers.image_metadata import create_image_metadata_router
from modules.db_postgres import POSTGRES_APP_TABLES
from modules.db_schema.metadata_entries import METADATA_ENTRIES_SCHEMA_SQL


def test_schema_is_the_same_in_migration_and_startup():
    migration = Path(__file__).resolve().parents[1] / "migrations/versions/0051_image_metadata_entries.py"
    assert METADATA_ENTRIES_SCHEMA_SQL in migration.read_text(encoding="utf-8")
    assert "image_metadata_entries" in POSTGRES_APP_TABLES


def test_handlers_run_in_the_thread_pool():
    assert not [r.path for r in create_image_metadata_router().routes if inspect.iscoroutinefunction(r.endpoint)]


def test_entries_are_not_on_the_public_api():
    app = FastAPI()
    app.include_router(create_api_router())
    private = [p for p in app.openapi()["paths"] if "/metadata" in p]
    assert "/api/metadata/{entry_id}" in private and "/api/images/{image_id}/metadata" in private
    public = FastAPI()
    public.include_router(create_public_api_router())
    assert not [p for p in public.openapi()["paths"] if "metadata" in p]


def test_other_database_engines_are_refused(monkeypatch):
    monkeypatch.setattr(store.config, "get_database_engine", lambda: "firebird")
    with pytest.raises(store.PostgresRequired):
        store.list_entries(1)
    assert store.move_entries(1, 2) == 0
