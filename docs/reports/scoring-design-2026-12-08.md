---
type: Report
title: Scoring loop order, model residency and overlapping phases (2026-12-08)
description: "#904 T-5: the five production scorers (LIQE, TOPIQ, ARNIQA, MUSIQ SPAQ / AVA) driven image-major, in micro-batches of 8 and 32, and model-major with and without unloading, on 200 prepared renditions. Peak RAM, VRAM and throughput per design, unloading between phases, scoring and keywords at the same time, and what a kill at the half-way point leaves for resume and finalize."
resource: reports/scoring-design-2026-12-08.md
tags: [scoring, musiq, tensorflow, torch, memory, pipeline, resume, research, report]
timestamp: 2026-12-08T21:10:00Z
okf_version: 0.2
---

# Scoring loop order, model residency and overlapping phases (2026-12-08)

Epic [#904](https://github.com/synthet/image-scoring-pipeline/issues/904), task T-5 (agent-flow `af-ubdby`), criterion AC-5 of the [research spec](../specs/single-cuda-stack/spec.md). Research only: nothing under `modules/`, config or the database changes.

## TL;DR

- **Loop order hardly matters for speed or memory.** All five designs scored 200 images at **4.39–4.59 images/s** of model time. The four that keep every model loaded peaked at **8.66–8.84 GB RSS**; model-unload peaked at 8.38 GB. Model-major is about 4% faster than image-major (43.6 s against 45.6 s of model time, sd 0.5–0.6 s).
- **"Micro-batch" here only reorders the loop.** Every design calls `predict(path)` one image at a time; batched inference was not measured. So the finding is that reordering the loop does not change throughput or memory, not that batching does not help.
- **Unloading each model after its pass (model-major) lowers peak VRAM by about 1 GB (1,935 against 2,953 MB) and peak RSS by about 0.4 GB.** torch gives its VRAM back on unload. TensorFlow gives back neither VRAM nor host RAM, which matches [T-1](memory-profile-2026-11-29.md).
- **Releasing models between phases does not lower the peak**, which is set during scoring, before any release. It frees **1.07 GB of VRAM** at the release step and **23 MB of RSS**. By the end of the keywords phase the released run has **633 MB more free memory** and **876 MB less VRAM** than the resident run (one run each).
- **Overlapping scoring and keywords in one process saves 14% of wall time** (91.5 s against 107.0 s run one after the other) for about 0.2 GB more VRAM and no more host RAM (one run). Production never overlaps GPU phases: the dispatcher starts nothing while any runner is busy.
- **Resume is where loop order matters.** Killed half-way, image-major left **0** images with a partial set of model scores. Micro-batch K=8 left **8**. Model-major (with or without unloading) left **all 200**. Under production's completeness rule every partial image counts as scored, so a rerun would skip it and finalize could build its composite from part of the models. Image-major is the only order that is safe with today's code.

## Setup

- 200 photos (T-3's random stratum, [ids.json](tf-subprocess-split-2026-12-07/ids.json)), as T-2's 512 px production renditions prepared in advance. Each model opens the rendition itself; no design shares a decoded image between models.
- One process per run in `image-scoring-gpu-shell` (8 GB laptop GPU, 11.7 GB Docker VM). Every run started only after the GPU (under 700 MB used) and the VM (over 9.5 GB available) had been idle for a sustained period; no other GPU or Docker job ran (coordinated with the other session that shares the GPU). All 26 runs are clean: baseline GPU 228 MB, no swap.
- Production scorers through their own `load()` / `predict(path)`: LIQE, TOPIQ, ARNIQA (torch, CUDA) and SPAQ, AVA (TF Hub MUSIQ through `MultiModelMUSIQ`). Order `liqe, topiq, arniqa, spaq, ava`, so TensorFlow loads last. Finalize is `score_normalization.compute_all` over the five scores, as ResultWorker does, written to a JSONL ledger instead of the database.
- Designs: **image** (for each image, every model, then finalize; today's order), **micro K** (for each batch of K images, every model over the batch, then finalize the batch; K = 8, 32), **model** (every model resident; for each model, every image; finalize at the end), **model-unload** (for each model, load, every image, unload). Three repeats each, interleaved.
- Kill test per design: SIGKILL after 500 of the 1,000 predictions (an OOM stand-in), then a new process resumes from the ledger, skips finished (image, model) pairs and finalizes what it can.
- Phases: scoring (image-major), then culling (MobileNetV2 embeddings, batches of 32), then keywords (CLIP keywords and BLIP captions), with all models kept resident or each phase's models released before the next. Overlap: scoring and keywords in two threads of one process, after the same work run one after the other.

## Throughput and memory per design

Mean ± sd over 3 runs. "Model time" is the time spent inside `predict`; wall time adds loading (and unloading in model-unload).

| Design | Model time s | Images/s (model time) | Wall s | Load s | Peak RSS MB | Peak VRAM MB | Min free VM MB |
|---|---|---|---|---|---|---|---|
| image | 45.57 ± 0.53 | 4.39 | 69.6 ± 5.4 | 23.3 ± 5.0 | 8835 ± 65 | 3003 | 3169 ± 68 |
| micro K=8 | 44.88 ± 0.50 | 4.46 | 67.5 ± 1.7 | 22.0 ± 2.2 | 8728 ± 79 | 2955 | 3272 ± 85 |
| micro K=32 | 43.70 ± 0.59 | 4.58 | 66.4 ± 0.6 | 22.1 ± 0.8 | 8660 ± 200 | 2955 | 3341 ± 196 |
| model | 43.61 ± 0.61 | 4.59 | 65.6 ± 0.9 | 21.1 ± 1.1 | 8809 ± 72 | 2953 | 3191 ± 84 |
| model-unload | 43.94 ± 0.10 | 4.55 | 68.0 ± 1.7 | 20.8 ± 1.6 | 8378 ± 155 | 1935 | 3616 ± 165 |

- Image-major's wall-time sd comes from its first run, the first process of the session (load 29.0 s against 21.0 and 19.8 s later): a cold start, not a property of the design.
- Model time includes each process's first calls. The overlap run, which predicted one image per model before timing, then scored the same 200 images in 29.9 s (6.7 images/s). So about 14–16 s of each design's model time is one-time warm-up (TensorFlow logs XLA compilation on the first calls). This is inferred from the two runs, not timed separately.
- Model-unload, step by step (run 1): after LIQE, TOPIQ and ARNIQA, RSS is 1.9 GB and VRAM 407 MB, because torch returns each model's VRAM on unload (1,115 to 405 MB after LIQE) but keeps the host RAM. SPAQ then takes RSS to 5.9 GB and VRAM to 1.8 GB, and unloading it returns 24 MB of RSS and no VRAM. AVA ends at 8.4 GB RSS and 1.9 GB VRAM. Unloading took 1.6 s in total.

## Unloading between phases

One run each.

| Step | Resident: RSS / VRAM / free VM, MB | Released: RSS / VRAM / free VM, MB |
|---|---|---|
| scoring done | 8821 / 3003 / 3186 | 8682 / 3003 / 3342 |
| scoring models released | – | 8659 / 1937 / 3366 |
| culling done | 7872 / 3003 / 4188 | 7193 / 1937 / 4890 |
| keywords done | 8057 / 4585 / 3834 | 7622 / 3709 / 4467 |
| peak over the run | 8906 RSS, 4585 VRAM | 8713 RSS, 3709 VRAM |

- The release step frees VRAM (1,066 MB, the torch scorers) and almost no host RAM (23 MB), as T-1 found. The 193 MB lower peak is within the 65–200 MB spread between repeats above.
- RSS **falls** by about 950 MB (resident) and 1,490 MB (released) between scoring and the end of culling, though no model is dropped in the resident run. The cause was not investigated, so the later-step differences are not credited to the release alone.
- Phase times are the same either way: scoring 69–72 s, culling 34–35 s, keywords 85–86 s (each including its loads).

## Scoring and keywords at the same time

One run, models loaded and warmed first.

| | Seconds |
|---|---|
| scoring alone, 200 images | 29.9 |
| keywords alone, 200 images | 77.1 |
| one after the other | 107.0 |
| both at once (two threads) | 91.5 |

Overlap saves 15.5 s (14%). Keywords take most of the time, so the saving is bounded by the 29.9 s of scoring. Memory with both loaded: 8.84 GB RSS and 4.57 GB VRAM; while both run, 8.89 GB and 4.80 GB. The production dispatcher runs one runner at a time (`_tick` returns while `_any_runner_busy()`, `modules/job_dispatcher.py:104-122` and `:853`), so this gain would need a dispatcher change.

## Kill at half-way and resume

The kill came after 500 of the 1,000 predictions. "Look complete" applies production's scoring completeness rule (any of spaq, ava, liqe, paq2piq, koniq has a score) to the ledger at the moment of the kill.

| Design | Images started | With all 5 scores | Finalized | Partial | Look complete | Predictions redone on resume | Finalized after resume | Duplicate rows | Resume wall s |
|---|---|---|---|---|---|---|---|---|---|
| image | 100 | 100 | 99 | 0 | 100 | 0 | 200 | 0 | 53.4 |
| micro K=8 | 104 | 96 | 96 | 8 | 104 | 0 | 200 | 0 | 51.5 |
| model | 200 | 0 | 0 | 200 | 200 | 0 | 200 | 0 | 68.3 |
| model-unload | 200 | 0 | 0 | 200 | 200 | 0 | 200 | 0 | 62.0 |

Every resume finished the work exactly once. Ratings after resume match uninterrupted runs, except image 27852. Its general score sits on a star boundary (0.7199 / 0.7201), and it gets 3 stars instead of 4 in 7 of the 15 uninterrupted runs as well. The torch scores for that image are identical in every run. SPAQ takes one of five values between 73.364 and 73.389 from process to process, in every design. This is the TF Hub variation between processes that [T-3](tf-subprocess-split-2026-12-07.md) measured, not a resume effect.

**What each order means for production's resume and finalize** (`master` at `5f7c4bae`):

- **Production writes all of an image's model scores at once.** ResultWorker calls `upsert_image` with the whole result (`modules/pipeline.py:784-791`), which writes every per-model row in one call (`modules/db_legacy.py:6701`, `_write_image_model_scores`). It then sets the image to DONE (`modules/pipeline.py:800-805`). The image went to RUNNING at prep (`modules/pipeline.py:293-297`).
- **A crash leaves the in-flight images in RUNNING**, and a rerun skips RUNNING images (`already_running`, `modules/phases_policy.py:112-115`). Two paths recover them. The dispatcher resets in-flight images of phantom running jobs to `not_started` after a grace period (`dispatcher.stale_phase_grace_sec`, default 120 s; `modules/job_dispatcher.py:180-201`, `modules/db_legacy.py:4368-4388`). The wall-clock reaper marks rows that have been running for more than `database.stale_running_threshold_seconds` (default 3,600 s) as failed (`modules/db_legacy.py:4123-4140`).
- **"Complete" means any canonical model has a score.** NOT_STARTED, FAILED and missing-status images are skipped when their data looks complete (`modules/phases_policy.py:85-110`). For scoring, that means one positive success row from any of spaq, ava, liqe, paq2piq or koniq (`is_image_scoring_complete`, `modules/db_legacy.py:8108-8144`). `finalize_phantom_scores` takes images that are complete by that rule but not finalized (`_find_candidates`, `modules/phantom_score_finalize.py:46-66`). It computes the composite with `compute_all` from whatever per-model rows exist and sets scoring to done (`modules/phantom_score_finalize.py:152-180`).

Consequences:

- **Image-major (today):** a crash loses at most the images in flight, and they hold no partial rows. Safe.
- **Micro-batch K:** if a batch's rows are written per model pass, up to K images hold partial rows (8 at this kill), look complete, are skipped on rerun and can be finalized from partial models. If rows are held until the batch ends, a crash costs up to K images of work but leaves no partial rows.
- **Model-major, with or without unloading:** after the first canonical model's pass, every image in the run looks complete. A crash at any later point means a rerun skips the whole folder, and finalize writes composites without the models that had not run. In this run order LIQE (canonical) is first. With TOPIQ or ARNIQA first, the partial images would look incomplete only until LIQE or MUSIQ had run.
- **Model-major or micro-batch would first need a completeness rule of "every required model present"** in `is_image_scoring_complete`, the incomplete-work SQL and `_find_candidates`.

## Limits

- 200 photos, one machine (8 GB laptop GPU, 11.7 GB VM), one image per `predict` call. Batched inference, which micro-batching would enable, was not measured.
- Within each repeat the designs ran in the same order (image first), so run position may account for part of the 4% model-time gap between image-major and model-major.
- The phases and overlap results are one run each. The RSS drop during culling is unexplained.
- Overlap ran as two threads in one process, which production does not do.
- The kill came at one fixed point (half-way). The ledger stands in for the database: it records each (image, model) score as it is produced, which production does not do for image-major.
- The warm-up estimate comes from comparing two runs, not from per-call timing.
- TF Hub SPAQ varies by up to about 0.03 points between processes. One image near a star boundary flips with it.

## What this means for T-6

- **Keep image-major.** It costs about 4% of model time against model-major, and it is the only order whose crashes are safe with today's completeness and finalize rules.
- **Loop order is not the memory lever.** Peak RAM is set by which models are resident, and TensorFlow MUSIQ holds most of it. The levers are moving MUSIQ to torch ([T-2](torch-engine-parity-2026-12-07.md)) or putting TensorFlow in a child process that can be shut down ([T-3](tf-subprocess-split-2026-12-07.md)).
- **Releasing models between phases is worth doing for VRAM**, which torch returns, and not for host RAM.
- **Overlapping scoring and keywords would save up to the scoring time (14% here)** and would need the dispatcher to run two GPU runners at once. That is a small gain for a concurrency change.

## Reproduce

Scripts: [`scripts/research/scoring_design/`](../../scripts/research/scoring_design/README.md) (`design_bench.py`, `summarize.py` and the driver `run_all.sh`). Data: [summary.json](scoring-design-2026-12-08/summary.json), plus the raw step and per-second rows and the score ledgers in [runs/](scoring-design-2026-12-08/runs/) (ids and numbers only). The driver's log is `runs/run_log.txt`, with start, end, exit codes and idle-gate times; the driver records each exit code before its `date` call. Rebuild the summary with `python scripts/research/scoring_design/summarize.py --runs docs/reports/scoring-design-2026-12-08/runs --log docs/reports/scoring-design-2026-12-08/runs/run_log.txt --out <file>`.
