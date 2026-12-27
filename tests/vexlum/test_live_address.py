"""The address of the live MCP server may hold a user name, a password and a token. They are sent, but never shown."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import threading
import time
import traceback

import pytest

from modules.mcp.compact_tools import handle_sse_status
from modules.mcp.webui_client import WebuiMcpClient
from modules.vexlum import service

SETTING = "IMGSCORE_WEBUI_MCP_SSE_URL"
SECRETS = ("reader", "p%40ss-w0rd", "p@ss-w0rd", "t0ken-value", base64.b64encode(b"reader:p@ss-w0rd").decode())


@pytest.fixture(autouse=True)
def _repository(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise RuntimeError("not part of this test")

    for name in ("VEXLUM_STANDALONE", "IMGSCORE_MCP_TOKEN", "MCP_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("VEXLUM_API_URL", "not an address")  # answers at once; a closed port takes seconds
    monkeypatch.setattr("modules.vexlum.executors.sql.run_query", refuse)


@pytest.fixture
def live():
    """A real MCP server over SSE. ``live.seen`` holds method, query and authorization of each request."""
    import uvicorn
    from mcp.server.fastmcp import FastMCP

    app, seen, redirect = FastMCP("live").sse_app(), [], {}

    async def record(scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            seen.append((scope["method"], scope["query_string"].decode(), headers.get(b"authorization", b"").decode()))
            if scope["path"] in redirect:
                location = redirect[scope["path"]].encode()
                await send({"type": "http.response.start", "status": 307, "headers": [(b"location", location)]})
                await send({"type": "http.response.body"})
                return

        async def answer(message):
            if b"event: endpoint" in message.get("body", b""):
                body = message["body"].replace(b"session_id=", server.messages_query.encode() + b"session_id=")
                message = {**message, "body": body}
            await send(message)

        await app(scope, receive, answer)

    config = uvicorn.Config(record, host="127.0.0.1", port=0, log_config=None, timeout_graceful_shutdown=1)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    limit = time.monotonic() + 10
    while not server.started and time.monotonic() < limit:
        time.sleep(0.02)
    server.host = f"127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.seen, server.redirect, server.messages_query = seen, redirect, ""
    yield server
    server.should_exit = True
    thread.join(5)


def _client_log(caplog) -> str:
    """Without what the server of this test logs: it has to get the token."""
    server = ("uvicorn", "mcp.server", "sse_starlette")
    return "\n".join(caplog.handler.format(r) for r in caplog.records if not r.name.startswith(server))


def _live_sse():
    return service.execute("system.status")["data"]["live_sse"]


@pytest.mark.parametrize("rest", ["", "#part"])
def test_address_without_credentials_is_shown_as_it_is(monkeypatch, live, caplog, rest):
    caplog.set_level("INFO")
    address = f"http://{live.host}/sse{rest}"
    monkeypatch.setenv(SETTING, address)
    assert _live_sse() == {"url": address, "reachable": True, "error": None}
    assert {authorization for _, _, authorization in live.seen} == {""}
    assert "HTTP Request: GET" in caplog.text


@pytest.mark.parametrize("path", ["/sse", "/missing"])
def test_credentials_and_token_are_sent_but_not_shown(monkeypatch, live, caplog, path):
    caplog.set_level("DEBUG")
    monkeypatch.setenv(SETTING, f"http://reader:p%40ss-w0rd@{live.host}{path}?token=t0ken-value")
    status = _live_sse()
    assert (status["url"], status["reachable"]) == (f"http://{live.host}{path}", path == "/sse")
    shown = json.dumps([status, handle_sse_status()])
    shown += _client_log(caplog)
    assert not [s for s in SECRETS if s in shown]
    methods = {method for method, _, _ in live.seen}
    assert methods == ({"GET", "POST"} if path == "/sse" else {"GET"})
    assert {authorization for _, _, authorization in live.seen} == {f"Basic {SECRETS[-1]}"}
    assert {query for method, query, _ in live.seen if method == "GET"} == {"token=t0ken-value"}


@pytest.mark.parametrize("repeated", ["{}", "x=1&{}", "next=%2Fsse%3F{}"])
@pytest.mark.parametrize("target", ["/sse", "http://127.0.0.1:9/elsewhere"])
def test_redirect_does_not_show_the_token(monkeypatch, live, caplog, target, repeated):
    """The server repeats the query in the address it redirects to. Another server never gets the token."""
    caplog.set_level("DEBUG")
    live.redirect["/moved"] = f"{target}?{repeated.format('token=t0ken-value')}"
    monkeypatch.setenv(SETTING, f"http://reader:p%40ss-w0rd@{live.host}/moved?token=t0ken-value")
    status = _live_sse()
    assert status["reachable"] is (target == "/sse")
    gets = [query for method, query, _ in live.seen if method == "GET"]
    assert gets == ["token=t0ken-value"] * (2 if target == "/sse" else 1)
    shown = json.dumps(status)
    try:
        asyncio.run(WebuiMcpClient().call_tool("no_such_tool", {}))
    except Exception:  # noqa: BLE001 - its text is what this test reads
        shown += traceback.format_exc()
    assert ("Traceback" in shown) is (target != "/sse")
    shown += _client_log(caplog)
    assert not [s for s in SECRETS if s in shown]


def test_token_in_the_address_for_messages_is_not_logged(monkeypatch, live, caplog):
    """A server may add the token to the address it wants the messages sent to."""
    caplog.set_level("DEBUG")
    live.messages_query = "token=t0ken-value&"
    monkeypatch.setenv(SETTING, f"http://{live.host}/sse?token=t0ken-value")
    assert _live_sse()["reachable"] is True
    assert "token=t0ken-value" in next(query for method, query, _ in live.seen if method == "POST")
    assert not [s for s in SECRETS if s in _client_log(caplog)]
    logging.getLogger("httpx").info("a later request")
    assert "a later request" in caplog.text


def test_query_may_hold_any_character(monkeypatch, live):
    monkeypatch.setenv(SETTING, f"http://{live.host}/sse?token=t0k\u00e9n&profile=a%20b")
    assert _live_sse() == {"url": f"http://{live.host}/sse", "reachable": True, "error": None}
    assert live.seen[0][:2] == ("GET", "token=t0k%C3%A9n&profile=a%20b")


def test_client_does_not_show_its_credentials(monkeypatch):
    monkeypatch.setenv("MCP_TOKEN", "b3arer-value")
    shown = repr(WebuiMcpClient("http://reader:p%40ss-w0rd@live.test/mcp/sse?token=t0ken-value"))
    assert "http://live.test/mcp/sse" in shown
    assert not [s for s in (*SECRETS, "b3arer-value") if s in shown]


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
