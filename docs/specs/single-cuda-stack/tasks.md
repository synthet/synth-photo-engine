---
type: Feature Spec
title: One CUDA stack per process — research tasks
description: T-1 to T-6 task table and AC traceability for the single-CUDA-stack research epic, imported into agent-flow as af-6fgow.
resource: docs/specs/single-cuda-stack/tasks.md
tags: [specs, memory, scoring, research, tasks]
timestamp: 2026-11-29T00:00:00Z
okf_version: 0.2
status: proposed
---

# Tasks: One CUDA stack per process (research)

Spec: [spec.md](spec.md). Research only: each task is one PR containing a report plus reproducible scripts.

## Traceability matrix

| AC | Tasks | Verification |
|----|-------|--------------|
| AC-1 | T-1 | report + `scripts/research/memory_profile/` rerun |
| AC-2 | T-2 | report + `scripts/research/torch_engine/` rerun |
| AC-3 | T-3 | report + `scripts/research/tf_subprocess/` rerun |
| AC-4 | T-4 | report + `scripts/research/onnx_engines/` rerun |
| AC-5 | T-5 | report + `scripts/research/scoring_design/` rerun |
| AC-6 | T-6 | decision record + owner decision recorded |

## Task table

| ID | Task | Owner role | Files / areas | Depends on | ACs | Verification |
|----|------|------------|---------------|------------|-----|--------------|
| T-1 | Memory measurement harness: per-second RSS (anonymous and file-backed), VM MemAvailable and GPU sampler that survives OOM kills, plus a step profiler (framework import, CUDA context, each model load, first inference); report for the current stack | research | `scripts/research/memory_profile/`, `docs/reports/memory-profile-*.md` | - | AC-1 | Rerun the profiler in gpu-shell with nothing scoring; the report table matches within noise |
| T-2 | Common torch engine: pyiqa musiq-spaq/ava vs TF Hub MUSIQ parity on a pinned cohort (170 timing images + 1,000 random), anchor mapping, composite and star-rating deltas, torch-only stack memory; torch options for the MobileNetV2 space and their reader impact | research | `scripts/research/torch_engine/`, `docs/reports/torch-engine-parity-*.md` | T-1 | AC-2 | Rerun the parity script on the pinned cohort ids; same Spearman and MAE |
| T-3 | Subprocess split: TF models in a separate process (A: localhost gpu-runner via `modules/remote_gpu`; B: spawn worker per batch); per-process RSS and total PSS, IPC overhead, start-up, OOM-kill isolation and resumability, two CUDA contexts on 8 GB | research | `scripts/research/tf_subprocess/`, `docs/reports/tf-subprocess-split-*.md` | T-1 | AC-3 | Rerun the prototype on one folder; the kill test shows parent survival |
| T-4 | ONNX / OpenVINO / native-Windows engines: export and parity for MobileNetV2 (cosine vs stored embeddings), TOPIQ, ARNIQA and LIQE; MUSIQ core time-boxed to 1 day; per-EP host RAM (including per-session memory arenas) and latency (CUDA `use_tf32=0`, DirectML, OpenVINO) vs torch; builds on #404 and #875 | research | `scripts/research/onnx_engines/`, `docs/reports/onnx-engines-*.md` | T-1 | AC-4 | Rerun the export and parity scripts; outcome levels unchanged |
| T-5 | Design overhaul: image-major vs model-major vs micro-batch with reused renditions; model residency and unloading between phases; cost of overlapping GPU phases; resume and finalize semantics per loop order | research | `scripts/research/scoring_design/`, `docs/reports/scoring-design-*.md` | T-1 | AC-5 | Rerun the benchmark on the pinned folder; peak and throughput within noise |
| T-6 | Synthesis and decision record: engine layout per model, loop/residency/concurrency policy, migration order, owner gates; draft the follow-up implementation epic (not imported) | research | `docs/planning/single-cuda-stack-decision.md` | T-2, T-3, T-4, T-5 | AC-6 | Owner decision recorded in the decision record |
