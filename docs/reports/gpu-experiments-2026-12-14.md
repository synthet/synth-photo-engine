---
type: Report
title: GPU experiments on two 8 GB hosts — empty_cache, VRAM release, per-model profiles, scoring input variants, taxon gate, detector calibration (2026-12-14)
description: "Exp 1: dropping per-image torch.cuda.empty_cache() makes the 5-model torch scoring stack 12% faster with identical scores; unloading frees 1,286 MiB of VRAM but no host RAM, and malloc_trim returns 10 MB; load, latency, RAM and VRAM for 10 models. Exp 2 (#570): on 30 landscape photos, padding moves MUSIQ-SPAQ and ARNIQA more than JPEG q85 does. Exp 3 (#413): BioCLIP 2 common-name prompts separate birds from other animals with AUROC 0.968 on crops and 0.989 on full frames. Exp 4: the D1 field detector fires on fewer no-bird frames than bird_detect_v1 at similar recall; the student E2_s42 takes 27.4 ms per photo after a checkpoint-loading fix. Re-run on the RTX 3070 with the merged scripts, Exps 3 and 4 give identical detections and counts; the detectors run 2.4–4.0x faster and the student takes 9.3 ms per photo."
resource: reports/gpu-experiments-2026-12-14.md
tags: [scoring, torch, vram, memory, performance, gpu, research, report]
timestamp: 2026-12-14T15:00:00Z
okf_version: 0.2
---

# GPU experiments on two 8 GB hosts (2026-12-14)

Research only: nothing under `modules/`, config or the database changes. Tickets `af-hmt0e` (Exps 1 and 2), `af-yx7of` (Exps 3 and 4) and `af-xpo1x` (the 3070 re-run of Exps 3 and 4).

The runs used the `image-scoring-gpu-shell` container on an RTX 3070 (8 GB), with the GPU runner container idle beside it (about 0.85 GB of VRAM in use before the runs).

Experiment 1 ran on 2026-12-14 at 04:49Z in a session that was paused before it wrote anything up. Its result file survived only in the container's `/tmp`, and is preserved here. On the same day this ticket re-ran the two Exp 1C profiles that had failed, and ran Exp 2.

Exps 3 and 4 ran later that day on a second host, an RTX 4060 Laptop (8 GB), in the same container image (torch 2.10.0+cu128, transformers 5.3.0), with the scripts as merged at `f5dedc68`. Their inputs exist only on that host. The result files were written there and checked here. Ticket `af-xpo1x` then copied the same inputs here and re-ran both on the 3070 with the scripts as merged at `7f7c670c`; see [3070 re-run of Exps 3 and 4](#3070-re-run-of-exps-3-and-4).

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
- **Exp 3 (#413): BioCLIP 2 separates birds from other animals well, zero-shot.**
  - On 152 labelled subjects (82 birds, 70 other animals), the `common_7` prompt set gives AUROC 0.968 on crops and 0.989 on full frames.
  - At p ≥ 0.7 on crops: precision 0.949, recall 0.902, and 5.7% of non-birds pass.
  - The `binary_bird` and `spec06_5taxa` prompts are worse (AUROC 0.92–0.96). Median 107 ms per crop on the 4060.
  - These subjects are the vision test set: confirm any prompt set or threshold chosen from them on other data.
- **Exp 4A: the D1 field detector fires on far fewer no-bird frames than `bird_detect_v1`, at similar recall.**
  - On 134 calibration frames at 640 px and confidence 0.25, D1 fires on 30 of 78 no-bird frames and v1 on 65. D1 finds 49 of 68 birds, v1 51.
  - At 1280 px and 0.5: 29 against 43 no-bird frames, and 56 against 57 birds.
- **Exp 4B: the merged script loaded no weights.** The checkpoint stores them under the key `model`; this is fixed here. With the weights loaded, the `E2_s42` student takes 27.4 ms per photo at batch 1 and 24.7 ms at batch 8 on the 4060, peaking at 668 MiB.
- **3070 re-run of Exps 3 and 4: same results, 2.4–4.0x faster.**
  - All 48 Exp 4A sweep cells and every Exp 3 count and AUROC are identical to the 4060 run.
  - The detectors take 18.9–22.5 ms per frame at every image size, against 49.6–89.9 ms on the 4060. The student takes 9.3 ms per photo at batch 1, against 27.4 ms.
  - Both scripts exited 0 here.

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

## Exp 3: BioCLIP 2 taxon gate (#413)

`hf-hub:imageomics/bioclip-2`, zero-shot (no fitting), on `field_eye_v1`: 152 owner-labelled subjects, 82 birds and 70 other animals. Each subject was scored twice: on its box crop (padded by 10%) and on the full frame. Each prompt set has one bird prompt among its alternatives. A subject counts as a bird when that prompt's softmax probability over the set passes the threshold, or, for top-1, when it ranks first. AUROC uses the same probability.

| Prompt set | View | AUROC | Top-1: precision / recall / non-birds passing | p ≥ 0.7: precision / recall / non-birds passing |
|---|---|---|---|---|
| common_7 | crop | 0.968 | 0.848 / 0.951 / 20.0% | 0.949 / 0.902 / 5.7% |
| common_7 | full | 0.989 | 0.835 / 0.988 / 22.9% | 0.949 / 0.915 / 5.7% |
| taxonomic_7 | crop | 0.956 | 0.972 / 0.841 / 2.9% | 0.984 / 0.744 / 1.4% |
| taxonomic_7 | full | 0.977 | 1.000 / 0.829 / 0.0% | 1.000 / 0.707 / 0.0% |
| spec06_5taxa | crop | 0.921 | 0.699 / 0.963 / 48.6% | 0.750 / 0.951 / 37.1% |
| spec06_5taxa | full | 0.945 | 0.711 / 0.988 / 47.1% | 0.734 / 0.976 / 41.4% |
| binary_bird | crop | 0.940 | 0.698 / 0.988 / 50.0% | 0.764 / 0.988 / 35.7% |
| binary_bird | full | 0.958 | 0.689 / 1.000 / 52.9% | 0.752 / 1.000 / 38.6% |

Load 6.3 s; median 107 ms per crop and 124 ms per full frame on the 4060. The JSON also breaks each prompt set down by subject size (small, medium, large) and lists the top-1 taxon for each class.

## Exp 4A: D1 field detector against `bird_detect_v1`

On `field_eye_calib_v1`: 134 frames: 78 have no labelled animal, 2 hold only non-bird animals, and the other 54 hold 68 labelled birds. A bird counts as found when a box at or above the threshold overlaps it with IoU ≥ 0.5. A no-bird frame counts against the detector when any box passes the threshold.

| Detector | Image size | Median ms | Peak MiB | Conf 0.25: birds found | Conf 0.25: no-bird frames hit | Conf 0.5: birds found | Conf 0.5: no-bird frames hit |
|---|---|---|---|---|---|---|---|
| bird_detect_v1 | 640 | 50.0 | 58 | 51/68 (0.750) | 65/78 (0.833) | 50/68 (0.735) | 52/78 (0.667) |
| bird_detect_v1 | 960 | 68.0 | 78 | 56/68 (0.824) | 62/78 (0.795) | 56/68 (0.824) | 52/78 (0.667) |
| bird_detect_v1 | 1280 | 53.1 | 105 | 59/68 (0.868) | 56/78 (0.718) | 57/68 (0.838) | 43/78 (0.551) |
| detect_bird_field_d1 | 640 | 63.2 | 68 | 49/68 (0.721) | 30/78 (0.385) | 37/68 (0.544) | 17/78 (0.218) |
| detect_bird_field_d1 | 960 | 49.5 | 87 | 57/68 (0.838) | 45/78 (0.577) | 51/68 (0.750) | 33/78 (0.423) |
| detect_bird_field_d1 | 1280 | 89.9 | 116 | 58/68 (0.853) | 45/78 (0.577) | 56/68 (0.824) | 29/78 (0.372) |

The JSON has all eight thresholds (0.05–0.60). The highest recall is D1 at 1280 px and 0.05, with 63 of 68 birds, but it hits 64 of 78 no-bird frames. Even at 0.6, v1 hits 39–47 of the 78 no-bird frames and D1 11–23. The median latencies (49.55–89.88 ms) are not comparable with Exp 1C, which ran on the 3070 with pre-resized 512 px photos.

## Exp 4B: student scorer `E2_s42`

ConvNeXt-Tiny at a 512 px input, checkpoint `E2_s42/best.pt` (106 MB), on 30 calibration frames after 3 warm-ups.

| Load s | Batch 1 median ms | Batch 1 p95 ms | Batch 8 ms per photo | Peak allocated MiB | Peak reserved MiB |
|---|---|---|---|---|---|
| 12.0 | 27.4 | 36.8 | 24.7 | 668 | 940 |

On the 3070, the five torch scorers take 90.1 ms per photo at batch 1 in total (Exp 1C medians). A fair comparison needs both on the same GPU.

**The merged script loaded no weights.** `E2_s42/best.pt` stores its weights under the key `model`. The script looked for `model_state_dict`, then `state_dict`, then used the whole dict, and loaded it with `strict=False`. So 182 keys were missing and 5 were unexpected, and it timed a randomly initialised network. That first run is kept in the JSON as `exp_4b_as_merged_script_INVALID`; don't use it. The table above comes from a re-run with the key added. The same one-line fix is now in `exp4_d1_calib_and_student.py`, and the re-run loaded with 0 missing and 0 unexpected keys.

## 3070 re-run of Exps 3 and 4

Ticket `af-xpo1x` re-ran both experiments on the RTX 3070 in the same container image, with the scripts as merged at `7f7c670c` (so 4B ran from the committed fix, not a patched copy). The inputs were copied from the second host: the same calibration and test sets and the same three weight files, all 292 files checked by SHA-256. This GPU also drives the desktop display (845 MiB in use before the runs); no other compute job ran. Both scripts exited 0. The result files are `exp3_results_3070.json` and `exp4_results_3070.json`.

**The results don't depend on the GPU.** All 48 Exp 4A sweep cells have the same found-bird, no-bird and other-animal counts as on the 4060. All 8 Exp 3 rows have the same AUROC and the same top-1 and p ≥ 0.7 counts. Peak memory per detector is the same too.

**Exp 4A latency:**

| Detector | Image size | 4060 median ms | 3070 median ms | 4060 ÷ 3070 | 3070 p95 ms | 3070 peak MiB |
|---|---|---|---|---|---|---|
| bird_detect_v1 | 640 | 50.01 | 20.91 | 2.39 | 33.53 | 58 |
| bird_detect_v1 | 960 | 68.05 | 20.37 | 3.34 | 31.25 | 78 |
| bird_detect_v1 | 1280 | 53.06 | 21.74 | 2.44 | 30.52 | 105 |
| detect_bird_field_d1 | 640 | 63.19 | 18.92 | 3.34 | 27.04 | 68 |
| detect_bird_field_d1 | 960 | 49.55 | 19.86 | 2.49 | 33.64 | 87 |
| detect_bird_field_d1 | 1280 | 89.88 | 22.45 | 4.00 | 31.65 | 116 |

On the 3070 the median barely changes with image size (18.92–22.45 ms), so the size-to-size differences on the 4060 are noise, not cost.

**Exp 4B, student `E2_s42`:**

| GPU | Load s | Batch 1 median ms | Batch 1 p95 ms | Batch 8 ms per photo | Peak allocated MiB | Peak reserved MiB |
|---|---|---|---|---|---|---|
| RTX 4060 Laptop | 12.0 | 27.4 | 36.8 | 24.7 | 668 | 940 |
| RTX 3070 | 2.1 | 9.3 | 16.7 | 10.2 | 692 | 958 |

It loaded with 0 missing and 0 unexpected keys. On the same GPU, the student's 9.3 ms per photo compares with 90.1 ms for the five torch scorers together (Exp 1C medians). Both take a 512 px input, but Exp 1C used different photos.

**Exp 3 latency:** median 24.1 ms per crop and 35.1 ms per full frame, against 107.2 and 124.4 ms on the 4060. The 40.5 s load includes the model's first download into this container's cache.

## Limits of Exps 3 and 4

- **Exp 3 used the test set.** `field_eye_v1` is the vision test set. No fitting happened, but choosing a prompt set or threshold from this table is tuning on it.
- **Exp 4A has only 2 frames with non-bird animals only**, so the other-animal false-positive rates in the JSON mean nothing.
- **Latency on the 4060 is noisy.** Its medians jump between image sizes, while the 3070's stay within 18.9–22.5 ms. Both GPUs also drove a display.
- **The 4060's 4B re-run used a patched copy of the script.** That copy differs from the committed script only in the checkpoint-key line. The 3070 run used the committed script itself.
- **The `host` field was corrected by hand.** Both scripts hard-code "RTX 3070". The values corrected or added on the second host are listed under `provenance.edited_fields` in each JSON.
- **Exit codes on the 4060 were not recorded.** The second host reports that all three runs exited 0; its result files don't record it. On the 3070 both scripts exited 0, recorded in each file's `provenance.exit_code`.
- **A third run was reported but not checked.** The second host compared 4A with a run on an RTX 5090 Laptop: 37 of 48 sweep cells matched exactly, and the rest differed by at most one detection. That file is not committed here and was not checked.
