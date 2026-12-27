---
type: Documentation Index
title: Planning and migrations index
description: Index of database migrations, schema phases, refactors, and model roadmaps under docs/planning/.
resource: docs/planning/INDEX.md
tags: [docs, planning, index]
timestamp: 2026-10-13T00:58:42Z
okf_version: 0.2
---

# Planning & migrations — index

Database migrations, schema phases, refactors, and model roadmaps. **Product / UI specs** that are not yet shipped live under [`../features/planned/INDEX.md`](../features/planned/INDEX.md) (embedding apps, pipeline UI plans, import alignment).

---

## Current next-task documents

The [GitHub Project board](https://github.com/users/synthet/projects/1) is the
canonical queue. These pages describe verified status and dependencies; they do
not replace its priorities or claim work automatically.

| Track | Current continuation |
|---|---|
| Localization / operations | [Root handoff](../../NEXT_STEPS.md): #594 merged; small-species gate fails; live species/cascade activation remains. |
| Scoring inputs | [NEXT-STEPS](scoring-inputs/NEXT-STEPS.md): #573 merged, #569 closed; #568 gallery/representative acceptance and #570 adoption gates remain. |
| Database | [NEXT_STEPS](database/NEXT_STEPS.md): verify migration/reader state before keyword retirement or region-score schema work. |
| Embedding features | [NEXT_STEPS](../features/planned/embeddings/NEXT_STEPS.md): multi-space/PCA shipped; persistence/HDBSCAN, projection job and UI remain proposed. |

## April priority overview (historical planning context)

The tiers below preserve the April planning context. Root TODO is now a board
pointer; do not use these old tiers to reprioritize or select current work.

| Tier | Tracks | Notes |
|------|--------|--------|
| **P0** | Coordination + contracts | Notify gallery on API/schema changes; keep OpenAPI / `API_CONTRACT.md` aligned with `modules/api.py`. |
| **P0** | Database Phase 4–5 | Keyword path coordination with gallery; Phase **5** PG work ([POSTGRES_SCHEMA_OPTIMIZATIONS.md](database/POSTGRES_SCHEMA_OPTIMIZATIONS.md), [DB_STATUS_REPORT.md](database/DB_STATUS_REPORT.md)) — vectors + integrity **high** in that doc. |
| **P1** | Verification + embedding UX | RAW preview manual QA ([TODO.md](../../TODO.md)); embedding API → UI wiring, bidirectional control ([`../features/planned/embeddings/NEXT_STEPS.md`](../features/planned/embeddings/NEXT_STEPS.md), App 08). |
| **P1** | Operator UI | [`../features/planned/ux-ui-implementation-plan.md`](../features/planned/ux-ui-implementation-plan.md) P0/P1 (Quick Start, confirmations, gallery presets). |
| **P2** | Large UI / refactor proposals | [`../features/planned/ui-pipeline-redesign.md`](../features/planned/ui-pipeline-redesign.md) (tab merge); [`../features/planned/import-discovery-alignment.md`](../features/planned/import-discovery-alignment.md) (Import vs Discovery); [CODEBASE_SIZE_REFACTOR_PLAN.md](refactoring/CODEBASE_SIZE_REFACTOR_PLAN.md) (audit-driven LoC checklist); [STACK_CULLING_REFACTOR_PLAN.md](refactoring/STACK_CULLING_REFACTOR_PLAN.md); [REFACTORING_PLAN.md](refactoring/REFACTORING_PLAN.md) (`webui.py` split). |
| **P3** | Setup / research | [WINDOWS_NATIVE_WEBUI_PLAN.md](setup/WINDOWS_NATIVE_WEBUI_PLAN.md); [IQA_MODEL_STACK_UPDATE_PROPOSAL.md](models/IQA_MODEL_STACK_UPDATE_PROPOSAL.md). |

---

## Database

| Document | Description |
|----------|-------------|
| [PHASE4_KEYWORDS_HUB.md](database/PHASE4_KEYWORDS_HUB.md) | **Start here** — index of Phase 4 keyword docs (living vs [archived](../archive/plans/database/INDEX.md)) |
| [PHASE4_KEYWORDS_DEPRECATION.md](database/PHASE4_KEYWORDS_DEPRECATION.md) | Deprecation timeline (`IMAGES.KEYWORDS` → normalized) |
| [PHASE4_STATUS_SUMMARY.md](database/PHASE4_STATUS_SUMMARY.md) | Phase 4 status narrative and timeline |
| [DB_SCHEMA_REFACTOR_PLAN.md](database/DB_SCHEMA_REFACTOR_PLAN.md) | Strategic phase definitions for schema refactor |
| [DB_SCHEMA_REFACTOR_IMPLEMENTATION.md](database/DB_SCHEMA_REFACTOR_IMPLEMENTATION.md) | Implementation guide for schema refactor |
| [FIREBIRD_POSTGRES_MIGRATION.md](database/FIREBIRD_POSTGRES_MIGRATION.md) | Migration plan from Firebird to PostgreSQL + pgvector |
| [NEXT_STEPS.md](database/NEXT_STEPS.md) | Keyword/metadata refactor — remaining steps and verification |
| [DB_VECTORS_REFACTOR.md](database/DB_VECTORS_REFACTOR.md) | Multi-type vectors (pgvector) and optional normalization appendix |
| [DB_STATUS_REPORT.md](database/DB_STATUS_REPORT.md) | PostgreSQL status narrative |
| [POSTGRES_SCHEMA_OPTIMIZATIONS.md](database/POSTGRES_SCHEMA_OPTIMIZATIONS.md) | Phase 5 PostgreSQL optimizations |

## Refactoring

| Document | Description |
|----------|-------------|
| [CODEBASE_SIZE_REFACTOR_PLAN.md](refactoring/CODEBASE_SIZE_REFACTOR_PLAN.md) | Phased checklist from codebase-size audit (files ≥1000 LoC, functions ≥150 LoC) |
| [STACK_CULLING_REFACTOR_PLAN.md](refactoring/STACK_CULLING_REFACTOR_PLAN.md) | Unified Stack + Culling refactor plan |
| [REFACTORING_PLAN.md](refactoring/REFACTORING_PLAN.md) | webui.py modular refactoring plan |
| [db-refactor-decomposition.md](db-refactor-decomposition.md) | Long-range `modules/db.py` decomposition plan |
| [import-phase-enrichment.md](import-phase-enrichment.md) | Spec: enrich indexing/import with cheap file-local fields |

## Models & Scoring

| Document | Description |
|----------|-------------|
| [NEW_MODELS_SUMMARY.md](../NEW_MODELS_SUMMARY.md) | **Overview** — consolidated summary of new/roadmap models and #220 phases |
| [MODEL_RECOMMENDATIONS_PIPELINES.md](../MODEL_RECOMMENDATIONS_PIPELINES.md) | **Canonical** pipeline model roadmap (ARNIQA, DINOv2, SigLIP2; CLIP/OpenCLIP alternate) |
| [IQA_MODEL_STACK_UPDATE_PROPOSAL.md](models/IQA_MODEL_STACK_UPDATE_PROPOSAL.md) | Proposal: Modernize model stack (QPT V2, TOPIQ-NR) |
| [QPT_V2_VALIDATION_GATES.md](models/QPT_V2_VALIDATION_GATES.md) | **QPT V2 shadow validation plan** — Gates 1–3, 5; upstream status; promotion criteria (#185) |
| [CALIBRATION_LAYER_185_STATUS.md](models/CALIBRATION_LAYER_185_STATUS.md) | #185 blockers: anchors, z-score, QPT inference fidelity |
| [SUGGESTED_SCORING_ADJUSTMENTS.md](models/SUGGESTED_SCORING_ADJUSTMENTS.md) | Proposed scoring weight changes |
| [ONNX_CONVERSION_FEASIBILITY.md](models/ONNX_CONVERSION_FEASIBILITY.md) | ONNX export feasibility per model, pros/cons, phased plan (MUSIQ is the hard one) |
| [localization-region-scores-and-backfill.md](localization-region-scores-and-backfill.md) | Bbox vs region-IQA backfill; parallel full-frame vs crop score storage (synthesis) |
| [localization-stage4-slice1-status.md](localization-stage4-slice1-status.md) | Historical #387 slice-1 evidence; current tasks route to the rollout/handoff rather than its superseded branch instructions |
| [single-cuda-stack-decision.md](single-cuda-stack-decision.md) | **#904 decision record (T-6):** the owner's gate decisions (accept pyiqa MUSIQ, MobileNetV2 torch port in the same space, dry-run count before any XMP rewrite) and recommendations: TensorFlow out of the process, image-major with one GPU runner, migration order, and the draft implementation epic E-1 to E-6. |
| [localization-reassessment-2026-11-12.md](localization-reassessment-2026-11-12.md) | **Step back (#856):** the restored goal, requirements R1–R7, drift findings on #694/#851, and the owner decision register D1–D6. Read before the rollout plan. |
| [localization-rollout-plan-2026-11-04.md](localization-rollout-plan-2026-11-04.md) | Current localization plan: the production rule, target workflow against what is built, corrections, phases and action items. |
| [subject-aware-culling-evidence.md](subject-aware-culling-evidence.md) | **Proposal** (evidence, ranker, explainability; idea→issue map vs pipeline streamlining) — region/keypoint/mask-conditioned evidence, code-owned burst ranker, 0.5 s burst split; mapped onto localization Stages 2–7  |
| [af-focus-evidence](af-focus-evidence.md) | Proposal: Nikon AF geometry, eye evidence and shadow evaluation for within-group culling |
| [pipeline-streamlining.md](pipeline-streamlining.md) | Target design with delivered foundations: #594 cascade persistence/gates merged, small-species activation blocked; remaining consumer/storage/fusion gates stay explicit |
| [subject-evidence-model-roles.md](models/subject-evidence-model-roles.md) | Functional requirements for detector, bird/mammal keypoints, subject mask and embedding roles |
| [human-culling-labels.md](human-culling-labels.md) | **In progress** (#415) — stratified, weighted ~300-group human culling label set: blind pick/keep/reject + best frame, `human_labels` schema, evaluation plan; 20/302 done. Mobile collection channel: [human labeling sync specs](../specs/human-labeling-sync/INDEX.md) (#453) |
| [owner-picks-ranking-preregistration.md](owner-picks-ranking-preregistration.md) | **Pre-registered** (#739) — learn within-stack ranking from the owner's export picks: frozen labels, features, pairwise model, leave-one-year-out metrics, baselines and adoption rule |
| [localization-threshold-t-preregistration.md](localization-threshold-t-preregistration.md) | **Draft, owner to accept** (#638) — protocol for choosing the selection confidence threshold T on fresh blind labels, with the count of selections each T would revoke |
| [reference-workflow-improvement-candidates.md](reference-workflow-improvement-candidates.md) | **Proposal** — versioned evidence, uncertainty-aware ranking, editable sequence boundaries, close-call review, calibration, caches, and diagnostics |
| [visual-domain-router.md](visual-domain-router.md) | **Proposal ingest** — multi-label visual domain router + specialist (bird / animal / macro) analysis mapped onto specs 03–06, #423, #424; SR-1 conflict; new: macro focal-plane, generic part model, explicit missingness |
| [bird-species-tag-refresh-plan.md](bird-species-tag-refresh-plan.md) | **Done** (2026-12-27): outdated bird species tags refreshed; 26,775 images classified again, 5,915 got a new tag; result, known limits and exact undo |

## Integrations (research)

| Document | Description |
|----------|-------------|
| [EVERYPIXEL_CORRELATION_STUDY.md](integrations/EVERYPIXEL_CORRELATION_STUDY.md) | Phase 1 harness: UGC vs local IQA Spearman study ([#392](https://github.com/synthet/image-scoring-pipeline/issues/392)); scripts in backend, artifacts in [image-scoring-skills/research/everypixel-correlation/](https://github.com/synthet/image-scoring-skills/tree/main/research/everypixel-correlation) |

Related research (reports): [CLIP_MODELS_CULLING_SCORING_2026-05-23.md](../reports/CLIP_MODELS_CULLING_SCORING_2026-05-23.md), [AUTO_CULLING_ALGORITHMS_RESEARCH_2026-05-23.md](../reports/AUTO_CULLING_ALGORITHMS_RESEARCH_2026-05-23.md).

## Setup (platform)

| Document | Description |
|----------|-------------|
| [WINDOWS_NATIVE_WEBUI_PLAN.md](setup/WINDOWS_NATIVE_WEBUI_PLAN.md) | Plan: Windows-native host (Postgres-era), per-model native GPU / ONNX status, GPU runner option |

## Documentation (wiki)

| Document | Description |
|----------|-------------|
| [docs-review-restructure-reindex.md](docs-review-restructure-reindex.md) | **Planned** — restructure `docs/`, archive VILA, merge duplicates, reindex INDEX.md |

**See also:** [Feature specs (planned)](../features/planned/INDEX.md) · [design/](../design/) mockups · [Main docs index](../INDEX.md)
