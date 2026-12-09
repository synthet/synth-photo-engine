---
type: Report
title: One CUDA stack per process — decision record (2026-12-08)
description: "#904 T-6: synthesis of T-1 to T-5. TensorFlow leaves the process (pyiqa MUSIQ on torch, MobileNetV2 as a torch port of the production weights), scoring stays image-major with one GPU runner at a time, and library ratings change only after a dry-run count. Records the owner's gate decisions and drafts the follow-up implementation epic (not imported)."
resource: planning/single-cuda-stack-decision.md
tags: [planning, decision-register, memory, scoring, tensorflow, torch, onnx, research]
timestamp: 2026-12-08T23:59:00Z
okf_version: 0.2
status: proposed
---

# One CUDA stack per process — decision record (2026-12-08)

Epic [#904](https://github.com/synthet/image-scoring-pipeline/issues/904), task T-6 (agent-flow `af-3lgoq`), criterion AC-6 of the [research spec](../specs/single-cuda-stack/spec.md). This page records the owner's decisions on the three gates. Everything else is the agent's recommendation for the owner to accept or change when the epic is imported, and each section says which it is. Nothing under `modules/`, config or the database changes here. The work is in the follow-up epic drafted below.

## Recommendation

Following the owner's gate decisions below, the recommendation is to **run one CUDA stack, torch, in every process.** TensorFlow leaves the WebUI and gpu-shell processes:

- MUSIQ SPAQ and AVA move to pyiqa's torch ports.
- MobileNetV2 becomes a torch port of the production Keras weights, so its embedding space stays unchanged.

Scoring stays image-major with one GPU runner at a time. Star ratings in the library change only after a dry-run count that the owner reviews.

Why: TensorFlow MUSIQ is most of the scoring process's host RAM:

- **Today:** 7.5 GB of the 8.5 GB scoring host ([T-1](../reports/memory-profile-2026-11-29.md)).
- **Torch-only:** the same five scorers take **1.9 GB RSS** ([T-2](../reports/torch-engine-parity-2026-12-07.md)).
- **Unloading:** neither framework returns host RAM when a model is unloaded (T-1, [T-5](../reports/scoring-design-2026-12-08.md)).
- **Separate process:** a TF child adds 0.45 GB in total rather than saving any ([T-3](../reports/tf-subprocess-split-2026-12-07.md)).

So removing TensorFlow is by far the largest lever. The next best, unloading each model after its pass, saved about 0.4 GB (T-5).

## Owner decisions on the gates

Recorded 2026-12-08. This is the first round on these gates, and the owner chose the recommended option on each.

| Gate | Evidence | Owner decision |
|---|---|---|
| MUSIQ torch parity | Spearman passes (SPAQ 0.989, AVA 0.993; gate ≥ 0.98). Star ratings fail: 2.8% move one star (CI 1.9–4.0%; gate ≤ 1%), and re-anchoring leaves 1.8%. The gap is per-image scatter, not scale (T-2). | **Accept pyiqa MUSIQ.** About 3% of ratings move one star, once, at re-score, behind the library-rewrite gate. Reasons: a 1.9 GB process, and stored scores already drift further from today's TF recompute (Spearman 0.92–0.96, T-2). |
| MobileNetV2 replacement | A torch port of the production Keras weights reproduces the TF embeddings at minimum cosine 0.999987 (T-2). ONNX Runtime does the same at 0.99998 (T-4). | **Torch port, same space.** Vectors, thresholds and stored rows stay; there is no re-embed and no gallery change. |
| Library rewrite | Any engine change moves composites (T-2). | **Count first.** The implementation epic starts with a dry run that counts rating changes per folder. The owner decides on writing XMP after seeing the count. |

## Engine layout per model

The MUSIQ and MobileNetV2 rows follow the owner's gate decisions. The other rows are recommendations.

| Model | Today | Layout | Evidence |
|---|---|---|---|
| MUSIQ SPAQ, AVA | TF Hub (jax2tf graph), 7.5 GB RSS | pyiqa `musiq-spaq` / `musiq-ava` on torch CUDA (+90 MB RSS, +450 MB VRAM) | T-2 |
| MobileNetV2 (culling level 1, default embedding space) | Keras on TF | Production weights as a torch module | T-2 option A, T-4 |
| LIQE, TOPIQ, ARNIQA | torch | torch, unchanged | T-4: ONNX is equivalent but no lighter on VRAM (per-session arenas) and no faster |
| CLIP, BLIP, SigLIP2, YOLO, BioCLIP 2, OpenCLIP L/14 | torch | unchanged | spec |
| ONNX Runtime | not used | Recommendation: not adopted for the Docker stack. Kept as the route for a native-Windows WebUI: ORT CUDA runs all six scoring and embedding models in 1.27 GB. DirectML cannot run LIQE or MUSIQ. | T-4 |
| TF child process | – | Recommendation: fallback only, if the pyiqa route fails during implementation. Hold one child for the whole scoring phase and shut it down after; add a local-child replay rule. | T-3 |

## Loop, residency and concurrency policy (recommendation)

- **Loop order: image-major, as today.** Model-major is about 4% faster, but a crash leaves every image with partial scores. Production's any-model completeness rule would then skip those images and finalize them from part of the models. Image-major leaves none (T-5).
- **Residency: keep the scoring host resident for a run; release torch VRAM between phases.** Releasing between phases is a change: today no phase releases its models (T-1). torch returns VRAM on release (1.07 GB in T-5) but not host RAM. Once TensorFlow is gone, the resident scoring host is about 1.9 GB instead of 8.5 GB, so keeping it loaded costs little.
- **Concurrency: one GPU runner at a time, as today.** Running scoring and keywords together saved 14% in one run (T-5), but it needs a dispatcher change and adds VRAM pressure on the 8 GB card. Not worth it now.
- **Completeness rule:** before any loop order other than image-major, the scoring completeness check must require every required model, not any one model (`is_image_scoring_complete`, `_find_candidates`, the incomplete-work SQL; T-5).

## Migration order (recommendation)

1. **MobileNetV2 torch port** first. It changes no score and no reader, and it removes TensorFlow from culling and search.
2. **pyiqa MUSIQ** behind a switch, with a new `model_version` on its scores. LIQE's device selection must stop depending on TensorFlow (`MultiModelMUSIQ._setup_gpu`, `scripts/python/run_all_musiq_models.py:925`).
3. **Dry-run rating count** per folder (library-rewrite gate). The owner decides on XMP.
4. **Remove TensorFlow** from the WebUI and gpu-shell images and their requirements, once 1 and 2 are the default. The remote GPU runner uses the same classes, which also removes the TF failure on newer GPUs (#887).
5. **Re-measure** with the T-1 harness during a real import, against the 2026-11-29 peaks: 9.55 GB RSS in the spec's sampler and 9.67 GB in T-1's live trace.

## Follow-up implementation epic (draft, not imported)

The thresholds in "Done when" are agent recommendations. The owner sets them when the epic is imported. Each protects the consumer outcome of the gate it serves: the same vectors for culling and search, scores that rank as T-2 measured, and no OOM during imports.


| ID | Task | Depends on | Done when |
|---|---|---|---|
| E-1 | MobileNetV2 as a torch port of the production Keras weights, behind a switch; default once parity holds | – | Embeddings from the port match TF at cosine ≥ 0.9999 on T-4's 200 photos and on a fresh folder; culling and similar-search results unchanged on a pinned folder; no TensorFlow import on the culling or search path. |
| E-2 | pyiqa MUSIQ SPAQ/AVA engine behind a switch, new `model_version`; LIQE device selection independent of TensorFlow | – | Scoring with the switch on runs without importing TensorFlow; parity on T-2's cohort reproduces T-2 (Spearman ≥ 0.98); scoring process RSS ≤ 2.5 GB with all five scorers. |
| E-3 | Dry-run rating-change count per folder for a re-score with E-2 (no writes) | E-2 | A report per folder of ratings and labels that would change; the owner's XMP decision recorded. |
| E-4 | Remove TensorFlow from the WebUI and gpu-shell images and requirements; the remote GPU runner on the same torch classes | E-1, E-2 | Images build without TensorFlow; fast test subset and Docker inference E2E pass; the runner serves scoring and culling on an sm_120 GPU. |
| E-5 | Release torch VRAM between phases; re-measure an import with the T-1 harness | E-4 | Peak WebUI RSS and VM free memory during a 1,000+ image import reported against 2026-11-29; no OOM kill. |
| E-6 | Scoring completeness requires every required model (optional; needed before any non-image-major order) | – | A partial image is reported incomplete and is neither skipped nor finalized; tests for `is_image_scoring_complete` and `finalize_phantom_scores`. |

Related, already filed: `af-x5yty` (stored 5.2.0 scores and embeddings that do not reproduce; T-2 and T-4 both met it).

## Sources

[Spec](../specs/single-cuda-stack/spec.md) · [tasks](../specs/single-cuda-stack/tasks.md) · [T-1 memory profile](../reports/memory-profile-2026-11-29.md) · [T-2 torch parity](../reports/torch-engine-parity-2026-12-07.md) · [T-3 TF subprocess](../reports/tf-subprocess-split-2026-12-07.md) · [T-4 ONNX engines](../reports/onnx-engines-2026-12-06.md) · [T-5 scoring design](../reports/scoring-design-2026-12-08.md)
