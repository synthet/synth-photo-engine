---
trigger: model_decision
description: "Use image-scoring MCP tools for app-level diagnostics, job monitoring, and Gradio debugging"
---

# Vexlum Scoring MCP

When the user asks about **debugging**, **investigating failures**, **database health**, **scoring/tagging/clustering jobs** (batch rows in `jobs`), or **Gradio / WebUI state**, use the image-scoring MCP servers.

## Naming (`is-` = image scoring)

| Prefix | Repo | Default keys |
|--------|------|--------------|
| (none) | backend | **`vexlum`** (old `is-be-mcp` / `is-be-live` are deprecated and start vexlum) |
| **`is-ui-*`** | gallery | **`is-ui-mcp`**, optional **`is-ui-live`** |

User `~/.cursor/mcp.json`: **`github`**, **`synthet-agent-swarm`**, etc. — **not** `vexlum` / `is-ui-*`. Project keys: copy **`mcp.example.json`** → **`.cursor/mcp.json`** in each repo.

## vexlum: search → resolve → execute (default)

**`vexlum`** exposes **`search`**, **`resolve`** and **`execute`** over one catalog: Python tools (`category.tool`), every REST operation (`api.<tag>.<operationId>`), PostgreSQL (`db.schema|query|execute`) and `browser.*`. `dispatch` / `sse_status` are deprecated aliases. Workflow: **`search(query)`** → **`resolve(action_id)`** (schema, tier, example) → **`execute(action_id, arguments)`**. When `search` returns several plausible actions, ask **`jev-rw-systemone`** to pick one (include `none`) before execute. Protocol: `.cursor/skills/jev-mcp/SKILL.md`. On **`unknown_action`**, read `details.suggestions`. Tiers: `read` runs; `write` needs `confirmed=true`; `destructive` needs `VEXLUM_ALLOW_ELEVATED=1` plus a dry-run `confirm_token`. Contract: [docs/technical/VEXLUM_MCP.md](../../docs/technical/VEXLUM_MCP.md); skill: `.cursor/skills/image-scoring-mcp/SKILL.md`.

Gallery: **`is-ui-mcp`** → same **`search`** / **`dispatch`** over gallery actions (`mcp-server/action_registry.json`).

## Backend server keys (default config)

| Server key | Transport | When to use |
|------------|-----------|-------------|
| **`vexlum`** | stdio | **Default** — `search`, `resolve`, `execute` |
| (WebUI `/mcp/sse`) | SSE | Same vexlum tools inside the WebUI process; **`MCP_SSE_PROFILE=full`** (deprecated) for the legacy tool surface |

## Gallery server keys (sibling repo)

| Server key | When to use |
|------------|-------------|
| **`is-ui-mcp`** | **Default** — `search`, `dispatch` over gallery actions |
| **`is-ui-live`** | SSE: live IPC + CDP actions via dispatch when Electron dev is running |

Not in default gallery config: **`is-ui-router`**, **`is-ui-local`**, **`is-ui-api`** (debug entrypoints only).

## Terminology (agents)

**Canonical reference:** [`docs/technical/PIPELINE_TERMINOLOGY.md`](../../docs/technical/PIPELINE_TERMINOLOGY.md).

- **Pipeline stages (user-facing):** Discovery → Inspection → **Quality Analysis** → **Similarity Clustering** → **Tagging**
- **DB `phase_code` values:** `indexing`, `metadata`, `scoring`, `culling`, `keywords`
- **Runs:** UI says **run**; MCP/API still use `job_id` / `get_recent_jobs`

**Before calling**: Check tool schema in `mcps/<server>/tools/<tool>.json`.

## Quick decision tree

- **Unknown which action?** → **`search`** on **`vexlum`**, then **`resolve`**
- **Why did scoring fail?** → `execute("diagnostics.get_error_summary", {})` → `execute("jobs.get_failed_images", {"limit": 20})` (missing scores; not per-job trace)
- **Why did one image fail in a job?** → `execute("jobs.get_image_pipeline_failures", {"file_path": "…"})`
- **Custom SQL** → `execute("db.schema", {})` then `execute("db.query", {"query": "SELECT …"})`
- **Is the system healthy?** → `execute("system.status", {})`, `execute("diagnostics.check_database_health", {})`, `execute("diagnostics.validate_config", {})`
- **Redacted support bundle** → `execute("support.export_debug_bundle", {}, confirmed=True)`
- **A REST endpoint** → `search("…", source="api")` → `resolve` → `execute`
- **Legacy tool name from AGENTS.md** → `resolve("<name>")` returns its vexlum `action_id`
- **Gallery won't start / IPC** → **`dispatch("local.gallery_status", {})`** on **`is-ui-mcp`**; live CDP via **`is-ui-live`** dispatch
- **Gradio in-process debug** → WebUI `/mcp/sse` + `maintenance.execute_code` (`ENABLE_MCP_EXECUTE_CODE=1`, destructive tier)

## High-risk actions (write / destructive tiers)

`execute_code`, `set_config_value`, `run_processing_job`, `process_newly_imported_folders`, `rebase_file_paths`, `prune_missing_files`, `set_image_metadata`, `propagate_tags`, `manage_runners`, `db.execute`, and `POST`/`PUT`/`PATCH`/`DELETE` `api.*` operations. `resolve` shows each one's tier. Run them only when the user asked for the write.

**SSE:** the WebUI `/mcp/sse` mount runs inside the live WebUI process; `execute_code` runs there when enabled.

## Full tool inventory

Legacy tool table from [`modules/mcp_server.py`](../../modules/mcp_server.py): `python scripts/generate_mcp_tool_inventory.py --update-docs docs/technical/MCP_DEBUGGING_TOOLS.md`. vexlum catalog counts: `--update-vexlum-doc`. See [`.agent/mcp_tools_reference.md`](../../.agent/mcp_tools_reference.md), [`.agent/workflows/safe_mcp_diagnostics.md`](../../.agent/workflows/safe_mcp_diagnostics.md).
