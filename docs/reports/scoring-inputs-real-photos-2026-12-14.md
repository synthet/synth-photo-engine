---
type: Report
title: Scoring-input variants on stratified real library photos (2026-12-14)
description: "Exp 2b (#570): on 61 seeded real library photos (27 landscape, 29 portrait, 5 square; 26 NEF, 35 JPEG; 0 extreme-aspect found), removing black square padding moves MUSIQ-SPAQ and ARNIQA most — and affects portraits more than landscapes on MUSIQ-SPAQ (Spearman 0.570, mean +5.48), LIQE (0.879) and MUSIQ-AVA (0.787). Switching NEF decode from embedded preview to rawpy lowers every model's mean score (MUSIQ-SPAQ Spearman 0.641, mean -4.09; LIQE 0.852, mean -0.47), runs 2.26x slower per NEF (984.1 vs 467.5 ms median), and fails on 4 of 30 sampled NEFs with LibRawFileUnsupportedError."
resource: reports/scoring-inputs-real-photos-2026-12-14.md
tags: [scoring, scoring-inputs, raw-decode, torch, gpu, research, report]
timestamp: 2026-12-15T03:30:00Z
okf_version: 0.2
---

# Scoring-input variants on stratified real library photos (2026-12-14)

Research only, for [#570](https://github.com/synthet/synth-photo-engine/issues/570). Nothing under `modules/`, config or the database changes. Ticket `af-wqe0r`.

This extends Experiment 2 of [gpu-experiments-2026-12-14](gpu-experiments-2026-12-14.md) (30 landscape renditions) with the strata the earlier run lacked: portrait and square photos, NEF and JPEG sources, an embedded-preview versus `rawpy` decode-route comparison on NEFs, and GPU latency, peak VRAM and decode timing on an RTX 3070 (8 GB) in `image-scoring-gpu-shell`.

Script, result JSON and table printer: [`scoring-inputs-real-photos-2026-12-14/`](scoring-inputs-real-photos-2026-12-14/) (`exp2b_real_photos.py`, `exp2b_results.json`, `exp2b_tables.py`). `python exp2b_tables.py exp2b_results.json` re-checks all 75 comparison cells against `photos[]` (0.0 max error) and prints every table below.

## TL;DR

- **Padding moves MUSIQ-SPAQ and ARNIQA most, and hits portraits harder than landscapes.**
  - Comparing `inside512_jpg85` against the current `square512_jpg85` input across all 61 photos gives Spearman 0.657 for `musiq-spaq` (mean +3.40, max 18.17) and 0.659 for `arniqa` (mean +0.011, max 0.126).
  - On portraits (n=29), `musiq-spaq` drops to Spearman 0.570 (+5.48 mean, 14.47 max) against 0.806 on landscapes (n=27). `liqe` drops from 0.982 (landscape) to 0.879 (portrait, max 1.12), and `musiq-ava` drops from 0.911 to 0.787.
  - On `arniqa`, combining orientations degrades overall padding-only Spearman to 0.437 even though landscape is 0.602 (+0.064 mean) and portrait is 0.784 (+0.004 mean), because padding shifts landscape and portrait scores by different amounts.
  - On square photos (n=5), `inside512` and `square512` are byte-equivalent in geometry and give identical scores across all 5 models (Spearman 1.000, shift 0.0).
- **JPEG q85 versus PNG is smaller than padding for four models, but larger than padding for `topiq_nr`.**
  - On `square512_png` vs `square512_jpg85`, `topiq_nr` gives Spearman 0.903 (portrait 0.847, mean +0.047, max 0.103), compared with 0.957 for padding only.
  - The other four models stay at Spearman 0.817–0.976 overall (`liqe` 0.976, `musiq-ava` 0.970, `musiq-spaq` 0.930, `arniqa` 0.817).
- **RAW decode route (`rawpy` vs production embedded preview) is a large, systematic negative shift and costs 2.26× the decode time.**
  - Across all 26 NEFs, `rawpy` scores lower on average on every model: `musiq-spaq` Spearman 0.641 (−4.09 mean, 16.59 max), `arniqa` 0.711 (−0.021), `topiq_nr` 0.813 (−0.041; 0.587 on the 12 landscape NEFs), `liqe` 0.852 (−0.47, 1.69 max), `musiq-ava` 0.900 (−0.09).
  - Median decode time on NEFs is 467.5 ms on production (`raw_jpgfromraw`) against 984.1 ms on `rawpy.postprocess` (per-NEF ratio median 2.26×). Four of 30 sampled NEFs failed `rawpy` decode with `LibRawFileUnsupportedError`.
- **GPU inference cost barely changes with geometry; PNG adds 3.2–4.0 ms per photo.**
  - `inside512_jpg85` is 0.36–1.86 ms faster at the median than `square512_jpg85` across the 5 models; `square512_png` is 3.19–4.01 ms slower than `square512_jpg85`. Peak allocated VRAM is unchanged across variants for every model (158–658 MiB).

## Sampling, exclusions and method

- **Library scan (read-only):** seeded shuffle (`seed=570`) over 26,076 listed photos (25,677 NEF, 399 JPEG). Every JPEG (399) and the first 3,000 NEF headers were measured (`sampling_s = 200.1`, 0 unreadable headers, 0 between-strata aspect ratios).
- **Strata definitions** (upright aspect ratio `r = width / height`):
  - `portrait`: `r <= 0.85` (189 JPEG, 137 NEF seen in scan)
  - `square`: `0.90 <= r <= 1.11` (5 JPEG, 0 NEF seen)
  - `landscape`: `1.20 <= r < 1.90` (205 JPEG, 2,863 NEF seen)
  - `extreme`: `r >= 1.90` or `r <= 0.53` (**0 seen** across all 399 JPEGs and 3,000 scanned NEFs)
- **Sampled vs scored:** up to `per_cell = 15` photos per `(stratum, source)` cell yielded 65 candidates (15 each for `landscape/jpg`, `landscape/nef`, `portrait/jpg`, `portrait/nef`, plus all 5 `square/jpg`).
- **Exclusions:** **4 NEFs** (3 landscape, 1 portrait) failed decode with `LibRawFileUnsupportedError` during `rawpy.postprocess` (their headers opened in `sample()`, and `exp2b_real_photos.py` excludes any candidate whose decode block raises). No JPEG failed.
- **Final scored cohort:** **61 photos** — 27 landscape (12 NEF, 15 JPEG), 29 portrait (14 NEF, 15 JPEG), 5 square (5 JPEG); camera folders `DJI` (18), `D90` (15), `Z6ii` (13), `Z8` (10), `D300` (5). Production routes: `direct` (35 JPEGs) and `raw_jpgfromraw` (26 NEFs).
- **Variants:** each photo was decoded via `modules.thumbnails.open_oriented_rendition_for_ml` and saved as `square512_jpg85` (current production black-padded 512×512 JPEG q85), `inside512_jpg85` (unpadded inside-fit 512 px long edge, JPEG q85), `square512_png`, and `inside512_png`. Each NEF was additionally decoded with `rawpy.postprocess(use_camera_wb=True, bright=1.0, user_sat=None)` and saved as `square512_jpg85_rawpy`.
- **Models & run:** the 5 torch scorers via `pyiqa` (`liqe`, `topiq_nr`, `arniqa`, `musiq-spaq`, `musiq-ava`), fp32, batch size 1, 2 warm-up photos per model, CUDA-synchronised timing. Exit code **0**; **0 inferences failed**.
- **Privacy:** photo identities are 12-character SHA-1 prefixes of relative paths (`photos[].id`) with top-level camera folder only; no file names, machine paths or images are stored.

## Decode times

| Group | n | Median ms | p95 ms | Min–max ms |
|---|---|---|---|---|
| Production (all scored) | 61 | 434.2 | 625.4 | 121.1–1607.4 |
| Production JPEG (`direct`) | 35 | 201.3 | 606.9 | 121.1–625.4 |
| Production NEF (`raw_jpgfromraw`) | 26 | 467.5 | 628.2 | 419.3–1607.4 |
| rawpy NEF (`postprocess`) | 26 | 984.1 | 2333.4 | 828.8–2595.6 |

Per-NEF `rawpy / production` ratio: median **2.26×** (range 0.53×–4.52×).

## Score shifts by model and stratum

Each cell reports `Spearman, mean shift (a − b), max |shift|` in each model's native scale (`liqe` ~1–5, `topiq_nr` 0–1, `arniqa` 0–1, `musiq-spaq` 0–100, `musiq-ava` ~1–10). Pair order `(a, b)`:
- **Inside vs square (JPEG):** `inside512_jpg85` − `square512_jpg85`
- **Padding only (PNG):** `inside512_png` − `square512_png`
- **JPEG q85 only (square):** `square512_png` − `square512_jpg85`
- **Decode route (NEF):** `square512_jpg85_rawpy` − `square512_jpg85`

### All scored photos (n=61; NEF n=26)

| Model | Inside vs square (JPEG) | Padding only (PNG) | JPEG q85 only (square) | Decode route (rawpy vs prod, NEF) |
|---|---|---|---|---|
| liqe | 0.930, +0.19, 1.12 | 0.922, +0.15, 0.84 | 0.976, +0.10, 0.46 | 0.852, −0.47, 1.69 |
| topiq_nr | 0.948, +0.019, 0.053 | 0.957, +0.021, 0.045 | 0.903, +0.047, 0.103 | 0.813, −0.041, 0.098 |
| arniqa | 0.659, +0.011, 0.126 | 0.437, +0.030, 0.179 | 0.817, +0.026, 0.090 | 0.711, −0.021, 0.077 |
| musiq-spaq | 0.657, +3.40, 18.17 | 0.699, +2.40, 17.99 | 0.930, +0.01, 4.99 | 0.641, −4.09, 16.59 |
| musiq-ava | 0.839, −0.27, 0.81 | 0.821, −0.26, 0.78 | 0.970, +0.09, 0.41 | 0.900, −0.09, 0.39 |

### Landscape (n=27; NEF n=12)

| Model | Inside vs square (JPEG) | Padding only (PNG) | JPEG q85 only (square) | Decode route (rawpy vs prod, NEF) |
|---|---|---|---|---|
| liqe | 0.982, +0.13, 0.61 | 0.968, +0.13, 0.71 | 0.985, +0.09, 0.46 | 0.930, −0.49, 1.35 |
| topiq_nr | 0.943, +0.020, 0.053 | 0.977, +0.024, 0.045 | 0.904, +0.048, 0.103 | 0.587, −0.046, 0.098 |
| arniqa | 0.605, +0.027, 0.126 | 0.602, +0.064, 0.179 | 0.926, +0.009, 0.042 | 0.860, −0.016, 0.068 |
| musiq-spaq | 0.806, +1.79, 18.17 | 0.872, +1.21, 17.99 | 0.966, −0.29, 3.74 | 0.762, −5.07, 16.59 |
| musiq-ava | 0.911, −0.40, 0.81 | 0.919, −0.39, 0.78 | 0.966, +0.10, 0.41 | 0.860, −0.15, 0.39 |

### Portrait (n=29; NEF n=14)

| Model | Inside vs square (JPEG) | Padding only (PNG) | JPEG q85 only (square) | Decode route (rawpy vs prod, NEF) |
|---|---|---|---|---|
| liqe | 0.879, +0.28, 1.12 | 0.867, +0.18, 0.84 | 0.985, +0.13, 0.41 | 0.824, −0.46, 1.69 |
| topiq_nr | 0.944, +0.021, 0.041 | 0.950, +0.022, 0.038 | 0.847, +0.051, 0.092 | 0.851, −0.037, 0.086 |
| arniqa | 0.736, −0.002, 0.051 | 0.784, +0.004, 0.045 | 0.865, +0.036, 0.090 | 0.776, −0.026, 0.077 |
| musiq-spaq | 0.570, +5.48, 14.47 | 0.542, +3.93, 11.89 | 0.905, +0.30, 4.99 | 0.565, −3.25, 14.05 |
| musiq-ava | 0.787, −0.20, 0.56 | 0.710, −0.18, 0.55 | 0.953, +0.07, 0.27 | 0.886, −0.05, 0.31 |

### Square (n=5; NEF n=0)

| Model | Inside vs square (JPEG) | Padding only (PNG) | JPEG q85 only (square) | Decode route (rawpy vs prod, NEF) |
|---|---|---|---|---|
| liqe | 1.000, 0.00, 0.00 | 1.000, 0.00, 0.00 | 0.800, −0.10, 0.22 | — |
| topiq_nr | 1.000, 0.000, 0.000 | 1.000, 0.000, 0.000 | 0.800, +0.024, 0.041 | — |
| arniqa | 1.000, 0.000, 0.000 | 1.000, 0.000, 0.000 | 1.000, +0.067, 0.086 | — |
| musiq-spaq | 1.000, 0.00, 0.00 | 1.000, 0.00, 0.00 | 1.000, −0.10, 2.64 | — |
| musiq-ava | 1.000, 0.00, 0.00 | 1.000, 0.00, 0.00 | 1.000, +0.12, 0.18 | — |

The landscape numbers reproduce the pattern from Experiment 2 ([gpu-experiments-2026-12-14](gpu-experiments-2026-12-14.md)): `liqe` and `topiq_nr` stay above Spearman 0.94 on landscape padding comparisons, while `arniqa` and `musiq-spaq` shift substantially. Adding portraits reveals that pillarboxed black bars degrade `musiq-spaq` (0.570), `liqe` (0.879) and `musiq-ava` (0.787) considerably more than letterboxed bars do on landscapes.

## GPU inference latency and peak VRAM

RTX 3070 (8 GB) in `image-scoring-gpu-shell`, fp32, batch size 1, 2 warm-up images per model. All non-rawpy variants are `n=61`; `square512_jpg85_rawpy` is `n=26`.

| Model | `square512_jpg85` | `inside512_jpg85` | `square512_png` | `inside512_png` | `square512_jpg85_rawpy` (n=26) | Peak VRAM (MiB) |
|---|---|---|---|---|---|---|
| liqe | 19.45 / 20.76 | 19.09 / 20.14 | 22.94 / 24.40 | 22.28 / 24.61 | 19.82 / 20.53 | 658 |
| topiq_nr | 19.61 / 34.89 | 19.07 / 56.68 | 22.91 / 28.96 | 22.39 / 41.81 | 19.51 / 34.08 | 304 |
| arniqa | 16.21 / 24.94 | 15.70 / 33.40 | 19.59 / 33.01 | 18.65 / 23.44 | 19.42 / 25.94 | 158 |
| musiq-spaq | 18.98 / 24.37 | 17.88 / 21.15 | 22.99 / 35.88 | 21.38 / 27.28 | 20.28 / 22.58 | 221 |
| musiq-ava | 19.46 / 31.09 | 17.60 / 21.24 | 22.65 / 24.40 | 20.69 / 24.32 | 19.25 / 21.35 | 221 |

Values are `median / p95 ms` per photo. Across all five models, `inside512_jpg85` saves 0.36–1.86 ms at the median relative to `square512_jpg85`, while PNG adds 3.19–4.01 ms at the median relative to JPEG q85 (file decode overhead). Peak allocated VRAM is identical across all five variants per model.

## Limits

- **No human pick labels:** this run measures score shifts, rank agreement and cost between input variants only. Deciding which variant predicts owner picks better requires joining against human labels from the live library database (out of scope here; see [#570](https://github.com/synthet/synth-photo-engine/issues/570)).
- **No extreme-aspect stratum:** 0 photos with `r >= 1.90` or `r <= 0.53` exist among all 399 JPEGs and 3,000 scanned NEFs in the local photo library.
- **Small square and NEF sub-samples:** only 5 square photos exist in the library (all JPEGs), and per-orientation NEF decode comparisons rest on `n=12` (landscape) and `n=14` (portrait), giving wide confidence intervals on Spearman values (e.g. `topiq_nr` landscape NEF 0.587 vs portrait NEF 0.851).
- **4 NEF decode exclusions:** 4 of 30 sampled NEFs failed `rawpy.postprocess` with `LibRawFileUnsupportedError` (the container's LibRaw build does not decode every camera compression variant) and were dropped from both arms rather than scored on embedded preview alone.
- **No batching or small-subject stratum:** all timings are batch size 1, fp32, on one RTX 3070 that also drives the desktop display. Small-subject sensitivity is not stratified here.
- **No production change:** changing the scoring input geometry or decode route shifts stored scores substantially (`musiq-spaq` up to 18.17 points on padding and 16.59 on decode route), so any production switch requires a human-label gate and score/anchor backfill plan.
