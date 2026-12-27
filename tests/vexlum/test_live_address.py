"""The address of the live MCP server may hold a user name, a password and a token. They are sent, but never shown."""

from __future__ import annotations

import base64
import json
import threading
import time

import pytest

from modules.mcp.compact_tools import handle_sse_status
from modules.vexlum import service

SETTING = "IMGSCORE_WEBUI_MCP_SSE_URL"
SECRETS = ("reader", "p%40ss-w0rd", "p@ss-w0rd", "t0ken-value", base64.b64encode(b"reader:p@ss-w0rd").decode())


@pytest.fixture(autouse=True)
def _repository(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise RuntimeError("not part of this test")

    for name in ("VEXLUM_STANDALONE", "IMGSCORE_MCP_TOKEN", "MCP_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("VEXLUM_API_URL", "http://127.0.0.1:9")
    monkeypatch.setattr("modules.vexlum.executors.sql.run_query", refuse)


@pytest.fixture
def live():
    """A real MCP server over SSE. ``live.seen`` holds method, query and authorization of each request."""
    import uvicorn
    from mcp.server.fastmcp import FastMCP

    app, seen = FastMCP("live").sse_app(), []

    async def record(scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            seen.append((scope["method"], scope["query_string"].decode(), headers.get(b"authorization", b"").decode()))
        await app(scope, receive, send)

    config = uvicorn.Config(record, host="127.0.0.1", port=0, log_config=None, timeout_graceful_shutdown=1)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    limit = time.monotonic() + 10
    while not server.started and time.monotonic() < limit:
        time.sleep(0.02)
    server.host = f"127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.seen = seen
    yield server
    server.should_exit = True
    thread.join(5)


def _live_sse():
    return service.execute("system.status")["data"]["live_sse"]


def test_address_without_credentials_is_shown_as_it_is(monkeypatch, live):
    address = f"http://{live.host}/sse"
    monkeypatch.setenv(SETTING, address)
    assert _live_sse() == {"url": address, "reachable": True, "error": None}
    assert {authorization for _, _, authorization in live.seen} == {""}


@pytest.mark.parametrize("path", ["/sse", "/missing"])
def test_credentials_and_token_are_sent_but_not_shown(monkeypatch, live, caplog, path):
    caplog.set_level("DEBUG")
    monkeypatch.setenv(SETTING, f"http://reader:p%40ss-w0rd@{live.host}{path}?token=t0ken-value")
    status = _live_sse()
    assert (status["url"], status["reachable"]) == (f"http://{live.host}{path}", path == "/sse")
    shown = json.dumps([status, handle_sse_status()])
    # The access log belongs to the server, which has to get the token.
    shown += "\n".join(caplog.handler.format(r) for r in caplog.records if r.name != "uvicorn.access")
    assert "HTTP Request: GET" in shown
    assert not [s for s in SECRETS if s in shown]
    methods = {method for method, _, _ in live.seen}
    assert methods == ({"GET", "POST"} if path == "/sse" else {"GET"})
    assert {authorization for _, _, authorization in live.seen} == {f"Basic {SECRETS[-1]}"}
    assert {query for method, query, _ in live.seen if method == "GET"} == {"token=t0ken-value"}


def test_malformed_address_is_reported_without_its_value(monkeypatch, caplog):
    caplog.set_level("DEBUG")
    monkeypatch.setenv(SETTING, "http://reader:s3c/ret@live.test/mcp/sse")
    status = _live_sse()
    assert status["reachable"] is False
    assert f"{SETTING} is not a valid address" in status["error"]
    other = handle_sse_status()
    assert (other["ok"], other["error"]) == (False, status["error"])
    shown = json.dumps([status, other]) + caplog.text
    assert not [s for s in ("reader", "s3c", "ret@") if s in shown]
