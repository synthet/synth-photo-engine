---
trigger: always_on
description: Core SDLC expectations for all agent work in this repo
---

# SDLC core

Read root **AGENTS.md** first when present; it overrides generic guidance for commands, layout, and boundaries. For session persistence, see **agent-memory** rule (`.agent-memory/memory.md`).

## Execution

- **Unclear requests first.** Name what is ambiguous, and the simpler option if there is one, before coding.
- **Change only what was asked.** Mention unrelated problems or dead code instead of fixing them.
- **Define the check first.** Turn the task into something you can verify, such as a failing test, before looping.
- **Run** the project’s lint and tests (see AGENTS.md) before claiming work is complete; if they cannot run, say why.
- **Do not** commit secrets, API keys, or `.env` files with real credentials.

## Decisions (Jev)

Semantic choices a written rule does not already settle go to Jev MCP **`jev-rw-systemone`**, one batched `jev_system_one` call: how much of a chunk to load (hide / short / long / full), which tool fits, whether a subtask may leave this model, whether a command may run (allow / ask / deny), and how sensitive the files are. Jev returns a typed answer; it does not write code. Deterministic policy runs first, and Jev only tightens it. Omit secrets from `state`. If the server is not connected, follow the written policy and say Jev was not asked. Protocol: [`.cursor/skills/jev-mcp/SKILL.md`](../skills/jev-mcp/SKILL.md).

## Context budget

Reading, searching, and command output dominate an agent's token spend, so keep retrieval bounded:

- Read the lines you need (`offset`/`limit`, `sed -n`), not whole large files; search with `rg -m`/`--max-count` before opening files.
- Run tests quietly first: `pytest -q --tb=short -x`; widen only for the failing test.
- Tail logs and command output (`| tail -n 80`) instead of dumping them.
- When delegating, hand the sub-agent a purpose-built brief (goal, file list, expected output) and ask for a compact result, not a transcript.

## Communication

- Use proper **code citations** when referencing existing code (line-range blocks with path).
- Keep explanations proportional to task complexity.
