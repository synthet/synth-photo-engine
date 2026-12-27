---
type: Feature Spec
title: Standalone vexlum
description: Package the vexlum MCP server and CLI as a program that runs without the repository or a container, uses the app and PostgreSQL when they are available, and offers a few read-only local features when they are not.
resource: docs/specs/vexlum-standalone/spec.md
tags: [specs, mcp, cli, vexlum, packaging]
timestamp: 2026-12-25T00:00:00Z
okf_version: 0.2
status: proposed
---

# Standalone vexlum

**Status:** proposed. **Tasks:** [tasks.md](tasks.md). **Current contract:** [VEXLUM_MCP.md](../../technical/VEXLUM_MCP.md).

## Problem

[vexlum](../../technical/VEXLUM_MCP.md) is one entry point to the backend, but it only runs from a checkout of this repository, and by default inside the `gpu-shell` container. An agent on a machine without them can't use it, even when the app itself is reachable.

## What was measured (2026-12-25)

- `search` and a REST call ran on a plain Python with `jsonschema`, `PyYAML` and `httpx` only. With the app off, the REST call returned `webui_unavailable`. The repository was still on the import path, so this doesn't prove that a package works alone.
- The `tool` actions import `modules.mcp_server`, about 27,000 lines with their imports.
- Without `modules.mcp_server`, the catalog silently gives the older Python tools an empty input schema (`providers/tools.py`, `_legacy_record`).
- `db.schema` and the start of the stdio server import `modules.mcp_server` too. In the normal state they don't run the database setup (`init_db`); it was replaced by a stand-in and never called.
- The running app describes 212 REST operations; the catalog has 151 `api` actions. The difference was not analysed.
- No GitHub workflow runs `tests/vexlum/`.

## Behavior

The standalone program offers the same `search`, `resolve` and `execute`, with the same action ids, envelopes and [tier policy](../../technical/VEXLUM_MCP.md#tier-policy).

| Source | Standalone behavior |
|---|---|
| `api` | Works while the app is reachable |
| `db` | `db.schema` and `db.query` work on a read-only connection when a database is configured. `db.execute` is not available, and neither is its dry run, because that dry run executes the statement before it rolls back |
| `tool` | Listed, not available: these need the full backend |
| `browser` | Listed, not available: these need the Node host |
| `system` | Always works |
| `local` (new, T-6) | Always works, read-only |

An `api` action never turns into a `db` action by itself when the app is off. The two return different data, so the agent chooses.

## Non-goals

- Scoring, tagging or any other model inside the package.
- An embedded database. It would start empty and hold none of the user's library.
- Loading the REST catalog from the running app. The 212 to 151 difference has to be understood first, including which tier an unknown operation gets.
- Publishing to a public package index.
- Changing how vexlum runs from the repository, the Node host or `/mcp/sse`.

## Owner decisions

- **Package form** (2026-12-25): a Python wheel, installed with `uv tool install` or `pipx`. Not a single Windows `.exe`.
- **Local features (T-6)** (2026-12-25): included, after the package works.
- **Name** (2026-12-27): the package is called `synth-photo-engine-mcp`, like `synth-photo-gallery-mcp` in the gallery. The code and the settings keep the name vexlum.

## Acceptance criteria

- **AC-1.** WHEN a pull request changes vexlum THEN a GitHub check runs `tests/vexlum/` and fails if a test fails.
- **AC-2.** WHEN `db.schema` or `db.query` runs, or the stdio server starts, in standalone mode THEN `modules.mcp_server` and the database setup modules are not imported.
- **AC-3.** WHEN standalone vexlum connects to PostgreSQL THEN the session itself is read-only, and a write is refused by PostgreSQL even if the SQL text check let it through.
- **AC-4.** WHEN no database is configured THEN vexlum reports the database as not configured and does not try a default user or password.
- **AC-5.** WHEN `db.execute` is called in standalone mode, dry run included, THEN it returns a clear error and no statement reaches the database.
- **AC-6.** WHEN the catalog is loaded from package data without the repository THEN action ids, tiers and input schemas equal those of the full environment, and a check fails if the packaged catalog is out of date.
- **AC-7.** WHEN standalone and repository vexlum run on the same machine THEN neither reads or overwrites the other's catalog cache.
- **AC-8.** WHEN the app or the database is on or off, in all four combinations, THEN `system.status` reports what is available, and `search` and `resolve` mark each action as available or not with the reason.
- **AC-9.** WHEN an action that is not available is executed THEN the error names what is missing, and `search` still answers within one second when the app and the database are unreachable.
- **AC-10.** WHEN the built package is installed in an empty environment and run outside the repository THEN the stdio server answers `search`, `resolve`, `system.status`, one `api` call and one `db.query` against test services.
- **AC-11.** WHEN the package is built THEN it contains no database setup or migration modules, no model code, and no secrets or local configuration.
- **AC-12.** WHEN vexlum runs from the repository, the Node host or `/mcp/sse` THEN its tools, results and errors are as before, apart from added fields.
- **AC-13.** WHEN neither the app nor a database is reachable THEN the `local` actions read a photo's metadata, read its sidecar, check a configuration file and search a log file, and secret values in the results are masked.
- **AC-14.** WHEN a `local` action gets a path outside the folders the user allowed THEN it is refused, and no `local` action writes a file.
