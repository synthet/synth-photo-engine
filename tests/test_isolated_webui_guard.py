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


# --- GPU runner stays local unless --remote-gpu (af-8qoel) ---------------------------------

REMOTE = {
    "gpu_runner": {
        "enabled": True,
        "url": "http://peer-a:7870",
        "phases": {"scoring": "remote"},
        "fallback": {"enabled": True, "local_url": "http://peer-b:7870"},
    },
    "other": 1,
}


def test_gpu_runner_is_disabled_by_default():
    config, note = guard.local_gpu_config(REMOTE, remote_gpu=False)
    assert config["gpu_runner"]["enabled"] is False
    assert config["gpu_runner"]["url"] == "http://peer-a:7870"  # only the switch changes
    assert config["other"] == 1
    assert REMOTE["gpu_runner"]["enabled"] is True  # input not mutated
    assert "disabled" in note


def test_remote_gpu_keeps_the_config():
    config, note = guard.local_gpu_config(REMOTE, remote_gpu=True)
    assert config == REMOTE
    assert "--remote-gpu" in note


@pytest.mark.parametrize("cfg", [{}, {"gpu_runner": {"enabled": False}}, {"gpu_runner": None}])
def test_no_enabled_runner_is_left_alone(cfg):
    config, note = guard.local_gpu_config(cfg, remote_gpu=False)
    assert config == cfg
    assert note is None


def _e2e_env(monkeypatch):
    from modules import db_postgres

    monkeypatch.setattr(db_postgres, "_pytest_active", lambda: False)
    monkeypatch.setenv("POSTGRES_HOST", "db-e2e")
    monkeypatch.setenv("POSTGRES_DB", "image_scoring_test")
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)


def test_main_disables_the_runner_in_the_working_copy(monkeypatch, tmp_path, capsys):
    import json

    _e2e_env(monkeypatch)
    monkeypatch.delenv("ISOLATED_WEBUI_REMOTE_GPU", raising=False)
    (tmp_path / "config.json").write_text(json.dumps(REMOTE), encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert guard.main() == 0
    written = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert written["gpu_runner"]["enabled"] is False
    assert "gpu_runner disabled" in capsys.readouterr().out


def test_main_with_remote_gpu_leaves_the_file(monkeypatch, tmp_path, capsys):
    import json

    _e2e_env(monkeypatch)
    monkeypatch.setenv("ISOLATED_WEBUI_REMOTE_GPU", "1")
    (tmp_path / "config.json").write_text(json.dumps(REMOTE), encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert guard.main() == 0
    assert json.loads((tmp_path / "config.json").read_text(encoding="utf-8")) == REMOTE
    assert "--remote-gpu" in capsys.readouterr().out


def test_main_disables_a_runner_turned_on_in_environment_json(monkeypatch, tmp_path):
    import json

    from modules.config import _deep_merge_dict

    _e2e_env(monkeypatch)
    monkeypatch.delenv("ISOLATED_WEBUI_REMOTE_GPU", raising=False)
    (tmp_path / "config.json").write_text(json.dumps({"gpu_runner": {"enabled": False}}), encoding="utf-8")
    (tmp_path / "environment.json").write_text(json.dumps(REMOTE), encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert guard.main() == 0
    merged = _deep_merge_dict(
        json.loads((tmp_path / "config.json").read_text(encoding="utf-8")),
        json.loads((tmp_path / "environment.json").read_text(encoding="utf-8")),
    )
    assert merged["gpu_runner"]["enabled"] is False


def test_main_with_remote_gpu_leaves_both_files(monkeypatch, tmp_path):
    import json

    _e2e_env(monkeypatch)
    monkeypatch.setenv("ISOLATED_WEBUI_REMOTE_GPU", "1")
    (tmp_path / "config.json").write_text(json.dumps(REMOTE), encoding="utf-8")
    (tmp_path / "environment.json").write_text(json.dumps(REMOTE), encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert guard.main() == 0
    assert json.loads((tmp_path / "config.json").read_text(encoding="utf-8")) == REMOTE
    assert json.loads((tmp_path / "environment.json").read_text(encoding="utf-8")) == REMOTE


def test_refused_start_does_not_touch_the_config(monkeypatch, tmp_path):
    import json
    from modules import db_postgres

    monkeypatch.setattr(db_postgres, "_pytest_active", lambda: False)
    monkeypatch.setenv("POSTGRES_HOST", "db")
    monkeypatch.setenv("POSTGRES_DB", "image_scoring")
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    (tmp_path / "config.json").write_text(json.dumps(REMOTE), encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert guard.main() == 2
    assert json.loads((tmp_path / "config.json").read_text(encoding="utf-8")) == REMOTE


def test_launcher_passes_remote_gpu_and_restart_keeps_it():
    text = LAUNCHER.read_text(encoding="utf-8")
    body = text[text.index("start_container() {"):text.index("remove_container()")]
    assert "ISOLATED_WEBUI_REMOTE_GPU=" in body
    assert "isolated-webui.remote-gpu=" in body
    start = text[text.index("  start)"):]
    assert "--remote-gpu" in start[:start.index(";;")]
    restart = text[text.index("  restart)"):]
    assert "isolated-webui.remote-gpu" in restart[:restart.index(";;")]
