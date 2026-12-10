"""Pre-flight for the isolated WebUI (scripts/maintenance/isolated_webui.sh).

Runs inside the isolated container, with the same environment the WebUI gets, right before
``webui.py`` starts. It resolves the database exactly as the app will
(``modules.db_postgres.get_pg_config``) and refuses anything but the e2e database, so a
start that lost its overrides cannot attach a second dispatcher to the live library.

Exit codes: 0 = isolated target, 2 = refused.
"""
from __future__ import annotations

import os
import sys

ALLOWED_HOSTS = frozenset({"db-e2e"})
LIVE_DBNAMES = frozenset({"image_scoring"})
LIVE_WEBUI_PORT = "7860"


def problems(pg: dict, env: dict) -> list[str]:
    """Reasons this configuration is not the isolated target; empty when it is."""
    found = []
    host = str(pg.get("host") or "")
    dbname = str(pg.get("dbname") or "")
    if host not in ALLOWED_HOSTS:
        found.append(f"database host {host!r} is not one of {sorted(ALLOWED_HOSTS)}")
    if dbname in LIVE_DBNAMES:
        found.append(f"database {dbname!r} is the live library")
    port = (env.get("WEBUI_PORT") or "").strip()
    if not port or port == LIVE_WEBUI_PORT:
        found.append(f"WEBUI_PORT {port or '(unset)'} would take the live WebUI's port")
    lock = (env.get("WEBUI_LOCK_FILE") or "").strip()
    if not lock or lock == "/app" or lock.startswith("/app/"):
        found.append(f"WEBUI_LOCK_FILE {lock or '(unset)'} would write into the shared checkout")
    return found


def main() -> int:
    from modules.db_postgres import get_pg_config

    pg = get_pg_config()
    found = problems(pg, dict(os.environ))
    target = f"{pg.get('host')}:{pg.get('port')}/{pg.get('dbname')}"
    if found:
        for reason in found:
            sys.stderr.write(f"isolated-webui guard: REFUSED: {reason}\n")
        sys.stderr.write(f"isolated-webui guard: resolved target {target}\n")
        return 2
    sys.stdout.write(f"isolated-webui guard: ok, target {target}, port {os.environ.get('WEBUI_PORT')}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
