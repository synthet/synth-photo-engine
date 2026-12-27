"""The standalone package (packaging/synth-photo-engine-mcp): what it contains, and that it works without the repository.

The tests of the installed package need two variables, which the CI job ``vexlum-package`` sets:
``VEXLUM_PACKAGE_WHEEL`` (the built wheel) and ``VEXLUM_PACKAGE_COMMAND`` (``synth-photo-engine-mcp`` in an environment
that holds only that wheel).
"""

from __future__ import annotations

import ast
import asyncio
import json
import os
import subprocess
import threading
import tomllib
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NAME = "synth-photo-engine-mcp"
PACKAGE = ROOT / "packaging" / NAME
HEALTH = "api.health.health_check"

# Imported by packaged files only in repository mode. Standalone mode never reaches these imports.
REPOSITORY_ONLY = {
    "modules.config",
    "modules.db_postgres",
    "modules.engines.registry",
    "modules.mcp.actions.dispatch",
    "modules.mcp.actions.registry",
    "modules.mcp.actions.search",
    "modules.mcp.webui_client",
    "modules.mcp_server",
    "modules.vexlum.executors.python_handler",
    "modules.vexlum.providers.browser",
    "modules.vexlum.providers.db",
    "modules.vexlum.providers.local",
    "modules.vexlum.providers.rest",
    "modules.vexlum.providers.system",
    "modules.vexlum.providers.tools",
}


def _project() -> dict:
    return tomllib.loads((PACKAGE / "pyproject.toml").read_text(encoding="utf-8"))


def _packaged() -> dict[str, str]:
    return _project()["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]


def _module(target: str) -> str:
    return target.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def _is_module(name: str) -> bool:
    path = ROOT.joinpath(*name.split("."))
    return path.is_dir() or path.with_suffix(".py").is_file()


def _imports(source: str) -> set[str]:
    """Every ``modules`` module a file imports, also inside functions."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            children = {f"{node.module}.{alias.name}" for alias in node.names}
            modules = {name for name in children if name.startswith("modules.") and _is_module(name)}
            found |= modules or {node.module}
    return {name for name in found if name and name.split(".")[0] == "modules"}


# --------------------------------------------------------------------------- the file list


def test_packaged_files_keep_their_place():
    for source, target in _packaged().items():
        assert (PACKAGE / source).resolve().is_file(), source
        if target != "modules/vexlum/LICENSE":
            assert source == f"../../{target}"


def test_only_vexlum_and_its_helpers_are_packaged():
    others = {t for t in _packaged().values() if not t.startswith(("modules/vexlum/", "modules/mcp/"))}
    assert others == {
        "modules/__init__.py", "modules/config_rules.py", "modules/readonly_sql.py", "modules/redact_sensitive.py"
    }
    data = {t for t in _packaged().values() if not t.endswith(".py")}
    assert data == {"modules/vexlum/LICENSE", "modules/vexlum/data/catalog.json"}


def test_every_import_is_packaged_or_repository_only():
    packaged = {_module(t) for t in _packaged().values() if t.endswith(".py")}
    assert not packaged & REPOSITORY_ONLY
    imported = set()
    for source, target in _packaged().items():
        if target.endswith(".py"):
            imported |= _imports((PACKAGE / source).read_text(encoding="utf-8"))
    assert imported - packaged - REPOSITORY_ONLY == set()
    assert REPOSITORY_ONLY - imported == set()  # keeps the list above short


# --------------------------------------------------------------------------- the installed package


def _from_env(name: str) -> Path:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is not set (needs the built and installed package)")
    path = Path(value)
    assert path.is_file(), path
    return path


@pytest.fixture
def command() -> str:
    path = _from_env("VEXLUM_PACKAGE_COMMAND").absolute()
    assert ROOT not in path.parents, "the package must be installed outside the repository"
    return str(path)


@pytest.fixture
def app():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"from": "test app", "path": self.path}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def _env(home: Path, **extra: str) -> dict[str, str]:
    """Only what a program needs to start: no PYTHONPATH and no vexlum or database settings of this process."""
    keep = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "TEMP", "TMP")}
    return {**keep, "HOME": str(home), "USERPROFILE": str(home), **extra}


def test_wheel_contains_exactly_the_listed_files():
    names = set(zipfile.ZipFile(_from_env("VEXLUM_PACKAGE_WHEEL")).namelist())
    info = f"{NAME.replace('-', '_')}-{_project()['project']['version']}.dist-info/"
    metadata = {info + name for name in ("METADATA", "WHEEL", "entry_points.txt", "RECORD")}
    assert names == set(_packaged().values()) | metadata


def test_package_has_its_name_and_both_commands(command, tmp_path):
    assert _project()["project"]["name"] == NAME
    path = Path(command)
    assert path.stem == NAME
    for name in (NAME, "vexlum"):
        def run(*args: str, exe: str = str(path.with_name(name + path.suffix))) -> subprocess.CompletedProcess[str]:
            return subprocess.run([exe, *args], cwd=tmp_path, env=_env(tmp_path), capture_output=True, text=True,
                                  timeout=60, check=False)

        assert json.loads(run("--json", "resolve", "system.status").stdout)["action_id"] == "system.status"
        assert run("--help").stdout.startswith(f"usage: {name} ")
        wrong = run("exec", "system.status", "--args", "{")
        assert wrong.returncode == 2
        assert wrong.stderr.startswith(f"{name}: bad arguments: ")


def test_cli_runs_with_nothing_reachable(command, tmp_path):
    env = _env(tmp_path, VEXLUM_API_URL="http://reader:s3cret@127.0.0.1:9")
    run = subprocess.run(
        [command, "--json", "status"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60, check=True
    )
    data = json.loads(run.stdout)["data"]
    assert (data["mode"], data["api"]["reachable"], data["db"]["reachable"]) == ("standalone", False, False)
    assert "No database is configured" in data["db"]["error"]
    assert data["api"]["url"] == "http://127.0.0.1:9"
    assert not [s for s in ("reader", "s3cret") if s in run.stdout + run.stderr]


def test_local_actions_need_nothing_else(command, tmp_path):
    """Without an app, a database and VEXLUM_LOCAL_ROOTS: only the folder the program was started in is allowed."""
    start, programs = tmp_path / "start", tmp_path / "programs"
    rdf = 'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:xmp="http://ns.adobe.com/xap/1.0/"'
    files = {
        "a.jpg": "x",
        "a.xmp": f'<rdf:RDF {rdf}><rdf:Description xmp:Rating="4"/></rdf:RDF>',
        "config.json": '{"api_key": "s3cret"}',
        "a.log": "found password=s3cret",
        "../outside.log": "found",
    }
    start.mkdir()
    programs.mkdir()
    for name, content in files.items():
        (start / name).write_text(content, encoding="utf-8")
    answer = '[{"EXIF:Model": "Z8"}]'  # a stand-in for exiftool
    if os.name == "nt":
        (programs / "exiftool.bat").write_text(f"@echo {answer}\n", encoding="utf-8")
    else:
        (programs / "exiftool").write_text(f"#!/bin/sh\necho '{answer}'\n", encoding="utf-8")
        (programs / "exiftool").chmod(0o755)
    env = _env(tmp_path)
    env["PATH"] = os.pathsep.join([str(programs), env.get("PATH", "")])

    def run(op: str, **arguments: str) -> dict:
        args = [command, "--json", "exec", f"local.{op}", "--args", json.dumps(arguments)]
        done = subprocess.run(args, cwd=start, env=env, capture_output=True, text=True, timeout=60, check=False)
        assert "s3cret" not in done.stdout + done.stderr
        return json.loads(done.stdout)

    assert run("photo_metadata", path="a.jpg")["data"]["metadata"] == {"EXIF:Model": "Z8"}
    assert run("photo_sidecar", path="a.jpg")["data"]["properties"] == {"xmp:Rating": "4"}
    config = run("check_config_file", path="config.json")["data"]
    assert (config["ok"], config["settings_with_a_secret"]) == (True, ["api_key"])
    found = run("search_log_file", path="a.log", text="found")["data"]["matches"]
    assert found == [{"line": 1, "text": "found password=<redacted>"}]
    assert run("search_log_file", path="../outside.log", text="found")["code"] == "policy_rejected"


@pytest.mark.db
def test_stdio_server_answers_from_the_installed_package(command, app, tmp_path, test_db_settings):
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    db = {
        f"POSTGRES_{name}": str(test_db_settings[key])
        for name, key in {"HOST": "host", "PORT": "port", "DB": "dbname", "USER": "user", "PASSWORD": "password"}.items()
    }
    server = StdioServerParameters(
        command=command, args=["mcp"], cwd=tmp_path, env=_env(tmp_path, VEXLUM_API_URL=app, **db)
    )

    async def talk() -> dict[str, dict]:
        async with stdio_client(server) as (read, write), ClientSession(read, write) as session:
            started = await session.initialize()

            async def call(tool: str, **arguments) -> dict:
                result = await session.call_tool(tool, arguments)
                assert not result.isError, result
                return json.loads(result.content[0].text)

            query = {"query": "SELECT 6 * 7 AS answer, current_database() AS db"}
            return {
                "name": started.serverInfo.name,
                "status": await call("execute", action_id="system.status"),
                "search": await call("search", query="read-only sql query", limit=5),
                "resolve": await call("resolve", action_id=HEALTH),
                "api": await call("execute", action_id=HEALTH),
                "query": await call("execute", action_id="db.query", arguments=query),
                "tool": await call("execute", action_id="data.execute_sql", arguments=query),
            }

    out = asyncio.run(asyncio.wait_for(talk(), 90))
    assert out["name"] == NAME
    status = out["status"]["data"]
    assert status["server"] == NAME
    assert (status["mode"], status["api"]["reachable"], status["db"]["reachable"]) == ("standalone", True, True)
    found = {row["action_id"]: row["available"] for row in out["search"]["results"]}
    assert found["db.query"] is True
    assert (out["resolve"]["action_id"], out["resolve"]["available"]) == (HEALTH, True)
    assert "test app" in json.dumps(out["api"]["data"])
    assert out["query"]["data"]["rows"] == [{"answer": 42, "db": "image_scoring_test"}]
    assert (out["tool"]["status"], out["tool"]["code"]) == ("error", "not_available_standalone")
