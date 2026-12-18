---
trigger: always_on
description: agent-flow is the task queue, not TODO.md. Claim before you start, reference the ticket, and submit for review.
---

# Backlog queue

Tickets live in **agent-flow** (`.agent-flow/`). Older and cross-repository items are on the
[GitHub board](https://github.com/users/synthet/projects/1).

1. **Pick** from `agent-flow ready`. If nothing is ready, ask the owner instead of inventing work.
2. **Claim** it (`agent-flow claim <id>`) before you start.
3. **If blocked**, mark it blocked and say what would unblock it.
4. **Reference** it with `Refs <id>` in commits and the PR. A PR that finishes a GitHub issue also says `Closes #<N>`.
5. **Submit** it with evidence for each criterion and a handoff note. Someone else reviews it.

Never add tasks to `TODO.md`. For work on the GitHub board, follow
[`00-backlog-workflow.md`](../../docs/project/00-backlog-workflow.md).
