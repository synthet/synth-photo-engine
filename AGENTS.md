# Agent instructions: Synth Photo Engine

The Python backend that scores, tags and groups photos. It serves a REST API, a React page at `/ui/` and a small
Gradio operator page at `/app`. This repository owns the database schema.

## Related projects

| Project | Role |
|---------|------|
| `synth-photo-engine` (this) | Scoring engine, REST API, schema authority |
| [`synth-photo-gallery`](https://github.com/synthet/synth-photo-gallery) | Electron desktop app |
| [`synth-photo-design`](https://github.com/synthet/synth-photo-design) | Shared design tokens and UI rules |
| [`synth-photo-vision`](https://github.com/synthet/synth-photo-vision) | Detection models, training and model contracts |

Some container, database and file names still start with `image-scoring-`. They are real names; don't rename them in
passing.

## Architecture

| Path | Role |
|------|------|
| `webui.py`, `launch.py` | Entry points; default port 7860 |
| `modules/api/` | FastAPI routers |
| `modules/phases.py`, `modules/job_dispatcher.py` | Phase definitions and job routing |
| `modules/db_postgres.py`, `migrations/versions/` | Database layer and Alembic migrations |
| `modules/vexlum/`, `mcp-server/` | The `vexlum` MCP server and CLI |
| `frontend/` | React page served at `/ui/` |
| `docs/` | Project wiki |

Pipeline phases are `indexing`, `metadata`, `localization` (off by default), `scoring`, `culling`, `keywords` and
`bird_species` (optional). Labels shown to users differ from the codes: see [`PIPELINE_TERMINOLOGY.md`](docs/technical/PIPELINE_TERMINOLOGY.md).

## Commands

Run any script that imports `modules`, or uses the database or a model, in the `gpu-shell` container, not in the
host's Python.

| Task | Command |
|------|---------|
| Start the app | `docker compose up -d db webui` |
| Start the script container | `docker compose --profile gpu-shell up -d db gpu-shell` |
| Run a script in it | `scripts\batch\docker_gpu_run.bat <script> [args]` |
| Health check | `scripts\batch\docker_gpu_run.bat scripts/doctor.py --no-gpu` |
| Fast tests | `python -m pytest -m "not gpu and not db and not ml" --ignore=tests/test_probe.py` |
| Lint touched Python | `ruff check <paths>` |
| Lint changed docs | `python scripts/ci/okf_lint_changed.py --base origin/master --profile vexlum --fail-on error` |

More: [`.agent/COMMANDS.md`](.agent/COMMANDS.md).

## Tests

- `tests/test_probe.py` is a manual check that writes to the database, so the fast run leaves it out.
- Tests only ever use the `image_scoring_test` database.

### Pytest E2E vocabulary

"E2E" can mean three suites. Ask which one if it isn't clear:

| Suite | Where | Run |
|-------|-------|-----|
| Postgres API | `tests/integration/*_e2e.py` | `pytest tests/integration/ -m postgres` |
| Docker inference | `tests/e2e_docker/` | `docker compose --profile e2e-inference run --rm inference-e2e` |
| Browser | `frontend/e2e/` | `npm --prefix frontend run e2e` |

## Backlog

Tickets live in **agent-flow** (`.agent-flow/`). Pick from `agent-flow ready`, claim before you start, put
`Refs <id>` in commits and the PR, record evidence for each criterion, and submit for an independent review. Older and
cross-repository items are on the [GitHub board](https://github.com/users/synthet/projects/1); a PR that finishes a
GitHub issue also says `Closes #<N>`. Don't add tasks to `TODO.md`.

## Contracts

- Don't invent endpoints, columns, phase codes or config keys. Look them up in
  [`docs/CANONICAL_SOURCES.md`](docs/CANONICAL_SOURCES.md); if a fact isn't there, say it isn't confirmed.
- API, schema and phase changes go to this backend first, then to the gallery:
  [procedure](.agent/workflows/cross_repo_contract_change.md).
- The gallery generates its types from `docs/reference/api/openapi.yaml`, so a changed field affects both projects.

## MCP

`vexlum` is the single entry point: `search`, then `resolve`, then `execute`. Prefer read-only actions. See
[`VEXLUM_MCP.md`](docs/technical/VEXLUM_MCP.md).

## Rules

- **Secrets** live in `secrets.json` or `.env`, which git ignores. Never commit them or put them in `config.json`,
  prompts or logs.
- **Destructive operations** always need confirmation. Other side-effecting operations need it unless the owner's
  standing instructions already authorize them.
- Validate external inputs. Never modify `.git/config`. Never weaken a test to make it pass.
- Change only what was asked, match the surrounding code, and use `logging`, not `print()`, in library code.
- This repository is public. Keep photo inventories, machine paths, host names and private project names out of it.
- Sending files to an external reviewer needs approval, and is review-only.
- The owner keeps a list of restricted terms outside git, in `.agent/local/terminology.md`. Read it if it exists, apply
  it everywhere, and never copy it into a tracked file.

## Agent files

`.cursor/` is the source for commands, skills, agents and rules. Edit there, then run
`python scripts/sync_assistant_trees.py` and commit the generated `.claude/` files with it. The sync doesn't cover
`.agents/rules/`, so update a changed rule there by hand. More:
[`.agent/SAFETY.md`](.agent/SAFETY.md) and [`docs/WIKI_SCHEMA.md`](docs/WIKI_SCHEMA.md).
