---
type: Feature Spec
title: Standalone vexlum — tasks
description: T-1 to T-6 task table and AC traceability for the standalone vexlum package.
resource: docs/specs/vexlum-standalone/tasks.md
tags: [specs, mcp, cli, vexlum, packaging, tasks]
timestamp: 2026-12-25T00:00:00Z
okf_version: 0.2
status: proposed
---

# Tasks: Standalone vexlum

Spec: [spec.md](spec.md). Each task is one PR.

## Traceability matrix

| AC | Tasks | Verification |
|----|-------|--------------|
| AC-1 | T-1 | a deliberately failing test makes the check fail |
| AC-2, AC-3, AC-4, AC-5 | T-2 | unit tests + the `image_scoring_test` database |
| AC-6, AC-7 | T-3 | catalog comparison and sync check |
| AC-8, AC-9 | T-4 | the four on/off combinations |
| AC-10, AC-11, AC-12 | T-5 | installed package outside the repository |
| AC-13, AC-14 | T-6 | unit tests on temporary files |

## Task table

| ID | Task | Owner role | Files / areas | Depends on | ACs | Verification |
|----|------|------------|---------------|------------|-----|--------------|
| T-1 | Run the vexlum tests on every pull request that changes vexlum. Pattern: the `backend-pytest-fast` job in `.github/workflows/backend-tests.yml` | backend | `.github/workflows/`, `requirements/requirements_ci.txt` | - | AC-1 | The check passes on the PR, and fails on a temporary commit with a failing test |
| T-2 | Give vexlum its own read-only database path for standalone mode: direct `information_schema` query with the same result shape, a read-only session, no default credentials, `db.execute` refused. Pattern: `run_query` in `modules/vexlum/executors/sql.py` | backend | `modules/vexlum/executors/sql.py`, `modules/vexlum/mcp_stdio.py`, `tests/vexlum/` | T-1 | AC-2, AC-3, AC-4, AC-5 | Tests list the imported modules; a write on `image_scoring_test` is refused by PostgreSQL |
| T-3 | Generate the catalog in the full environment and load it as package data, with a sync check and a separate cache. Covers every lookup of repository files, including `webui.lock`. Pattern: `--check-vexlum-doc` in `scripts/generate_mcp_tool_inventory.py` | backend | `modules/vexlum/catalog.py`, `modules/vexlum/providers/`, `modules/vexlum/executors/rest.py`, `modules/mcp/catalog.py`, `modules/mcp/actions/registry.py`, `scripts/generate_mcp_tool_inventory.py`, `tests/vexlum/` | T-1 | AC-6, AC-7 | The packaged and the full catalog are equal; the sync check fails after a changed tier |
| T-4 | Detect the app and the database with a short cached probe, and show availability in `system.status`, `search`, `resolve` and errors. Added fields only. Pattern: `_status` in `modules/vexlum/service.py` | backend | `modules/vexlum/service.py`, `modules/vexlum/executors/`, `docs/technical/VEXLUM_MCP.md`, `tests/vexlum/` | T-2, T-3 | AC-8, AC-9 | Tests for the four on/off combinations, and the time of a search with both unreachable |
| T-5 | Build the package with a `vexlum` command for the MCP server and the CLI, test the installed package outside the repository, and document installation and MCP registration. Pattern: `main` in `modules/vexlum/cli.py` | backend | `packaging/synth-photo-engine-mcp/`, `modules/vexlum/cli.py`, `.github/workflows/`, `docs/technical/VEXLUM_MCP.md`, `tests/vexlum/` | T-4 | AC-10, AC-11, AC-12 | CI installs the built package in an empty environment outside the checkout and runs the real stdio server; the list of packaged files is checked |
| T-6 | Add read-only `local` actions that need neither the app nor a database: photo metadata, sidecar, configuration check, log search. Pattern: `modules/vexlum/providers/system.py`, `modules/mcp/actions/path_safety.py` | backend | `modules/vexlum/providers/`, `modules/vexlum/executors/`, `docs/technical/VEXLUM_MCP.md`, `tests/vexlum/` | T-5 | AC-13, AC-14 | Tests on temporary files, never on real photos; a missing exiftool gives a clear error |
