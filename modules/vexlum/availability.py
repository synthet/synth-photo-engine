"""What standalone vexlum can reach right now: the running app and a PostgreSQL database.

Each target is probed on a background thread and the answer is kept for a few seconds, so ``search`` stays fast when
nothing answers. Repository mode doesn't use this module.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from modules.mcp.actions.errors import McpActionError
from modules.vexlum.executors import pg_standalone
from modules.vexlum.executors.rest import api_target

CACHE_SECONDS = 10.0
QUICK_WAIT_SECONDS = 0.7  # search and resolve
FULL_WAIT_SECONDS = 8.0  # system.status; longer than either probe takes
API_TIMEOUT_SECONDS = 3.0

_FROM_REPOSITORY = "Use an api.* action, or run vexlum from the repository."
_NEVER = {
    "tool": f"It needs the backend code, which standalone vexlum does not contain. {_FROM_REPOSITORY}",
    "browser": "It needs the Node host of the repository, which starts the browser.",
}
_NO_EXECUTE = f"The database connection of standalone vexlum is read-only, dry run included. {_FROM_REPOSITORY}"


class _Probe:
    def __init__(self, target: Any) -> None:
        self.target = target
        self.done = threading.Event()
        self.finished = 0.0
        self.reason: str | None = None  # None: reachable


_lock = threading.Lock()
_probes: dict[str, _Probe] = {}


def clear() -> None:
    with _lock:
        _probes.clear()


def never_available(record: dict[str, Any]) -> str | None:
    """Why standalone vexlum can't run this action, whatever is reachable. ``None`` if it could."""
    if record["action_id"] == "db.execute":
        return _NO_EXECUTE
    return _NEVER.get(record["source"])


def refuse_never_available(record: dict[str, Any]) -> None:
    reason = never_available(record)
    if reason:
        raise pg_standalone.StandaloneUnavailableError(
            f"{record['action_id']} is not available in standalone vexlum. {reason}"
        )


def _check_api(base: str, credentials: tuple[str, str] | None) -> str | None:
    import httpx

    hint = "Start the app or set VEXLUM_API_URL."
    try:
        status = httpx.get(base + "/api/health", timeout=API_TIMEOUT_SECONDS, auth=credentials).status_code
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        return f"The app is not reachable at {base} ({type(exc).__name__}). {hint}"
    if status == 404 or status >= 500:
        return f"The app at {base} answered HTTP {status} to a health check. {hint}"
    return None


def _check_db() -> str | None:
    with pg_standalone.read_only_connection():
        return None


def _run(probe: _Probe, check: Callable[[], str | None]) -> None:
    try:
        probe.reason = check()
    except McpActionError as exc:
        probe.reason = str(exc)
    except Exception as exc:  # noqa: BLE001 - its text could hold connection details, so only the type is shown
        probe.reason = f"The check failed ({type(exc).__name__})."
    probe.finished = time.monotonic()
    probe.done.set()


def _start(name: str, target: Any, check: Callable[[], str | None], fresh: bool) -> _Probe:
    with _lock:
        probe = _probes.get(name)
        same = probe is not None and probe.target == target
        if same and (not probe.done.is_set() or (not fresh and time.monotonic() - probe.finished < CACHE_SECONDS)):
            return probe
        probe = _probes[name] = _Probe(target)
    threading.Thread(target=_run, args=(probe, check), name=f"vexlum-probe-{name}", daemon=True).start()
    return probe


def reasons(*, fresh: bool = False, wait: float = QUICK_WAIT_SECONDS) -> dict[str, str | None]:
    """``{"api": reason, "db": reason}``; ``None`` means available. Takes at most about ``wait`` seconds."""
    out: dict[str, str | None] = {}
    probes: dict[str, _Probe] = {}
    try:
        target = api_target()
    except McpActionError as exc:
        out["api"] = str(exc)
    else:
        probes["api"] = _start("api", target, lambda: _check_api(*target), fresh)
    try:
        settings = pg_standalone.connection_settings()
    except McpActionError as exc:
        out["db"] = str(exc)
    else:
        probes["db"] = _start("db", tuple(settings.items()), _check_db, fresh)
    deadline = time.monotonic() + wait
    for name, probe in probes.items():
        if probe.done.wait(max(0.0, deadline - time.monotonic())):
            out[name] = probe.reason
        else:
            what = "app" if name == "api" else "database"
            out[name] = f"The {what} has not answered yet. Ask again, or run system.status for a full check."
    return out


def mark(record: dict[str, Any], known: dict[str, str | None]) -> dict[str, Any]:
    """The fields that ``search`` and ``resolve`` add to an action."""
    reason = never_available(record) or known.get(record["source"])
    return {"available": False, "unavailable_reason": reason} if reason else {"available": True}


def status(known: dict[str, str | None]) -> dict[str, Any]:
    by_source = {"system": None, "local": None, **_NEVER, **known}
    return {
        source: {"available": reason is None, **({"unavailable_reason": reason} if reason else {})}
        for source, reason in sorted(by_source.items())
    }
