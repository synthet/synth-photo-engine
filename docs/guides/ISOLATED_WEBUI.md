---
type: Runbook
title: Isolated WebUI for live checks
description: Run webui.py from any git ref against the e2e database on port 7861, to check a fix live (interrupt, restart, resume) without touching the live library, the live WebUI or the checkout.
resource: guides/ISOLATED_WEBUI.md
tags: [docs, guides, docker, e2e, webui, testing, okf]
timestamp: 2026-12-11T00:00:00Z
okf_version: 0.3
---

# Isolated WebUI for live checks

`scripts/maintenance/isolated_webui.sh` starts a second WebUI in a one-off `gpu-shell` container. It runs the code of a git ref you name, such as an unmerged PR head, without switching this checkout. It talks to the e2e Postgres (`db-e2e`, database `image_scoring_test`, host port 5433) and listens on port **7861**, with its lock file under `/root/isolated-webui`. The live database, the live WebUI on 7860 and `webui.lock` in the checkout are left alone.

```bash
scripts/maintenance/isolated_webui.sh start <git-ref> [--cpu] [--remote-gpu]   # export the ref, start db-e2e, start the WebUI
scripts/maintenance/isolated_webui.sh kill                      # SIGKILL: an interruption, container kept
scripts/maintenance/isolated_webui.sh restart                   # start again on the same ref
scripts/maintenance/isolated_webui.sh status
scripts/maintenance/isolated_webui.sh stop                      # stop and remove the container
```

- **The guard.** Every start runs `scripts/maintenance/isolated_webui_guard.py` in the container, with the WebUI's own environment, before `webui.py`. It resolves the database the way the app does (`get_pg_config`). It exits 2, and the WebUI never starts, unless the host is `db-e2e`, the database isn't `image_scoring`, the port isn't 7860, and the lock file is outside `/app`.
- **Code and models.** The ref is exported with `git archive` into the `gpu_shell_home` volume (`/root/isolated-webui/<sha>`). `models/`, `config.json` and `environment.json` come from the checkout.
- **GPU.** `--cpu` hides the GPU. Without it the WebUI uses the GPU like the live one, so agree GPU time with anything else running first.
- **GPU runners.** After the guard passes, it turns off `gpu_runner` in the container's copies of `config.json` and `environment.json` and logs `gpu_runner disabled`, so scoring runs on this PC and never on another PC's runner. `--remote-gpu` keeps the checkout's runner settings, and the log names the runner URL. `restart` keeps the choice made at `start`.
- **Photos.** Score copies placed somewhere the container can see, for example `/root/isolated-webui/images`. Scoring writes XMP files next to the images, so never point it at the live library.
- **Data.** `db-e2e` keeps its data in the `postgres_e2e_data` volume, and the Docker inference E2E recreates that database.
