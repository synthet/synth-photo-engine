"""Standalone mode: the packaged catalog equals the full one and needs no repository or shared cache."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("yaml")

from modules.vexlum import catalog, service
from modules.vexlum.executors import rest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def inventory():
    spec = importlib.util.spec_from_file_location("mcp_inventory", ROOT / "scripts/generate_mcp_tool_inventory.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(spec.name, None)


@pytest.fixture(scope="module")
def built(inventory):
    return inventory.build_vexlum_catalog()


@pytest.fixture
def standalone(monkeypatch):
    monkeypatch.setenv("VEXLUM_STANDALONE", "1")
    catalog.clear_catalog_cache()
    yield
    catalog.clear_catalog_cache()


# --------------------------------------------------------------------------- in sync with the sources


def test_packaged_catalog_is_in_sync(inventory, built):
    """Fails when an action changed without `generate_mcp_tool_inventory.py --update-vexlum-catalog`."""
    assert inventory.cmd_check_vexlum_catalog(catalog.PACKAGED_CATALOG_PATH, built) == 0


@pytest.mark.parametrize("field,value", [("tier", "read"), ("input_schema", {"type": "object", "properties": {}})])
def test_sync_check_fails_after_a_change(inventory, built, tmp_path, capsys, field, value):
    stale = json.loads(json.dumps(built))
    next(a for a in stale["actions"] if a["action_id"] == "db.execute")[field] = value
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(stale), encoding="utf-8")
    assert inventory.cmd_check_vexlum_catalog(path, built) == 1
    assert "db.execute" in capsys.readouterr().out


def test_sync_check_fails_without_the_file(inventory, built, tmp_path):
    assert inventory.cmd_check_vexlum_catalog(tmp_path / "catalog.json", built) == 1


def test_generator_refuses_a_catalog_built_without_the_backend(inventory, monkeypatch):
    """A missing handler gives an empty input schema, which must never be shipped."""
    from modules import mcp_server

    monkeypatch.delattr(mcp_server, "prune_missing_files")
    with pytest.raises(RuntimeError, match="prune_missing_files"):
        inventory.build_vexlum_catalog()


# --------------------------------------------------------------------------- without the repository


def _run_outside_repository(tmp_path: Path, code: str, **env: str) -> dict:
    """Run ``code`` where only vexlum's own files exist; it must print one JSON object."""
    app = tmp_path / "app"
    skip = shutil.ignore_patterns("__pycache__")
    (app / "modules").mkdir(parents=True)
    shutil.copy(ROOT / "modules/__init__.py", app / "modules")
    shutil.copytree(ROOT / "modules/vexlum", app / "modules/vexlum", ignore=skip)
    shutil.copytree(ROOT / "modules/mcp", app / "modules/mcp", ignore=skip)
    full_env = {k: v for k, v in os.environ.items() if not k.startswith(("VEXLUM_", "IMGSCORE_", "PYTHONPATH"))}
    full_env.update(PYTHONPATH=str(app), PYTHONDONTWRITEBYTECODE="1", VEXLUM_STANDALONE="1", **env)
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=app, env=full_env, capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_catalog_without_the_repository_equals_the_full_one(built, tmp_path):
    cache = tmp_path / "cache"
    out = _run_outside_repository(
        tmp_path,
        "import json, sys\n"
        "from modules.vexlum import catalog, service\n"
        "found = service.search('why did scoring fail', limit=3)\n"
        "print(json.dumps({'actions': catalog.get_catalog()['actions'], 'hits': found['count'],\n"
        "  'resolved': service.resolve('get_error_summary')['action_id'],\n"
        "  'backend': [m for m in sys.modules if m in ('modules.mcp_server', 'modules.db', 'modules.config')]}))",
        VEXLUM_CACHE_DIR=str(cache),
    )
    assert out["actions"] == built["actions"]
    assert out["hits"] == 3
    assert out["resolved"] == "diagnostics.get_error_summary"
    assert out["backend"] == []
    assert not cache.exists()


def test_missing_packaged_catalog_is_a_clear_error(tmp_path):
    with pytest.raises(RuntimeError, match="missing or unreadable"):
        catalog.load_packaged_actions(tmp_path / "catalog.json")


# --------------------------------------------------------------------------- shared machine


def test_standalone_and_repository_caches_do_not_mix(tmp_path, monkeypatch):
    monkeypatch.setenv("VEXLUM_CACHE_DIR", str(tmp_path))
    catalog.clear_catalog_cache()
    catalog.get_catalog(refresh=True)
    (snapshot,) = tmp_path.glob("catalog-*.json")

    # Mark the repository's snapshot, so that reading it would show.
    data = json.loads(snapshot.read_text(encoding="utf-8"))
    data["actions"][0]["title"] = "from the repository cache"
    snapshot.write_text(json.dumps(data), encoding="utf-8")
    before = snapshot.read_bytes()

    monkeypatch.setenv("VEXLUM_STANDALONE", "1")
    catalog.clear_catalog_cache()
    alone = catalog.get_catalog(refresh=True)
    assert "from the repository cache" not in {a["title"] for a in alone["actions"]}
    assert [p.name for p in tmp_path.iterdir()] == [snapshot.name]
    assert snapshot.read_bytes() == before

    monkeypatch.delenv("VEXLUM_STANDALONE")
    repo = catalog.get_catalog()  # switching the mode reloads, without an explicit refresh
    assert repo["from_snapshot"] and repo["actions"][0]["title"] == "from the repository cache"
    catalog.clear_catalog_cache()


# --------------------------------------------------------------------------- other repository files


def test_standalone_ignores_the_repository_lock_and_config(standalone, tmp_path, monkeypatch):
    from modules import config

    (tmp_path / "webui.lock").write_text('{"port": 9999}', encoding="utf-8")
    monkeypatch.setattr(rest, "ROOT", tmp_path)
    monkeypatch.setattr(config, "get_config_value", lambda *a, **k: "key-from-config")
    for name in ("VEXLUM_API_URL", "IMGSCORE_WEBUI_MCP_SSE_URL", "API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert rest.api_base_url() == "http://127.0.0.1:7860"
    assert rest._api_key() is None

    monkeypatch.setenv("API_KEY", "key-from-env")
    assert rest._api_key() == "key-from-env"
    monkeypatch.delenv("API_KEY")
    monkeypatch.delenv("VEXLUM_STANDALONE")
    assert rest.api_base_url() == "http://127.0.0.1:9999"
    assert rest._api_key() == "key-from-config"


def test_standalone_search_does_not_rerank(standalone, monkeypatch):
    """The rerank sends the query to an outside service, which only the backend config can allow."""
    from modules.mcp.actions import search as legacy_search

    monkeypatch.setattr(legacy_search, "_rerank_enabled", lambda: pytest.fail("rerank was considered"))
    assert service.search("status")["results"]
