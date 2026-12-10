"""Guard for the isolated WebUI launcher (af-1opom): refuses anything but the e2e database."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "scripts" / "maintenance" / "isolated_webui_guard.py"
LAUNCHER = ROOT / "scripts" / "maintenance" / "isolated_webui.sh"

spec = importlib.util.spec_from_file_location("isolated_webui_guard", GUARD)
assert spec is not None and spec.loader is not None
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

E2E = {"host": "db-e2e", "port": 5432, "dbname": "image_scoring_test"}
ENV = {"WEBUI_PORT": "7861", "WEBUI_LOCK_FILE": "/root/isolated-webui/webui.lock"}


def test_e2e_target_passes():
    assert guard.problems(E2E, ENV) == []


@pytest.mark.parametrize(
    "pg, env",
    [
        ({**E2E, "host": "db"}, ENV),  # the live server
        ({**E2E, "host": "127.0.0.1"}, ENV),
        ({**E2E, "dbname": "image_scoring"}, ENV),  # the live library
        ({"host": "db", "port": 5432, "dbname": "image_scoring"}, ENV),  # overrides lost
        (E2E, {**ENV, "WEBUI_PORT": "7860"}),
        (E2E, {**ENV, "WEBUI_PORT": ""}),
        (E2E, {**ENV, "WEBUI_LOCK_FILE": ""}),
        (E2E, {**ENV, "WEBUI_LOCK_FILE": "/app/webui.lock"}),
    ],
)
def test_anything_else_is_refused(pg, env):
    assert guard.problems(pg, env)


def test_main_refuses_the_live_database_before_the_app(monkeypatch, capsys):
    """gpu-shell's own environment (POSTGRES_HOST=db, POSTGRES_DB=image_scoring) exits 2."""
    from modules import db_postgres

    monkeypatch.setattr(db_postgres, "_pytest_active", lambda: False)
    monkeypatch.setenv("POSTGRES_HOST", "db")
    monkeypatch.setenv("POSTGRES_DB", "image_scoring")
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    assert guard.main() == 2
    assert "REFUSED" in capsys.readouterr().err


def test_main_accepts_the_e2e_database(monkeypatch):
    from modules import db_postgres

    monkeypatch.setattr(db_postgres, "_pytest_active", lambda: False)
    monkeypatch.setenv("POSTGRES_HOST", "db-e2e")
    monkeypatch.setenv("POSTGRES_DB", "image_scoring_test")
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    assert guard.main() == 0


def test_every_start_runs_the_guard_before_webui():
    """The only command that execs webui.py runs the guard first, under set -e."""
    text = LAUNCHER.read_text(encoding="utf-8")
    assert text.count("exec python webui.py") == 1
    body = text[text.index("start_container() {"):text.index("remove_container()")]
    assert body.index("set -e") < body.index("python $BASE/guard.py") < body.index("exec python webui.py")
    assert "-e POSTGRES_HOST=db-e2e" in body and "-e POSTGRES_DB=image_scoring_test" in body
    for cmd in ("start)", "restart)"):
        branch = text[text.index(cmd):]
        branch = branch[:branch.index(";;")]
        assert "start_container" in branch
