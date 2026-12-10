---
type: Documentation Index
title: Guides index
description: Index of operator and environment guides under docs/guides/.
resource: docs/guides/INDEX.md
tags: [docs, guides, index]
timestamp: 2026-08-01T00:00:00Z
okf_version: 0.2
---

# Guides — index

Operator and environment documentation.

| Section | Description |
|---------|-------------|
| [getting-started/](getting-started/) | Scoring guides and simplified CLI |
| [setup/](setup/) | Docker, WSL, GPU, CUDA, environments, deployment |

| Guide | Description |
|-------|-------------|
| [UI_E2E_TESTING.md](UI_E2E_TESTING.md) | Run and extend the UI E2E (Playwright) suite for the `/ui/` SPA: hermetic and live tiers, the fake backend, fail-path proofs, budgets. |
| [UI_E2E_TEST_CATALOG.md](UI_E2E_TEST_CATALOG.md) | Every UI E2E and contract test: what it asserts, its status, and the defects it tracks. |
| [BIRD_CROP_LABELLING.md](BIRD_CROP_LABELLING.md) | Fill the 236-row within-burst verdict set — the bird-crop study's only non-circular ground truth |
| [CULLING_EMBEDDING_BACKFILL.md](CULLING_EMBEDDING_BACKFILL.md) | Backfill culling embeddings (OpenCLIP L/14) and verify coverage |
| [ISOLATED_WEBUI.md](ISOLATED_WEBUI.md) | Run a git ref's WebUI against the e2e database on port 7861 for live checks (interrupt, restart, resume), with a guard that refuses the live database |
| [REMOTE_GPU_RUNNER.md](REMOTE_GPU_RUNNER.md) | Run phase inference remotely with local-service and embedded fallback, bounded uploads, and config checks; host keeps DB/XMP writes |

**See also:** [Main docs index](../INDEX.md) · [Technical reference](../technical/INDEX.md)
