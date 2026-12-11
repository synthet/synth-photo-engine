---
type: Feature Spec
title: One CUDA stack per process — implementation
description: Implementation epic that follows the #904 decision record. TensorFlow leaves the WebUI and gpu-shell processes (MobileNetV2 as a torch port in the same embedding space, pyiqa MUSIQ SPAQ/AVA), library ratings change only after a dry-run count, and scoring completeness requires every required model.
resource: docs/specs/single-cuda-stack-impl/spec.md
tags: [specs, memory, scoring, tensorflow, torch, implementation]
timestamp: 2026-12-09T02:00:00Z
okf_version: 0.2
status: proposed
---

# One CUDA stack per process: implementation

**Status:** proposed. **Follows:** [decision record](../../planning/single-cuda-stack-decision.md) (#904 T-6) and the [research spec](../single-cuda-stack/spec.md). Tasks: [tasks.md](tasks.md).

## Problem

The WebUI process peaks at 9.5–9.7 GB RSS while importing. Most of that is TensorFlow MUSIQ, which holds 7.5 GB of the 8.5 GB scoring host ([T-1](../../reports/memory-profile-2026-11-29.md)). Neither framework returns host RAM on unload, so only removing TensorFlow lowers the peak much: a torch-only scoring host is 1.9 GB ([T-2](../../reports/torch-engine-parity-2026-12-07.md)).

## Owner decisions this epic implements (2026-12-08)

- Accept pyiqa MUSIQ SPAQ/AVA. About 3% of star ratings move one star, once, at re-score.
- MobileNetV2 becomes a torch port of the production Keras weights, in the same embedding space.
- No XMP rating rewrite before a dry-run count per folder that the owner reviews.

## Consumers

- Scoring, culling, keywords and similar search in the WebUI and gpu-shell.
- The remote GPU runner (`modules/remote_gpu/`), which uses the same model classes.
- Readers of the default embedding space (`mobilenet_v2_imagenet_gap`): level-1 culling, stacks, similar search, duplicates, projections, MCP similarity, and the gallery's Search page.

## Non-goals

- Rewriting XMP ratings. That waits for the owner's decision after AC-3.
- New embedding spaces or new culling thresholds.
- Batched inference, a different loop order, or GPU phases running at the same time.

## Acceptance criteria

The thresholds are agent recommendations from the decision record. The owner may change them before work starts.

- **AC-1**: WHEN the MobileNetV2 torch port is switched on THEN, against TensorFlow on CPU (the device-independent reference), its embeddings on CPU and on GPU reach cosine ≥ 0.9999 on T-4's 200 photos and on a fresh folder; culling partitions at 0.15 and 0.24 are identical to TensorFlow's on a pinned folder; top-10 similar-search results are identical to TensorFlow-on-CPU's when the port runs on CPU, and on GPU agree with TensorFlow no less than TensorFlow on GPU agrees with TensorFlow on CPU on the same images; the culling and search paths import no TensorFlow; and the comparison with TensorFlow on GPU is reported alongside.
  - *Owner decision 2026-12-11 (af-vbhl9, PR #940):* the reference changed from "the TF model" to TensorFlow on CPU, keeping 0.9999. TensorFlow on GPU does not reproduce itself on CPU at that level (minimum cosine 0.99984 on a 200-photo fresh sample), so the original wording failed for TensorFlow against itself.
- **AC-2**: WHEN the pyiqa MUSIQ engine is switched on THEN scoring runs without importing TensorFlow, SPAQ and AVA scores carry a new `model_version`, parity on T-2's cohort reproduces T-2 (Spearman ≥ 0.98), and the scoring process stays at or below 2.5 GB RSS with all five scorers loaded.
- **AC-3**: WHEN a dry run re-scores a folder with the pyiqa engine THEN a per-folder report lists the star ratings and labels that would change, nothing is written, and the owner's XMP decision is recorded.
- **AC-4**: WHEN AC-1 and AC-2 are the defaults THEN the WebUI and gpu-shell images build without TensorFlow, the fast test subset and Docker inference E2E pass, and the remote GPU runner serves scoring and culling on an sm_120 GPU.
- **AC-5**: WHEN a 1,000+ image import runs on the torch-only stack, with torch VRAM released between phases, THEN peak WebUI RSS and VM free memory are reported against 2026-11-29, and no process is OOM-killed.
- **AC-6**: WHEN an image has a success row for some but not all required scoring models THEN it is reported as incomplete, a rerun scores it, and `finalize_phantom_scores` does not finalize it.

## Gates

| Gate | Consumer outcome protected | Blocks if it fails | Owner |
|---|---|---|---|
| AC-1 parity | The same vectors for culling and search, so stored rows and thresholds stay valid | Removing TensorFlow from culling and search; fallback is the ONNX route (T-4) | owner; threshold recommended |
| AC-2 parity | Composites and star ratings as T-2 measured them | The MUSIQ swap; fallback is a TF child process (T-3) | owner; threshold recommended |
| AC-3 dry run | Star ratings in XMP across the library | Any XMP rewrite | owner decides after the count |

This is the first round on these gates.
