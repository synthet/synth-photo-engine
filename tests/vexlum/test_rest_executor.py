"""REST executor with a mocked httpx transport (no WebUI needed)."""

from __future__ import annotations

import base64
import json
import logging

import pytest

httpx = pytest.importorskip("httpx")

from modules.mcp.actions.errors import McpActionError  # noqa: E402
from modules.vexlum.executors import rest  # noqa: E402

RECORD = {
    "action_id": "api.images.update_image",
    "executor": {
        "kind": "rest",
        "method": "PATCH",
        "path": "/api/images/{image_id}",
        "operation_id": "update_image",
        "path_params": ["image_id"],
        "query_params": ["dry"],
        "header_params": [],
        "has_body": True,
    },
}


@pytest.fixture(autouse=True)
def _base(monkeypatch):
    monkeypatch.setenv("VEXLUM_API_URL", "http://api.test")
    monkeypatch.setenv("API_KEY", "k-123")


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_maps_path_query_body_and_api_key():
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("X-API-Key")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"ok": True})

    out = rest.run_rest(RECORD, {"image_id": 7, "dry": True, "body": {"rating": 4}}, client=_client(handler))
    assert seen["method"] == "PATCH"
    assert seen["url"] == "http://api.test/api/images/7?dry=true"
    assert seen["key"] == "k-123"
    assert seen["body"] == {"rating": 4}
    assert out == {"http_status": 200, "body": {"ok": True}, "truncated": False, "size_bytes": 12}


def test_describe_request_omits_api_key():
    out = rest.describe_request(RECORD, {"image_id": "a/b", "body": {}})
    assert out["would_request"]["url"] == "http://api.test/api/images/a%2Fb"
    assert "k-123" not in json.dumps(out)


def test_http_error_raises_with_status():
    with pytest.raises(rest.HttpError) as exc:
        rest.run_rest(RECORD, {"image_id": 1}, client=_client(lambda r: httpx.Response(404, json={"detail": "nope"})))
    assert exc.value.details["http_status"] == 404


def test_unreachable_is_webui_unavailable():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(rest.WebuiUnavailableError):
        rest.run_rest(RECORD, {"image_id": 1}, client=_client(handler))


def test_truncates_large_bodies(monkeypatch):
    monkeypatch.setenv("VEXLUM_MAX_RESPONSE_BYTES", "50")
    out = rest.run_rest(RECORD, {"image_id": 1}, client=_client(lambda r: httpx.Response(200, json={"x": "y" * 500})))
    assert out["truncated"] is True
    assert len(out["body"]["preview"]) == 50


def test_missing_path_param():
    with pytest.raises(McpActionError):
        rest.build_request(RECORD, {})


def test_base_url_from_sse_env(monkeypatch):
    monkeypatch.delenv("VEXLUM_API_URL")
    monkeypatch.setenv("IMGSCORE_WEBUI_MCP_SSE_URL", "http://webui:7860/mcp/sse")
    assert rest.api_base_url() == "http://webui:7860"


# --------------------------------------------------------------------------- credentials in the address

SECRETS = ("reader", "p%40ss-w0rd", "p@ss-w0rd")
WITH_CREDENTIALS = "http://reader:p%40ss-w0rd@api.test:81/base/"


@pytest.mark.parametrize("standalone", ["0", "1"])
def test_credentials_in_the_address_are_sent_but_never_shown(monkeypatch, caplog, standalone):
    monkeypatch.setenv("VEXLUM_STANDALONE", standalone)
    monkeypatch.setenv("VEXLUM_API_URL", WITH_CREDENTIALS)
    caplog.set_level(logging.DEBUG)
    seen = []

    def answer(request):
        seen.append((str(request.url), request.headers.get("Authorization")))
        if len(seen) == 1:
            return httpx.Response(200, json={})
        raise httpx.ConnectError("refused", request=request)

    rest.run_rest(RECORD, {"image_id": 1}, client=_client(answer))
    with pytest.raises(rest.WebuiUnavailableError) as exc:
        rest.run_rest(RECORD, {"image_id": 1}, client=_client(answer))

    basic = "Basic " + base64.b64encode(b"reader:p@ss-w0rd").decode()
    assert seen == [("http://api.test:81/base/api/images/1", basic)] * 2
    assert "http://api.test:81/base" in exc.value.message
    assert "HTTP Request" in caplog.text  # httpx logs each address
    preview = rest.describe_request(RECORD, {"image_id": 1})
    shown = json.dumps([exc.value.to_dict(), preview, rest.api_base_url()]) + caplog.text
    assert not [s for s in SECRETS if s in shown]


def test_credentials_of_the_sse_address_are_not_shown(monkeypatch):
    monkeypatch.delenv("VEXLUM_API_URL")
    monkeypatch.setenv("IMGSCORE_WEBUI_MCP_SSE_URL", "http://reader:p%40ss-w0rd@webui:7860/mcp/sse")
    assert rest.api_base_url() == "http://webui:7860"


@pytest.mark.parametrize("address", ["http://127.0.0.1:7860", "https://Api.test/base%20x", "http://[::1]:7860", "http://[fe80::1%25eth0]:7860"])
def test_address_without_credentials_is_used_as_it_is(monkeypatch, address):
    monkeypatch.setenv("VEXLUM_API_URL", address)
    assert rest.api_target() == (address, None)


@pytest.mark.parametrize(
    "address",
    [
        "reader:s3cret@api.test:80",
        "127.0.0.1:7860",
        "http://",
        "http://reader:s3cret@api.test:port",
        "http://reader:s3cret@[::1",
        "http://reader:s3c/ret@api.test",
        "http://reader:12/s3cret@api.test",
        "http://reader:12?s3cret@api.test",
        "http://reader:12#s3cret@api.test",
        "http://api.test?token=s3cret",
        "http://reader%3As3cret%40api.test:7860",
        "http://reader:s3cret%40api.test",
        "http://reader:12/s3cret%40api.test",
        "http://[::1]%40s3cret:7860",
    ],
)
def test_malformed_address_names_the_setting_but_not_the_value(monkeypatch, address):
    monkeypatch.setenv("VEXLUM_API_URL", address)
    with pytest.raises(rest.WebuiUnavailableError) as exc:
        rest.run_rest(RECORD, {"image_id": 1}, client=_client(lambda r: httpx.Response(200)))
    text = json.dumps(exc.value.to_dict())
    assert "VEXLUM_API_URL" in text
    assert exc.value.__cause__ is None and exc.value.__context__ is None  # they would show up in a traceback
    assert not [s for s in ("reader", "s3c", "ret@", "api.test") if s in text]
