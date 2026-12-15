---
type: Report
title: GPU experiments on the RTX 3070 host — empty_cache, VRAM release, per-model profiles, scoring input variants (2026-12-14)
description: "Exp 1: dropping per-image torch.cuda.empty_cache() makes the 5-model torch scoring stack 12% faster with identical scores; unloading frees 1,286 MiB of VRAM but no host RAM, and malloc_trim returns 10 MB; load, latency, RAM and VRAM for 10 models. Exp 2 (#570): on 30 landscape photos, padding moves MUSIQ-SPAQ and ARNIQA more than JPEG q85 does. Exp 3 and 4 not run."
resource: reports/gpu-experiments-2026-12-14.md
tags: [scoring, torch, vram, memory, performance, gpu, research, report]
timestamp: 2026-12-14T15:00:00Z
okf_version: 0.2
---

# GPU experiments on the RTX 3070 host (2026-12-14)

Research only: nothing under `modules/`, config or the database changes. Ticket `af-hmt0e`.

The runs used the `image-scoring-gpu-shell` container on an RTX 3070 (8 GB), with the GPU runner container idle beside it (about 0.85 GB of VRAM in use before the runs).

Experiment 1 ran on 2026-12-14 at 04:49Z in a session that was paused before it wrote anything up. Its result file survived only in the container's `/tmp`, and is preserved here. On the same day this ticket re-ran the two Exp 1C profiles that had failed, and ran Exp 2.

Result files and the scripts that produced them are in [gpu-experiments-2026-12-14/](gpu-experiments-2026-12-14/).

## TL;DR

- **Per-image `torch.cuda.empty_cache()` costs 12% and buys nothing.**
  - 30 photos through LIQE, TOPIQ-NR, ARNIQA, MUSIQ-SPAQ and MUSIQ-AVA take a median 3.12 s with the call and 2.74 s without it. Six alternating passes were run, and the timing ranges do not overlap.
  - The scores are identical: max absolute difference 0.0.
  - Peak reserved VRAM rises from 1,250 MiB to 1,312 MiB without the call.
- **Unloading the models releases VRAM but not host RAM** (evidence for `af-vgjkd`, T-5).
  - `del` + `gc.collect()` + `empty_cache()` returns 1,286 MiB to the device: free VRAM goes from 5,746 to 7,032 MiB, and reserved drops to 26 MiB.
  - Process RSS stays at 1,970 MB. `malloc_trim(0)` then returns only 10 MB.
  - So releasing host memory between phases needs a process boundary, not an in-process unload.
- **Per-model profile (Exp 1C)**: covers all 10 candidate models; the table is below.
  - Warm latency is 10–25 ms per image for every model except BLIP captioning (161 ms).
  - Each model adds 0.74–1.13 GB of host RSS.
  - SigLIP 2 and BioCLIP 2 hold the most VRAM, at 1.4–1.7 GB.
- **Scoring inputs (Exp 2, #570)**: padding affects MUSIQ-SPAQ and ARNIQA more than JPEG q85 does.
  - On 30 landscape photos, MUSIQ-SPAQ on the inside-fit (unpadded) input against the square padded input gives Spearman 0.83, a mean shift of +3.2 points (0–100 scale) and a worst case of 18.9.
  - For ARNIQA the same comparison gives Spearman 0.74.
  - LIQE and TOPIQ-NR barely move (Spearman ≥ 0.95 in every comparison).
  - This is a small, landscape-only sample. It does not meet #570's EV-AC-1 baseline.
- **Exp 3 (#413 BioCLIP 2 taxon gate) and Exp 4 (D1 detector calibration, student `E2_s42` benchmark) were not run**: their inputs are not on this host (see the end of this report).

## Sample and method

- **Photos**: 30 wildlife renditions (`b0001.jpg`…`b0030.jpg`), all landscape. They were pre-resized to a 512 px long edge, saved as JPEG q85, and staged in the container for Exp 1. Exp 2 used the same 30 source renditions.
- **Exp 1A**: the 5 torch scorers were loaded once in one process.
  - The 30 photos were scored in six alternating passes (B P B P B P) after a 3-photo warm-up.
  - B calls `torch.cuda.empty_cache()` before every photo; P does not.
  - Pass 1 is the reference for score equality.
- **Exp 1B**: process memory (`/proc/self/status`) and CUDA memory were read at four points: before loading, after warm-up, after `del` + `gc.collect()` + `empty_cache()`, and after `malloc_trim(0)`.
- **Exp 1C**: each model ran in its own subprocess, on the 512 px renditions: load, 1 warm-up, then 10 timed photos.
  - CLIP ViT-B/32 and SigLIP 2 failed in the first run, because `transformers` now returns a `ModelOutput` from `get_image_features`.
  - They were re-run with a one-line fix (`pooler_output`). The table shows the second, warm-cache run. Both cold first runs are in the JSON.
- **Exp 2**: four variants of each photo:
  - `square512_jpg85`: the current scoring input, padded to a black square;
  - `inside512_jpg85`: inside-fit, no padding;
  - the same two as PNG.

  The comparisons separate the padding effect (PNG inside against PNG square) from the JPEG effect (PNG against JPEG). Each model scored each variant after 2 warm-up photos.

## Exp 1C: per-model profile

| Model | Load (s) | Warm ms / photo (median, p95) | Host RSS added (MB) | Peak VRAM allocated (MiB) |
|---|---|---|---|---|
| liqe | 6.8 | 20.0, 21.0 | 978 | 636 |
| topiq_nr | 13.5 | 18.9, 109.6 | 1,126 | 266 |
| arniqa | 3.3 | 15.0, 16.6 | 764 | 138 |
| musiq-spaq | 2.4 | 18.2, 21.5 | 929 | 202 |
| musiq-ava | 2.7 | 18.0, 24.1 | 969 | 202 |
| clip_vit_b32 | 54.2 | 12.3, 14.0 | 737 | 589 |
| siglip2_base | 6.9 | 12.5, 13.3 | 957 | 1,448 |
| bioclip_2 | 54.5 | 25.3, 42.4 | 748 | 1,658 |
| blip_base | 19.0 | 161.2, 175.9 | 1,004 | 1,011 |
| bird_detect_v1 | 2.5 | 10.7, 12.6 | 966 | 58 |

Load times include reading from the container's Hugging Face cache. CLIP's 54 s load repeated on a warm second run, so it is not a cold-disk effect. Its cause was not investigated.

## Exp 2: score shift by input variant (Spearman, mean shift, max absolute shift)

| Model | Inside vs square (JPEG) | Padding only (PNG) | JPEG q85 only (square) |
|---|---|---|---|
| liqe | 0.985, +0.13, 0.46 | 0.987, +0.10, 0.46 | 0.990, +0.09, 0.28 |
| topiq_nr | 0.980, +0.015, 0.04 | 0.991, +0.019, 0.04 | 0.955, +0.045, 0.10 |
| arniqa | 0.738, +0.006, 0.11 | 0.761, +0.042, 0.11 | 0.875, +0.009, 0.10 |
| musiq-spaq | 0.830, +3.20, 18.94 | 0.810, +1.38, 10.94 | 0.945, −0.44, 8.03 |
| musiq-ava | 0.922, −0.40, 0.75 | 0.832, −0.41, 1.11 | 0.941, +0.12, 0.51 |

Mean shift is the first variant minus the second, in each model's native scale.

Latency: with JPEG input, the inside-fit variant is 0.4–1.8 ms faster than the square one; PNG input is 1.8–5.4 ms slower than JPEG (decode). The square input peaks 14–29 MiB higher in VRAM.

**Limits.** All 30 photos are landscape, so padding only adds bars at the top and bottom. Portraits, squares, extreme aspect ratios, small subjects and RAW decode routes, all of which #570 EV-AC-1 requires, are not covered. 30 photos also give wide intervals on a Spearman value.

## Exp 3: BioCLIP 2 bird gate on field_eye_v1 (#413, spec 06)

Run on 2026-12-15 on an RTX 4060 Laptop (8 GB) in the same gpu-shell image (torch 2.10.0+cu128, transformers 5.3.0), with `exp3_bioclip_taxon_gate.py` as merged in #962. That GPU also drives a display, so its latency is noisier than the 3070's. Result file: [exp3_results.json](gpu-experiments-2026-12-14/exp3_results.json).

- **Sample:** 152 owner-labelled subjects from `field_eye_v1`: 82 birds and 70 non-birds. The model is used zero-shot, with nothing fitted. This is the vision test set, so a prompt set or threshold chosen from these numbers should be confirmed on other data.
- **Model:** `hf-hub:imageomics/bioclip-2`, loaded in 6.321 s. Median latency 107.19 ms per subject on the crop and 124.39 ms on the full frame.

AUROC, bird against non-bird, by prompt set:

| Prompt set | Crop | Full frame |
|---|---|---|
| common_7 | 0.968 | 0.989 |
| taxonomic_7 | 0.956 | 0.977 |
| spec06_5taxa | 0.921 | 0.945 |
| binary_bird | 0.940 | 0.958 |

`common_7` on the crop, by bird-probability threshold:

| Threshold | Precision | Recall | Non-bird false-positive rate |
|---|---|---|---|
| 0.3 | 0.806 | 0.963 | 0.271 |
| 0.5 | 0.895 | 0.939 | 0.129 |
| 0.7 | 0.949 | 0.902 | 0.057 |
| 0.8 | 0.960 | 0.866 | 0.043 |
| 0.9 | 0.983 | 0.707 | 0.014 |

- **Top-1 rule (bird when the top class is Aves):** precision 0.848, recall 0.951 and non-bird false-positive rate 0.200 on the crop. On the full frame: precision 0.835, recall 0.988 and false-positive rate 0.229.
- **By subject size** (`common_7` AUROC, crop / full frame): small (n 58) 0.949 / 0.999; medium (n 48) 0.952 / 0.968; large (n 46) 1.000 / 0.994.
- **Reading:** `common_7` separates birds best, and the full frame beats the crop on every prompt set. The spec 06 five-taxa prompts are the weakest. On the crop, a threshold near 0.7 keeps recall at 0.90 with a non-bird false-positive rate of about 6%.

## Not run

| Experiment | Purpose | Missing on this host |
|---|---|---|
| Exp 4A | D1 field detector against `bird_detect_v1`: confidence and image-size sweep on the calibration split (134 frames) | `field_eye_calib_v1` and the D1 weights |
| Exp 4B | Student scorer `E2_s42` latency and VRAM against the 5-model stack | The `E2_s42` checkpoint |

The scripts are committed beside the results, so either experiment can run wherever those inputs live. Each takes an input folder and an output path.
