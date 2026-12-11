"""Pre-flight for the isolated WebUI (scripts/maintenance/isolated_webui.sh).

Runs inside the isolated container, with the same environment the WebUI gets, right before
``webui.py`` starts. It resolves the database exactly as the app will
(``modules.db_postgres.get_pg_config``) and refuses anything but the e2e database, so a
start that lost its overrides cannot attach a second dispatcher to the live library.

It then turns off ``gpu_runner`` in the working copies of ``config.json`` and ``environment.json``, so scoring stays on
this PC instead of going to other PCs' runners; ``ISOLATED_WEBUI_REMOTE_GPU=1`` (the launcher's
``--remote-gpu``) keeps both copies unchanged.

Exit codes: 0 = isolated target, 2 = refused.
"""
from __future__ import annotations

import copy
import json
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


def local_gpu_config(config: dict, remote_gpu: bool) -> tuple[dict, str | None]:
    """Return the config to run with and a note for the log (None when there is no runner)."""
    runner = config.get("gpu_runner")
    if not isinstance(runner, dict) or not runner.get("enabled"):
        return config, None
    if remote_gpu:
        return config, f"gpu_runner kept (--remote-gpu): scoring may use {runner.get('url')}"
    config = copy.deepcopy(config)
    config["gpu_runner"]["enabled"] = False
    return config, "gpu_runner disabled: scoring stays on this PC (--remote-gpu keeps it)"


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
    remote_gpu = os.environ.get("ISOLATED_WEBUI_REMOTE_GPU") == "1"
    # environment.json is merged over config.json (modules/config.py), so both copies need it.
    for name in ("config.json", "environment.json"):
        if not os.path.isfile(name):
            continue
        with open(name, encoding="utf-8") as f:
            config = json.load(f)
        new_config, note = local_gpu_config(config, remote_gpu)
        if new_config is not config:
            with open(name, "w", encoding="utf-8") as f:
                json.dump(new_config, f, indent=2)
        if note:
            sys.stdout.write(f"isolated-webui guard: {name}: {note}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
