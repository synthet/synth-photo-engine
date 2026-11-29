---
type: Feature Spec
title: One CUDA stack per process — inference engine and design research
description: Research epic on why the WebUI process runs out of memory while scoring (TensorFlow and torch both on CUDA in one process) and which engine layout and scoring design should replace it.
resource: docs/specs/single-cuda-stack/spec.md
tags: [specs, memory, scoring, tensorflow, torch, onnx, openvino, research]
timestamp: 2026-11-29T00:00:00Z
okf_version: 0.2
status: proposed
---

# One CUDA stack per process: inference engine and design research

**Status:** proposed research epic. No production code changes. **Epic:** #904, agent-flow `af-6fgow`. Tasks: [tasks.md](tasks.md).

## Problem

On 2026-11-28/29, every scoring batch in the 8 GB Docker/WSL VM was killed by the kernel for lack of memory. `/proc/vmstat` counted `oom_kill 32`, and 1,303 newly imported images went unscored until the VM was raised to 12 GB.

With 12 GB, scoring runs. But the WebUI process (`webui.py`) peaked at **9.55 GB RSS: 9.03 GB anonymous heap and 0.37 GB file-backed**, and the VM's free memory fell to 1.73 GB. These figures come from a per-second sampler inside the WebUI container on 2026-11-29.

Causes in the current design:
- **Two CUDA stacks in one process.** TensorFlow serves the MUSIQ SPAQ/AVA scorers (TF Hub, `scripts/python/run_all_musiq_models.py`) and the MobileNetV2 embeddings (`modules/clustering.py`). MobileNetV2 is culling level 1 *and* the default embedding space (`modules/embedding_spaces.py:15`). Every other model is torch: LIQE, TOPIQ, ARNIQA, CLIP, BLIP, SigLIP2, YOLO, BioCLIP 2 and OpenCLIP L/14. TensorFlow also selects the device that LIQE inherits (`MultiModelMUSIQ._setup_gpu`). Once TensorFlow has initialised the GPU it cannot be unloaded.
- **Resident models.** `ScoringRunner.shared_scorer` keeps all five scoring models loaded across runs (`modules/scoring.py:39`).
- **Overlap.** Other runners cache their models too, and GPU phases can overlap: scoring and keywords were seen running together.

Which of these dominates host RAM is **not measured yet**. Existing reports have GPU-allocator peaks only.

## Consumers

- The pipeline owner, running batch imports on the 8 GB-VRAM laptop.
- The scoring, culling, keywords, localization and bird-species phases.
- The remote GPU runner (`modules/remote_gpu/`), which uses the same model classes (#887).
- Readers of the default embedding space: similar search, duplicates, projections, MCP similarity, and the gallery's Search page.
- A possible native-Windows WebUI (`docs/planning/setup/WINDOWS_NATIVE_WEBUI_PLAN.md`).

## Non-goals

- Changing production code, `config.json`, fusion weights or stored scores.
- Re-litigating which models to use for quality, except where an engine swap forces it (SPAQ/AVA parity).
- The resume bug (af-3fi7g) and near-duplicate v2 (image-scoring-skills `isskill-m2ib4`).

## Acceptance criteria

- **AC-1**: WHEN the memory harness runs on the current stack THEN a report gives host RAM (anonymous and file-backed) and VRAM for each step (framework import, CUDA context, each model load, first inference, steady state), plus the live-scoring trace. The figures are reproducible from committed scripts.
- **AC-2**: WHEN pyiqa `musiq-spaq`/`musiq-ava` are compared with TF Hub MUSIQ on a pinned cohort THEN a report gives per-model Spearman and MAE after mapping onto the current anchors, the change in each composite, the number of star-rating changes, and the torch-only stack's memory against AC-1. It also lists torch options for the MobileNetV2 space and what each means for its readers.
- **AC-3**: WHEN TensorFlow models run in a separate process (a localhost runner via `remote_gpu`, or a spawn worker) THEN a report gives per-process RSS and the total PSS across processes (RSS counts shared library pages in every process), per-image IPC overhead, start-up cost, parent survival and resumability when the child is OOM-killed, and VRAM use with two CUDA contexts.
- **AC-4**: WHEN ONNX exports are tried for MobileNetV2, TOPIQ, ARNIQA and LIQE (MUSIQ core time-boxed) THEN a per-model table gives the outcome level (exportable, runnable, equivalent, replaceable) and per-EP host RAM and latency for CUDA (`use_tf32=0`), DirectML and OpenVINO, measured against the torch equivalents, including each session's own memory arena (one runtime does not merge weights or arenas across sessions).
- **AC-5**: WHEN image-major, model-major and micro-batch scoring are measured with prepared renditions reused THEN a report gives peak RAM and throughput per design, the gain from unloading models between phases, the cost of overlapping GPU phases, and the resume/finalize consequences of each loop order.
- **AC-6**: WHEN AC-2 to AC-5 are complete THEN a decision record recommends the engine layout per model, the loop/residency/concurrency policy and the migration order. The owner's decisions on the gates are recorded and a follow-up implementation epic is drafted.

## Gates (owner decisions, drafted per `.claude/rules/spec-and-planning.md`)

| Gate | Consumer outcome protected | Blocks if it fails | Owner decision |
|---|---|---|---|
| MUSIQ torch parity (AC-2) | `score_general` / `score_aesthetic`, star ratings written to XMP, culling keepers | A drop-in torch SPAQ/AVA; the alternative is to re-score and re-anchor | Thresholds. Proposed: Spearman ≥ 0.98 per model and ≤ 1% of star ratings changed. Report the interval, not only pass/fail. |
| MobileNetV2 replacement (AC-2, AC-4) | Level-1 stacks and every default-space reader | Removing TensorFlow from culling and search | Keep the space via ONNX, or move to a new space, which needs new thresholds and a cross-repo change |
| Library rewrite | Star ratings in XMP across the library | Any path that changes composites | Whether rating changes may be written to XMP, after a dry-run count |

This is the first round on these gates; no earlier amendments exist.

## Evidence to build on

- `docs/reports/scoring-loop-ordering-2026-10-05.md` (static loop review)
- `docs/reports/timing-baseline-2026-10-18.md` (latency and GPU peaks)
- `docs/planning/models/ONNX_CONVERSION_FEASIBILITY.md` (#404)
- `docs/reports/windows-native-onnx-runtime-spike-2026-11-15.md` (#875, #878)
- `docs/reports/model-suitability-audit-2026-10-25.md` and `docs/reports/model-selection-findings-2026-10-02.md` (SPAQ/AVA are not redundant)
- `docs/reports/CULLING_MODEL_RECOMMENDATION_2026-05-29.md` (torch culling towers; thresholds do not transfer)
- pyiqa 0.1.16 in the WebUI image ships `musiq-spaq`, `musiq-ava`, `topiq_iaa`, `laion_aes`, `nima*` and `qalign` (checked 2026-11-29).

## Working rules for every task

- Research only. Prototypes go in `scripts/research/<track>/` and are not wired into production.
- Do not run gpu-shell work while WebUI scoring is running. Monitor through the WebUI REST API.
- Reports are OKF docs under `docs/reports/`, listed in `docs/reports/INDEX.md` and logged in `docs/log.md`.
