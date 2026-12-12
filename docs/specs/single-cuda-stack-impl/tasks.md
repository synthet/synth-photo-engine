---
type: Feature Spec
title: One CUDA stack per process — implementation tasks
description: T-1 to T-6 task table and AC traceability for the single-CUDA-stack implementation epic (E-1 to E-6 of the #904 decision record).
resource: docs/specs/single-cuda-stack-impl/tasks.md
tags: [specs, memory, scoring, implementation, tasks]
timestamp: 2026-12-09T02:00:00Z
okf_version: 0.2
status: proposed
---

# Tasks: One CUDA stack per process (implementation)

Spec: [spec.md](spec.md). Each task is one PR. T-n here is E-n in the [decision record](../../planning/single-cuda-stack-decision.md).

## Traceability matrix

| AC | Tasks | Verification |
|----|-------|--------------|
| AC-1 | T-1 | parity script + culling and similar-search comparison on a pinned folder |
| AC-2 | T-2 | parity on T-2's cohort + step profiler memory |
| AC-3 | T-3 | dry-run report per folder |
| AC-4 | T-4 | image build + fast subset + Docker inference E2E |
| AC-5 | T-5 | T-1 harness during a real import |
| AC-6 | T-6 | unit tests |

## Task table

| ID | Task | Owner role | Files / areas | Depends on | ACs | Verification |
|----|------|------------|---------------|------------|-----|--------------|
| T-1 | MobileNetV2 as a torch port of the production Keras weights behind a switch, same embedding space; default once parity holds. Pattern: `scripts/research/torch_engine/` (the onnx2torch port) | backend | `modules/clustering.py`, a torch MobileNetV2 module under `modules/`, tests | - | AC-1 | Cosine ≥ 0.9999 against TensorFlow on CPU (the reference, owner decision 2026-12-11, spec AC-1) on T-4's 200 photos and a fresh folder, port on CPU and on GPU; culling identical at 0.15 and 0.24; top-10 search identical on CPU, and on GPU no worse than TF's own GPU-vs-CPU agreement |
| T-2 | pyiqa MUSIQ SPAQ/AVA engine behind a switch, new `model_version`; LIQE device selection no longer depends on TensorFlow (`scripts/python/run_all_musiq_models.py:925`). Pattern: `modules/engines/liqe_model.py`, `modules/engines/topiq_model.py` | backend | `modules/engines/`, `scripts/python/run_all_musiq_models.py`, tests | - | AC-2 | Parity on T-2's cohort (Spearman ≥ 0.98); step profiler RSS ≤ 2.5 GB with all five scorers |
| T-3 | Dry-run rating-change count per folder for a re-score with the pyiqa engine; no writes. Pattern: `scripts/research/torch_engine/parity.py` | backend | `scripts/maintenance/`, tests | T-2 | AC-3 | Per-folder report; owner's XMP decision recorded |
| T-4 | Remove TensorFlow from the WebUI and gpu-shell images and requirements; the remote GPU runner on the same torch classes | backend | `requirements/`, `Dockerfile`, `modules/remote_gpu/` | T-1, T-2 | AC-4 | Images build without TensorFlow; fast subset and Docker inference E2E pass; runner serves scoring and culling on sm_120 |
| T-5 | Release torch VRAM between phases; re-measure an import with the T-1 harness. Pattern: `scripts/research/memory_profile/` | backend | phase runners under `modules/`, `docs/reports/` | T-4 | AC-5 | Peak WebUI RSS and VM free memory against 2026-11-29; no OOM kill |
| T-6 | Scoring completeness requires every required model, not any one: `is_image_scoring_complete`, the incomplete-work SQL and `_find_candidates`. Pattern: `tests/test_phantom_score_finalize.py` | backend | `modules/db_legacy.py`, `modules/phantom_score_finalize.py`, `tests/` | - | AC-6 | Unit tests: a partial image is incomplete, is rescored, and is not finalized |
