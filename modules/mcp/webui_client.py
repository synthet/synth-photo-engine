"""WebUI-attached MCP client helpers (SSE transport).

Used by stdio MCP servers (e.g. is-be-mcp proxy) to optionally forward calls to the
WebUI-mounted MCP endpoint at http://127.0.0.1:<port>/mcp/sse.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

try:
    from mcp.client.sse import sse_client

    from mcp import ClientSession

    MCP_CLIENT_AVAILABLE = True
except Exception:
    MCP_CLIENT_AVAILABLE = False

logger = logging.getLogger(__name__)


_URL_SETTING = "IMGSCORE_WEBUI_MCP_SSE_URL"


def _default_webui_sse_url() -> str:
    # Keep stable default; WebUI exposes /mcp/sse (see webui.py and /mcp-status).
    return (os.environ.get(_URL_SETTING) or "http://127.0.0.1:7860/mcp/sse").strip()


def _default_headers() -> dict[str, str]:
    # WebUI accepts IMGSCORE_MCP_TOKEN or MCP_TOKEN; Cursor config commonly maps
    # IMGSCORE_MCP_TOKEN into Authorization: Bearer ...
    token = (os.environ.get("IMGSCORE_MCP_TOKEN") or os.environ.get("MCP_TOKEN") or "").strip()
    if not token:
        return {}
    return {"Authorization": f"Bearer {token}"}


def _extract_first_jsonish_payload(result: Any) -> Any:
    """Best-effort extract of a JSON-able payload from an MCP CallToolResult."""
    # FastMCP commonly wraps tool returns into TextContent with JSON string text.
    content = getattr(result, "content", None)
    if isinstance(content, list) and content:
        item = content[0]
        text = getattr(item, "text", None)
        if isinstance(text, str):
            s = text.strip()
            if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
                try:
                    return json.loads(s)
                except Exception:
                    return {"text": text}
            return {"text": text}

    # Some SDK versions may provide structured return directly.
    dump = getattr(result, "model_dump", None)
    if callable(dump):
        try:
            return dump()
        except Exception:
            pass
    return {"result": str(result)}


def _client_factory(query: bytes) -> Any:
    """Makes HTTP clients that add ``query`` to each GET just before it is sent, so no error can show it.

    ``sse_client`` follows redirects only to the same server, so no other server gets the query.
    """
    import httpx

    class Transport(httpx.AsyncHTTPTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.method == "GET":
                request = httpx.Request(request.method, request.url.copy_with(query=query), headers=request.headers,
                                        stream=request.stream, extensions=request.extensions)
            response = await super().handle_async_request(request)
            location = response.headers.get("location", "")
            if "?" in location:  # the server may repeat the query there, and an error quotes it
                response.headers["location"] = location.split("?", 1)[0]
            return response

    def create(headers: Any = None, timeout: Any = None, auth: Any = None) -> httpx.AsyncClient:
        return httpx.AsyncClient(headers=headers, timeout=timeout, auth=auth, transport=Transport())

    return create


# These log addresses and headers that come from the server, which may repeat the query in any form.
_CONNECTION_LOGS = ("httpx", "httpcore.http11", "mcp.client.sse")
_silent: ContextVar[bool] = ContextVar("webui_client_silent", default=False)


def _not_silent(_record: logging.LogRecord) -> bool:
    return not _silent.get()


@contextmanager
def _without_connection_logs() -> Iterator[None]:
    """Drops what these loggers write for the connection made inside. Other connections still log."""
    mine = _silent.set(True)
    hide = functools.partial(_not_silent)  # an object of its own, so that parallel connections don't remove it
    for name in _CONNECTION_LOGS:
        logging.getLogger(name).addFilter(hide)
    try:
        yield
    finally:
        for name in _CONNECTION_LOGS:
            logging.getLogger(name).removeFilter(hide)
        _silent.reset(mine)


@dataclass(frozen=True)
class WebuiMcpClient:
    """``url`` is shown in results, so it never holds the user name, password or query of the given address."""

    url: str = ""
    headers: dict[str, str] | None = field(default=None, repr=False)
    timeout_seconds: float = 2.5
    sse_read_timeout_seconds: float = 10.0
    _credentials: tuple[str, str] | None = field(default=None, init=False, repr=False)
    _query: bytes = field(default=b"", init=False, repr=False)
    _address_error: Exception | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self._set_address("url" if self.url else _URL_SETTING, self.url or _default_webui_sse_url())
        if self.headers is None:
            object.__setattr__(self, "headers", _default_headers())

    def _set_address(self, setting: str, value: str) -> None:
        from modules.mcp.actions.errors import McpActionError
        from modules.vexlum.executors.rest import split_credentials

        try:
            address, credentials = split_credentials(setting, value, allow_more=True)
        except McpActionError as e:  # reported by the first call, as any other connection problem
            object.__setattr__(self, "url", "")
            object.__setattr__(self, "_address_error", e)
            return
        parts = urlsplit(address)
        object.__setattr__(self, "url", parts._replace(query="", fragment="").geturl() if parts.query else address)
        object.__setattr__(self, "_credentials", credentials)
        if parts.query:
            import httpx

            object.__setattr__(self, "_query", httpx.URL(address).query)  # percent-encoded, as it is sent

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[Any]:
        if self._address_error:
            raise self._address_error
        options: dict[str, Any] = {}
        if self._credentials:
            import httpx

            options["auth"] = httpx.BasicAuth(*self._credentials)
        if self._query:
            options["httpx_client_factory"] = _client_factory(self._query)
        with _without_connection_logs() if self._query else nullcontext():
            async with sse_client(
                self.url,
                headers=dict(self.headers or {}),
                timeout=float(self.timeout_seconds),
                sse_read_timeout=float(self.sse_read_timeout_seconds),
                **options,
            ) as streams:
                yield streams

    async def probe(self) -> tuple[bool, str | None]:
        """Return (ok, error_message). Intended for quick health checks."""
        if not MCP_CLIENT_AVAILABLE:
            return False, "MCP client unavailable (missing mcp SDK)"
        try:
            async with self._connect() as (read, write), ClientSession(read, write) as session:
                await session.initialize()
            return True, None
        except Exception as e:
            return False, str(e)

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        """Call a tool on the WebUI MCP SSE endpoint and return its decoded payload."""
        if not MCP_CLIENT_AVAILABLE:
            raise RuntimeError("MCP client unavailable (missing mcp SDK)")

        async with self._connect() as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            # Prevent long hangs: rely on HTTP timeouts + modest SSE read timeout.
            res = await session.call_tool(name, arguments=arguments or {})
            return _extract_first_jsonish_payload(res)


async def call_webui_tool(
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    url: str | None = None,
    headers: dict[str, str] | None = None,
    timeout_seconds: float = 2.5,
    sse_read_timeout_seconds: float = 10.0,
) -> Any:
    """Convenience wrapper for single-shot WebUI tool calls."""
    client = WebuiMcpClient(
        url=url or "",
        headers=headers,
        timeout_seconds=timeout_seconds,
        sse_read_timeout_seconds=sse_read_timeout_seconds,
    )
    return await client.call_tool(name, arguments=arguments)


def call_webui_tool_sync(
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    url: str | None = None,
    headers: dict[str, str] | None = None,
    timeout_seconds: float = 2.5,
    sse_read_timeout_seconds: float = 10.0,
) -> Any:
    """Sync wrapper (FastMCP tool functions are sync)."""
    return asyncio.run(
        call_webui_tool(
            name,
            arguments,
            url=url,
            headers=headers,
            timeout_seconds=timeout_seconds,
            sse_read_timeout_seconds=sse_read_timeout_seconds,
        )
    )

