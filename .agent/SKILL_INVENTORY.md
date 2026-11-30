# Agent skill inventory (AST09)

Central list of **first-party** `SKILL.md` files in this repository for governance and periodic review. Aligns with [OWASP Agentic Skills Top 10 — AST09](https://github.com/kenhuangus/agentic-skills-top-10#ast09--no-governance).

**Upstream checklist:** [agentic-skills-top-10/checklist.md](https://github.com/kenhuangus/agentic-skills-top-10/blob/main/checklist.md)

**How to use:** When adding or materially changing a skill, update the **Last reviewed** date and ensure the **Canonical path** row matches [AGENTS.md](../AGENTS.md#agent-skills-source-of-truth-ast10).

## Risk tier (informal, for reviewers)

| Tier | Meaning |
|------|--------|
| **L1** | Read-only or narrow guidance; no destructive defaults |
| **L2** | Instructs shell/WSL, MCP, DB, or git push — high agency; trust repo review |

## Cursor project skills (canonical)

| Skill `name` | Path | Purpose (short) | Risk | Mirror under `.claude/skills/` | Last reviewed |
|--------------|------|-----------------|------|-------------------------------|---------------|
| agent-memory | `.cursor/skills/agent-memory/SKILL.md` | Log/dream/promote + transcript import v2 | L2 | Yes | 2026-06-17 |
| backlog-queue | `.cursor/skills/backlog-queue/SKILL.md` | Cross-repo GitHub Project board contract (claim, transition, file) | L1 | Yes | 2026-10-31 |
| backlog-housekeeping | `.cursor/skills/backlog-housekeeping/SKILL.md` | GitHub Project board hygiene | L2 | Yes | 2026-06-16 |
| backlog-triage | `.cursor/skills/backlog-triage/SKILL.md` | Priority triage of open issues: snapshot + findings, rubric, apply plan; harness `scripts/agent_skills/backlog_triage.py` | L2 | Yes | 2026-09-23 |
| image-scoring-mcp | `.cursor/skills/image-scoring-mcp/SKILL.md` | Compact MCP search/dispatch | L2 | — (Cursor only) | 2026-05-31 |
| backup-db | `.cursor/skills/backup-db/SKILL.md` | Postgres backup workflow | L2 | — (Cursor only) | 2026-04-25 |
| commit-conventions | `.cursor/skills/commit-conventions/SKILL.md` | Conventional Commits / PR titles | L1 | Yes | 2026-04-25 |
| critical-commit-audit | `.cursor/skills/critical-commit-audit/SKILL.md` | High-severity post-commit review; trace paths, PR bar | L2 | Yes | 2026-04-26 |
| imgscore-backend-implementer | `.cursor/skills/imgscore-backend-implementer/SKILL.md` | Scoped backend implementation | L1 | Yes | 2026-04-25 |
| backend-frontend-ui | `.cursor/skills/backend-frontend-ui/SKILL.md` | React `/ui/` SPA, design tokens, Gradio CSS sync | L1 | Yes | 2026-10-31 |
| imgscore-mcp-debug | `.cursor/skills/imgscore-mcp-debug/SKILL.md` | MCP read-only triage | L2 | Yes | 2026-10-17 |
| mcp-debugging-workflow | `.cursor/skills/mcp-debugging-workflow/SKILL.md` | MCP debugging workflow | L2 | Yes | 2026-04-25 |
| security-review | `.cursor/skills/security-review/SKILL.md` | Pre-merge security sanity | L1 | Yes | 2026-04-25 |
| wsl-tf-python-runner | `.cursor/skills/wsl-tf-python-runner/SKILL.md` | WSL / venv / pytest commands | L2 | Yes | 2026-04-25 |
| wsl-environment | `.cursor/skills/wsl-environment/SKILL.md` | WSL2 lifecycle — venv provision, long GPU jobs, recovery, disk | L2 | Yes | 2026-11-29 |
| windows-keep-awake | `.cursor/skills/windows-keep-awake/SKILL.md` | Detached Windows sleep/display lock via SetThreadExecutionState | L2 | — (Cursor only) | 2026-06-21 |
| docs-wiki | `.cursor/skills/docs-wiki/SKILL.md` | Backend docs wiki maintenance | L1 | — (Cursor only; `.agent/skills/docs-wiki` is thin alias) | 2026-05-31 |
| llm-wiki | `.cursor/skills/llm-wiki/SKILL.md` | Shared evidence-bound LLM Wiki via MCP `llmwiki-ro-core` / CLI | L2 | Yes | 2026-09-21 |
| subagent-review | `.cursor/skills/subagent-review/SKILL.md` | External Codex/Gemini review via synthet-agent-swarm MCP | L2 | Yes | 2026-05-26 |
| codebase-size-audit | `.cursor/skills/codebase-size-audit/SKILL.md` | Large-file / long-method read-only audit script + report | L1 | Yes | 2026-06-30 |
| validate-implementation | `.cursor/skills/validate-implementation/SKILL.md` | Per-AC gate via compiled harness `scripts/agent_skills/validate_implementation.py` | L1 | Yes | 2026-07-19 |
| release-bump | `.cursor/skills/release-bump/SKILL.md` | Semver + changelog via compiled harness `scripts/agent_skills/release_bump.py`; LLM fills Unreleased when empty, dirty-tree gate | L1 | Yes | 2026-07-26 |
| threat-modeling-agentic-tools | `.cursor/skills/threat-modeling-agentic-tools/SKILL.md` | MCP/hook/prompt-injection threat modeling | L1 | Yes | 2026-07-01 |
| mcp-server-design | `.cursor/skills/mcp-server-design/SKILL.md` | Safe MCP server design patterns | L1 | Yes | 2026-07-01 |
| eval | `.cursor/skills/eval/SKILL.md` | Task quality signals → agent memory feedback loop | L1 | Yes | 2026-07-01 |
| agent-cli-hub | `.cursor/skills/agent-cli-hub/SKILL.md` | CLI skill router; install tiers, agent-environment, shared references | L1 | Yes | 2026-07-21 |
| agent-search | `.cursor/skills/agent-search/SKILL.md` | rg/grep/ast-grep/fd tool selection + fff + Graphify when connected | L1 | Yes | 2026-07-21 |
| agent-git-workflows | `.cursor/skills/agent-git-workflows/SKILL.md` | git/gh safe status, diff, PR workflows | L2 | Yes | 2026-10-31 |
| agent-data-config | `.cursor/skills/agent-data-config/SKILL.md` | jq/yq/curl config and API inspection | L1 | Yes | 2026-07-25 |
| agent-dev-tooling | `.cursor/skills/agent-dev-tooling/SKILL.md` | WSL pytest, ruff, doctor, docker compose | L1 | Yes | 2026-07-25 |
| agent-platform-tooling | `.cursor/skills/agent-platform-tooling/SKILL.md` | Windows vs WSL2 environment choice | L1 | Yes | 2026-07-04 |
| mcp-code-intelligence | `.cursor/skills/mcp-code-intelligence/SKILL.md` | MCP vs CLI tiers; fff + is-be-mcp + Graphify | L1 | Yes | 2026-07-21 |
| graphify | `.cursor/skills/graphify/SKILL.md` | Graphify MCP (`graphify-be`) + CLI for architecture / connectivity | L1 | Yes | 2026-07-21 |
| karpathy-guidelines | `.cursor/skills/karpathy-guidelines/SKILL.md` | Deliberate coding checklist (pairs with karpathy-coding rule) | L1 | Yes | 2026-07-21 |
| systematic-debugging | `.cursor/skills/systematic-debugging/SKILL.md` | Evidence-first root-cause before guess-and-check fixes | L2 | Yes | 2026-07-21 |
| test-driven-development | `.cursor/skills/test-driven-development/SKILL.md` | Red-green-refactor; fail-first tests | L1 | Yes | 2026-07-21 |
| verification-before-completion | `.cursor/skills/verification-before-completion/SKILL.md` | Fresh command evidence before "done" claims; harness `scripts/agent_skills/verification_before_completion.py` | L1 | Yes | 2026-07-21 |
| skill-authoring | `.cursor/skills/skill-authoring/SKILL.md` | Create/improve Cursor-canonical skills + sync | L1 | Yes | 2026-07-21 |
| commit-and-push | `.cursor/skills/commit-and-push/SKILL.md` | Dry-run-first commit/push harness `scripts/agent_skills/commit_and_push.py` | L2 | Yes | 2026-07-21 |
| deliver-branch | `.cursor/skills/deliver-branch/SKILL.md` | Current branch -> PR -> green CI -> merge -> ff local master; harness `scripts/agent_skills/deliver_branch.py` | L2 | Yes | 2026-09-23 |
| lesson-to-skill | `.cursor/skills/lesson-to-skill/SKILL.md` | Turn session corrections, mistakes, and repetitions into enriched or new assets | L1 | Yes | 2026-07-25 |
| restore-context | `.cursor/skills/restore-context/SKILL.md` | Recover supplied transcript context; reconcile workspace evidence and separate restoration from execution | L1 | Yes | 2026-10-18 |
| resume-task | `.cursor/skills/resume-task/SKILL.md` | Discover prior work across harnesses and prepare an evidence-backed continuation; route supplied-context restoration | L2 | Yes | 2026-10-18 |
| autonomous-run-contract | `.cursor/skills/autonomous-run-contract/SKILL.md` | Metric, budget, revert rule, and stop conditions before an unattended or fanned-out run | L1 | Yes | 2026-07-25 |
| jev-mcp | `.cursor/skills/jev-mcp/SKILL.md` | TypeSafe System One judgments (visibility, tools, route, permissions, security, subgoals) | L2 | Yes | 2026-10-03 |

## Claude Code mirror

Skills listed with **Mirror = Yes** must stay in sync with **`.cursor/skills/<name>/SKILL.md`** (see [AGENTS.md](../AGENTS.md#agent-skills-source-of-truth-ast10)).

## `.agent/skills/` (Cursor; not mirrored to `.claude/skills/`)

| Skill `name` | Path | Purpose (short) | Risk | Last reviewed |
|--------------|------|-----------------|------|---------------|
| backlog-queue | `.agent/skills/backlog-queue/SKILL.md` | Project board contract (Antigravity / generic agent mirror of canonical Cursor skill) | L1 | 2026-10-31 |
| git-changelog | `.agent/skills/git-changelog/SKILL.md` | Git / changelog conventions | L1 | 2026-04-25 |
| image-scoring-mcp | `.agent/skills/image-scoring-mcp/SKILL.md` | MCP tools reference | L2 | 2026-04-25 |
| scoring-pipeline | `.agent/skills/scoring-pipeline/SKILL.md` | Pipeline architecture | L1 | 2026-04-25 |
| webui-dev | `.agent/skills/webui-dev/SKILL.md` | WebUI dev workflow | L1 | 2026-04-25 |
| webui-gradio | `.agent/skills/webui-gradio/SKILL.md` | Gradio UI architecture | L1 | 2026-04-25 |
| docs-wiki | `.agent/skills/docs-wiki/SKILL.md` | Alias → `.cursor/skills/docs-wiki` | L1 | 2026-05-31 |
| jev-mcp | `.agent/skills/jev-mcp/SKILL.md` | Alias → `.cursor/skills/jev-mcp` | L2 | 2026-10-03 |

## Subagents (Cursor / Claude Code)

Project subagents live under **`.cursor/agents/`** (canonical) and are mirrored to **`.claude/agents/`** for Claude Code parity. Same risk-tier convention as skills.

| Subagent `name` | Path | Purpose (short) | Risk | Claude mirror | Last reviewed |
|-----------------|------|-----------------|------|---------------|---------------|
| imgscore-backend-implementer | `.cursor/agents/imgscore-backend-implementer.md` | Scoped backend implementation, minimal diff | L2 | Yes | 2026-05-15 |
| imgscore-mcp-debug | `.cursor/agents/imgscore-mcp-debug.md` | Read-only MCP triage | L1 | Yes | 2026-05-31 |
| critical-commit-audit | `.cursor/agents/critical-commit-audit.md` | High-severity post-commit bug hunt | L2 | Yes | 2026-05-15 |
| pr-ready-hygiene | `.cursor/agents/pr-ready-hygiene.md` | Scoped lint/tests; PR-ready checklist | L2 | Yes | 2026-05-15 |
| wsl-tf-python-runner | `.cursor/agents/wsl-tf-python-runner.md` | WSL / venv / pytest marker resolution | L2 | Yes | 2026-05-15 |
| wsl-environment | `.cursor/agents/wsl-environment.md` | WSL2 lifecycle — provision, detached jobs, recovery | L2 | Yes | 2026-05-30 |
| external-codex-review | `.cursor/agents/external-codex-review.md` | Codex-only external CLI review (MCP) | L2 | Yes | 2026-05-26 |
| external-gemini-review | `.cursor/agents/external-gemini-review.md` | Gemini-only external CLI review (MCP) | L2 | Yes | 2026-05-26 |
| external-cli-reviewer | `.cursor/agents/external-cli-reviewer.md` | Detect + run + panel-style external reviews | L2 | Yes | 2026-05-26 |

## Related repository

**image-scoring-gallery** maintains its own inventory: [../image-scoring-gallery/.agent/SKILL_INVENTORY.md](../image-scoring-gallery/.agent/SKILL_INVENTORY.md) when both repos are sibling checkouts.
