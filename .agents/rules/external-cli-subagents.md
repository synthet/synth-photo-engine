---
trigger: model_decision
description: Use synthet-agent-swarm MCP for external CLI reviews; review-only, no secrets, no raw codex/gemini shell by default.
---

# External CLI sub-agents

External CLI agents (Codex, Gemini, Claude) are **review and tie-breaker** tools. **Cursor remains the primary editor.**

## How to invoke

- Use MCP server **synthet-agent-swarm** tools only:
  - `detect_subagents` — check availability first
  - `run_subagent` — run one review
- Project MCP key (if configured): **`cli-review`** (`../synthet-agent-swarm/agent-orchestrator/dist/index.js`). Cursor may also merge user-level **`synthet-agent-swarm`**; confirm via `SERVER_METADATA.json` (`serverName`: `synthet-agent-swarm`).
- Read tool schemas under `mcps/*/tools/` before calling.

## Do not

- Run `codex exec`, `gemini -p`, or `claude -p` in the integrated terminal **unless the user explicitly asks to bypass the orchestrator**.
- Set `allowWrites: true` on `run_subagent` (rejected in v0.1).
- Pass API keys, tokens, or `.env` content in `task` or `extraContext`.
- Auto-apply patches from external agent output without user approval.

## Workflow

1. `detect_subagents` before the first live run in a session.
2. Prefer `dryRun: true` when validating setup.
3. `run_subagent` with `mode: "review"`, `allowWrites: false`, workspace-relative `files`. When the harness hook did not already deny the call, ask **`jev-rw-systemone`** how sensitive those files are. Restricted files stay out. Protocol: `.cursor/skills/jev-mcp/SKILL.md`. Share one `python scripts/agent_harness/cli.py bundle` across reviewers.
4. Read `outputFile` under `.agent-runs/`; summarize with severity (blocker | high | medium | low | nit).

## Claude

Claude may appear in detection but **execution is stubbed in v0.1** — use Codex or Gemini for live reviews.

## synth-photo-engine

- Never pass `secrets.json`, `.env`, or full `config.json` contents in `task` or `extraContext`.
- Do not include large binaries, model weights, `FirebirdLinux/`, or personal image libraries in `files`.
- External review complements `/pr-ready` and `/critical-commit-audit` — it does not replace them.

## Related

- Skill: `subagent-review`
- Commands: `/check-subagents`, `/run-codex-review`, `/run-gemini-review`, `/run-subagent-review`
- Setup: [docs/technical/EXTERNAL_CLI_REVIEWS.md](../../docs/technical/EXTERNAL_CLI_REVIEWS.md)
- Index: [AGENTS.md](../../AGENTS.md)
