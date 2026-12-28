"""Standalone vexlum says what it can reach, and stays fast when it can reach nothing."""

from __future__ import annotations

import base64
import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from modules.vexlum import availability, catalog, policy, service
from modules.vexlum.executors import pg_standalone

SETTINGS = {"POSTGRES_DB": "some_db", "POSTGRES_USER": "reader", "POSTGRES_PASSWORD": "secret-pw"}
CLOSED = "http://127.0.0.1:9"
HEALTH = "api.health.health_check"


@pytest.fixture
def standalone(monkeypatch):
    monkeypatch.setenv("VEXLUM_STANDALONE", "1")
    monkeypatch.setenv("VEXLUM_API_URL", CLOSED)
    for name in ("POSTGRES_HOST", "POSTGRES_PORT", *SETTINGS):
        monkeypatch.delenv(name, raising=False)
    catalog.clear_catalog_cache()
    availability.clear()
    yield monkeypatch
    catalog.clear_catalog_cache()
    availability.clear()


@pytest.fixture
def app():
    """A local HTTP server that stands in for the app. ``app.answer`` is the health status."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            server.requests.append(self.path)
            server.authorization = self.headers.get("Authorization")
            self.send_response(server.answer)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.answer, server.requests, server.authorization = 200, [], None
    server.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def _database(monkeypatch, on):
    @contextmanager
    def connection():
        if not on:
            raise pg_standalone.DatabaseUnavailableError("PostgreSQL did not accept a connection at 127.0.0.1:5432.")
        yield None

    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(pg_standalone, "read_only_connection", connection)


def _status():
    return service.execute("system.status")["data"]


def _resolve_after_check():
    """What ``resolve`` says once the check that it starts has ended. On a busy PC that takes longer than its short wait."""
    service.resolve(HEALTH)
    assert all(probe.done.wait(20) for probe in list(availability._probes.values()))
    return service.resolve(HEALTH)


@pytest.mark.parametrize("db_on", [True, False])
@pytest.mark.parametrize("app_on", [True, False])
def test_four_combinations(standalone, app, app_on, db_on):
    if app_on:
        standalone.setenv("VEXLUM_API_URL", app.url)
    _database(standalone, db_on)

    status = _status()
    assert (status["mode"], status["api"]["reachable"], status["db"]["reachable"]) == ("standalone", app_on, db_on)
    assert status["server"] == "synth-photo-engine-mcp"
    expected = {"api": app_on, "db": db_on, "system": True, "local": True, "tool": False, "browser": False}
    assert {name: s["available"] for name, s in status["sources"].items()} == expected

    for source, available in expected.items():
        rows = service.search(source=source, tier="read", limit=50)["results"]
        rows += service.search("images query status", source=source, tier="read")["results"]
        assert rows
        resolved = service.resolve(rows[0]["action_id"])
        for row in [*rows, resolved]:
            assert row["available"] is available
            assert bool(row.get("unavailable_reason")) is not available
    if not app_on:
        assert "VEXLUM_API_URL" in service.resolve(HEALTH)["unavailable_reason"]


def test_execute_action_of_the_database_is_never_available(standalone):
    _database(standalone, True)
    assert service.resolve("db.query")["available"] is True
    assert "read-only" in service.resolve("db.execute")["unavailable_reason"]


def test_unconfigured_database_names_the_settings(standalone):
    reason = service.resolve("db.query")["unavailable_reason"]
    assert all(name in reason for name in SETTINGS)


@pytest.mark.parametrize(("answer", "available"), [(200, True), (401, True), (404, False), (503, False)])
def test_health_answers(standalone, app, answer, available):
    standalone.setenv("VEXLUM_API_URL", app.url)
    app.answer = answer
    assert _status()["api"]["reachable"] is available


def test_every_action_that_can_not_run_says_why(standalone):
    refused = [a for a in catalog.get_catalog()["actions"] if a["source"] in ("tool", "browser", "db")]
    assert len(refused) > 75
    for action in refused:
        args = {"query": "SELECT 1"} if action["action_id"] == "db.query" else {}
        out = service.execute(action["action_id"], args)
        configured_only = action["action_id"] in ("db.query", "db.schema")
        assert out["code"] == ("db_not_configured" if configured_only else "not_available_standalone")
        assert len(out["message"]) > 40
        text = json.dumps(out)
        assert "Traceback" not in text and "overlay" not in text and ":\\\\" not in text


def test_offline_app_is_named_in_the_error(standalone):
    out = service.execute(HEALTH)
    assert out["code"] == "webui_unavailable"
    assert CLOSED in out["message"] and "VEXLUM_API_URL" in out["message"]
    assert "docker" not in out["message"]


def test_search_is_fast_when_nothing_ever_answers(standalone):
    release = threading.Event()

    def hang(*_args):
        release.wait(20)

    _database(standalone, True)
    standalone.setattr(availability, "_check_api", hang)
    standalone.setattr(availability, "_check_db", hang)
    catalog.get_catalog()
    try:
        for _ in range(3):
            started = time.perf_counter()
            out = service.search("images")
            assert time.perf_counter() - started < 1.0
            assert out["results"]
        names = [t.name for t in threading.enumerate() if t.name.startswith("vexlum-probe-") and t.is_alive()]
        assert sorted(names) == ["vexlum-probe-api", "vexlum-probe-db"]  # no new thread for each search
        assert "not answered yet" in service.resolve(HEALTH)["unavailable_reason"]
    finally:
        release.set()


def test_answers_are_reused_and_status_asks_again(standalone, app):
    standalone.setenv("VEXLUM_API_URL", app.url)
    assert _resolve_after_check()["available"] is True
    for _ in range(4):
        service.search("images")
    assert len(app.requests) == 1
    app.answer = 503
    assert _status()["api"]["reachable"] is False
    assert service.resolve(HEALTH)["available"] is False
    assert len(app.requests) == 2


def test_other_address_is_checked_again(standalone, app):
    assert _resolve_after_check()["available"] is False
    standalone.setenv("VEXLUM_API_URL", app.url)
    assert _resolve_after_check()["available"] is True


def test_unexpected_error_text_is_not_shown(standalone):
    _database(standalone, True)

    def fail():
        raise RuntimeError("password=secret-pw")

    standalone.setattr(availability, "_check_db", fail)
    text = json.dumps(_status())
    assert "RuntimeError" in text and "secret-pw" not in text


def test_repository_mode_has_no_marks_and_no_checks(monkeypatch):
    monkeypatch.delenv("VEXLUM_STANDALONE", raising=False)
    monkeypatch.setattr(availability, "reasons", lambda **_k: pytest.fail("checked in repository mode"))
    row = service.search("images")["results"][0]
    assert "available" not in row and "available" not in service.resolve(row["action_id"])
    token = policy.issue_token("db.execute", {"query": "SELECT 1"})
    assert token["confirm_token"]
    assert service.execute("browser.navigate", {"url": "http://127.0.0.1"})["code"] != "not_available_standalone"


@pytest.mark.db
def test_live_database_is_available(standalone):
    pytest.importorskip("psycopg2")
    standalone.undo()
    from modules.db_postgres import get_pg_config
    from modules.test_db_constants import POSTGRES_TEST_DB

    cfg = get_pg_config()
    assert cfg["dbname"] == POSTGRES_TEST_DB
    standalone.setenv("VEXLUM_STANDALONE", "1")
    standalone.setenv("VEXLUM_API_URL", CLOSED)
    for name, field in {"HOST": "host", "PORT": "port", "DB": "dbname", "USER": "user", "PASSWORD": "password"}.items():
        standalone.setenv(f"POSTGRES_{name}", str(cfg[field]))
    assert _status()["db"] == {"reachable": True}
    assert service.resolve("db.query")["available"] is True


# --------------------------------------------------------------------------- credentials in VEXLUM_API_URL

SECRETS = ("reader", "p%40ss-w0rd", "p@ss-w0rd")


def _with_credentials(address):
    return address.replace("http://", "http://reader:p%40ss-w0rd@")


def _everything_shown():
    """What each tool shows about an api action, dry run included."""
    return json.dumps([
        _status(),
        service.search(source="api", limit=3),
        service.resolve(HEALTH),
        service.execute(HEALTH),
        service.execute(HEALTH, dry_run=True),
    ])


@pytest.mark.parametrize("answer", [200, 503, None])
def test_credentials_in_the_address_are_never_shown(standalone, app, caplog, answer):
    caplog.set_level("DEBUG")
    address = app.url if answer else CLOSED
    app.answer = answer
    standalone.setenv("VEXLUM_API_URL", _with_credentials(address))
    shown = _everything_shown() + caplog.text
    assert address in shown
    assert not [s for s in SECRETS if s in shown]
    if answer:
        assert app.authorization == "Basic " + base64.b64encode(b"reader:p@ss-w0rd").decode()
    assert _status()["api"]["reachable"] is (answer == 200)


def test_other_credentials_are_checked_again(standalone, app):
    for user in ("first", "second"):
        standalone.setenv("VEXLUM_API_URL", app.url.replace("http://", f"http://{user}:pw@"))
        _resolve_after_check()
        assert base64.b64decode(app.authorization.removeprefix("Basic ")) == f"{user}:pw".encode()


def test_malformed_address_is_reported_without_its_value(standalone, caplog):
    caplog.set_level("DEBUG")
    standalone.setenv("VEXLUM_API_URL", "http://reader:s3c/ret@api.test")
    api = _status()["api"]
    assert (api["url"], api["reachable"]) == (None, False)
    assert "VEXLUM_API_URL is not a valid address" in api["error"]
    assert service.resolve(HEALTH)["unavailable_reason"] == api["error"]
    assert service.execute(HEALTH)["message"] == api["error"]
    shown = _everything_shown() + caplog.text
    assert not [s for s in ("reader", "s3c", "ret@") if s in shown]


@pytest.mark.parametrize("malformed", [False, True])
def test_repository_status_does_not_show_credentials(monkeypatch, app, caplog, malformed):
    def refuse(*_args, **_kwargs):
        raise RuntimeError("not part of this test")

    monkeypatch.delenv("VEXLUM_STANDALONE", raising=False)
    monkeypatch.setattr("modules.vexlum.executors.sql.run_query", refuse)
    monkeypatch.setattr("modules.mcp.webui_client.WebuiMcpClient", refuse)
    address = "http://reader:s3c/ret@api.test" if malformed else _with_credentials(app.url)
    monkeypatch.setenv("VEXLUM_API_URL", address)
    caplog.set_level("DEBUG")
    status = _status()
    assert status["server"] == "vexlum"
    if malformed:
        assert (status["api"]["url"], status["api"]["reachable"]) == (None, False)
        assert "VEXLUM_API_URL is not a valid address" in status["api"]["error"]
    else:
        assert status["api"] == {"url": app.url, "reachable": True, "http_status": 200}
        assert app.authorization.startswith("Basic ")
    shown = json.dumps(status) + caplog.text
    assert not [s for s in (*SECRETS, "s3c", "ret@") if s in shown]
