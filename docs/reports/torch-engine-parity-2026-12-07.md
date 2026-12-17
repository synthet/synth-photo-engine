---
type: Report
title: pyiqa MUSIQ vs TF Hub MUSIQ, and a torch-only scoring stack (2026-12-07)
description: "#904 T-2: pyiqa musiq-spaq and musiq-ava against production TF Hub MUSIQ on 1,170 photos, mapped through the current anchors and fusion. Rank agreement passes the proposed gate; 2.8% of star ratings move by one star, which fails the proposed 1% gate, and re-anchoring does not fix it. The torch-only stack holds every scorer in 1.9 GB RSS. MobileNetV2 options for torch, with reader impact."
resource: reports/torch-engine-parity-2026-12-07.md
tags: [scoring, musiq, torch, tensorflow, memory, embeddings, research, report]
timestamp: 2026-12-07T19:00:00Z
okf_version: 0.2
---

# pyiqa MUSIQ vs TF Hub MUSIQ, and a torch-only scoring stack (2026-12-07)

Epic [#904](https://github.com/synthet/image-scoring-pipeline/issues/904), task T-2 (agent-flow `af-ihsm8`), criterion AC-2 of the [research spec](../specs/single-cuda-stack/spec.md). Research only: nothing under `modules/`, config or the database changes.

## TL;DR

- **pyiqa's MUSIQ is on the same scale as TF Hub's**, so it is a drop-in in form: SPAQ 0–100 and AVA 1–10, ranges and means match (SPAQ bias −0.40 points, AVA +0.009).
- **Repeated on 2026-12-16 with the input production really scores** (`af-57xk6`): the conclusions below hold. 24 of 1,000 star ratings change, against 29 for the December scores under the same formula. See [the repeat](#repeat-on-the-pipeline-decode-route-2026-12-16).
- **Rank agreement passes the proposed gate** (Spearman ≥ 0.98): on the 1,000 random photos SPAQ is 0.989 (95% CI 0.987–0.991) and AVA 0.993 (0.991–0.994).
- **Star ratings fail the proposed gate** (≤ 1% changed): **28 of 1,000 (2.8%, 95% CI 1.9–4.0%)** move, every one by a single star (11 up, 17 down). Colour labels change on 3.9%. The `general` composite moves by 0.0066 on average and at most 0.044.
- **Re-anchoring does not help.** A least-squares line per model (fitted on half the photos) is close to identity, and on the other half it changes 1.8% of ratings against 2.0% for the plain swap. The difference is per-image scatter, not a scale shift, so a new mapping cannot remove it; only re-scoring the library (accepting the moves once) can.
- **Both engines are deterministic within one process** (a second pass over 170 photos reproduced every score exactly). Across processes TF Hub SPAQ moves by up to 0.03 points of 100 (T-3, [PR #918](https://github.com/synthet/image-scoring-pipeline/pull/918)), far below the gap here, so the gap is model difference, not run-to-run noise.
- **A torch-only scoring stack is 1.9 GB RSS** with all five scorers loaded (LIQE, TOPIQ, ARNIQA, pyiqa SPAQ and AVA), against 8.5 GB for today's mixed TF + torch process ([T-1](memory-profile-2026-11-29.md)). pyiqa MUSIQ adds about 90 MB RSS and 450 MB of VRAM to the torch scorers.
- **MobileNetV2 can stay in its space on torch.** The production Keras weights converted to a torch module reproduce the TF embeddings (minimum cosine 0.999987 on 200 photos), so the default space, its thresholds and its readers need not change.

## Setup

| Item | Value |
|---|---|
| Cohort | 1,170 photos: the 170 of the [timing baseline](timing-baseline-2026-10-18.md) (seed 416: 100 RAW with a bird, 50 RAW without, 20 JPEG) plus 1,000 drawn at random (seed 904) from images with a stored SPAQ and AVA score. No dropouts. Ids and strata: [cohort.json](torch-engine-parity-2026-12-07/cohort.json). |
| Input | The production scoring input per photo: the 512 px padded JPEG from `MultiModelMUSIQ.preprocess_image(resolution_override=512)`, as `pipeline._prepare_registry_inputs` makes it. Both engines and the fixed models read the same file. **Correction (2026-12-16):** the script passed the RAW itself, so RAWs that rawpy can open were decoded with `rawpy_half`, while the pipeline scores the embedded JPEG ([details](stored-score-reproducibility-2026-12-16.md#what-this-means)). |
| Reference | Production TF Hub MUSIQ (`MultiModelMUSIQ.predict_quality`, TF 2.21) recomputed in the same run. Stored scores are a control only. |
| Candidate | pyiqa 0.1.16 `musiq-spaq` / `musiq-ava` on CUDA, torch 2.10 (`pyiqa.create_metric(...)(path)`). |
| Held fixed | LIQE, TOPIQ and ARNIQA from the production scorers in the same run, so only SPAQ and AVA differ between arms. |
| Scoring | `modules/score_normalization.compute_all`: production normalisation (wrapper `score_range`, rounded to 3 places like the pipeline), the current percentile anchors, fusion weights and rating / label thresholds (all recorded in [summary.json](torch-engine-parity-2026-12-07/summary.json) under `config`). |
| Host | RTX 4060 Laptop (8 GB), image-scoring-gpu-shell, nothing else scoring. |

## Per-model parity (pyiqa against TF Hub)

MAE is shown raw, after the production 0–1 normalisation, and after the percentile anchors (the scale fusion uses).

| Model | Photos | Spearman (95% CI) | MAE raw | Bias raw | MAE normalised | MAE after anchors | p95 after anchors |
|---|---|---|---|---|---|---|---|
| SPAQ | random 1,000 | **0.989** (0.987–0.991) | 1.02 (0–100) | −0.40 | 0.0102 | 0.0199 | 0.062 |
| AVA | random 1,000 | **0.993** (0.991–0.994) | 0.033 (1–10) | +0.009 | 0.0037 | 0.0163 | 0.045 |
| SPAQ | timing 170 | 0.991 (0.984–0.994) | 1.03 | −0.47 | 0.0103 | 0.0202 | 0.057 |
| AVA | timing 170 | 0.990 (0.983–0.994) | 0.036 | +0.008 | 0.0040 | 0.0177 | 0.045 |

## Composites and star ratings (plain swap)

Change of each composite when pyiqa replaces TF Hub, all else equal (pyiqa minus TF Hub).

| Photos | Composite | Mean | Mean abs | p95 abs | Max abs |
|---|---|---|---|---|---|
| random 1,000 | technical | −0.0020 | 0.0050 | 0.015 | 0.036 |
| random 1,000 | aesthetic | −0.0022 | 0.0129 | 0.035 | 0.075 |
| random 1,000 | general | −0.0018 | 0.0066 | 0.019 | 0.044 |

| Photos | Ratings changed | Up / down | Largest move | Labels changed |
|---|---|---|---|---|
| random 1,000 | **28 (2.8%, CI 1.9–4.0%)** | 11 / 17 | 1 star | 39 (3.9%, CI 2.9–5.3%) |
| timing 170 | 6 (3.5%, CI 1.6–7.5%) | 3 / 3 | 1 star | 6 (3.5%) |

Rating distribution of the random photos under TF Hub: 63 one-star, 149 two, 410 three, 329 four, 49 five. Intervals are Wilson 95%; the rating rate comes from the random photos, since the 170 timing photos are a stratified cost sample.

## Re-anchoring

A line per model, TF Hub ≈ a · pyiqa + b, fitted on the random photos with an even id (n = 488) and evaluated on those with an odd id (n = 512):

| Model | a | b | Spearman (eval) | MAE raw, mapped | MAE raw, plain swap |
|---|---|---|---|---|---|
| SPAQ | 1.012 | −0.347 | 0.991 | 0.96 | 0.97 |
| AVA | 1.004 | −0.032 | 0.992 | 0.035 | 0.035 |

On the evaluation half, ratings change for 9 of 512 photos with the line (1.8%, CI 0.9–3.3%) and 10 of 512 with the plain swap (2.0%, CI 1.1–3.6%). The line removes the small SPAQ offset and nothing else. Fitting new percentile anchors on pyiqa output would be the same kind of monotone map, so it cannot fix per-image order changes either.

## Noise floor and stored-value control

- **Run-to-run:** a second pass over the 170 timing photos, in the same process, gave identical scores for both engines (max |Δ| 0), so every difference above is between the models. Between two processes TF Hub SPAQ differs by up to 0.03 points and AVA by 0.001, while the torch scorers stay identical (T-3, [PR #918](https://github.com/synthet/image-scoring-pipeline/pull/918)); that is two orders of magnitude below the 1.02-point MAE between the engines.
- **Stored scores vs today's TF Hub recompute** (control, by `model_version`):

| Stored rows | n | SPAQ median |Δ| | SPAQ Spearman | AVA median |Δ| | AVA Spearman |
|---|---|---|---|---|---|
| 5.0.0 | 351 | 0.009 | 0.959 | 0.003 | 0.975 |
| 5.2.0 | 58 | 0.33 | 0.924 | 0.013 | 0.965 |
| legacy-backfill | 761 | 64.7 | 0.572 | 4.4 | 0.589 |

Stored SPAQ and AVA already disagree with today's TF Hub recompute more than pyiqa does (Spearman 0.96 and 0.92 against 0.99), the same drift T-4 found for LIQE and the MobileNetV2 embeddings (`af-x5yty`). `legacy-backfill` rows are on another scale altogether. So the ratings in the library today were not all made from today's inputs; re-scoring with TF Hub alone would also move some of them (not counted here).

**Correction (2026-12-16):** that disagreement came from the decode route of this study, not from the stored rows. On the pipeline route they reproduce; see [the repeat](#repeat-on-the-pipeline-decode-route-2026-12-16).

## Torch-only scoring stack memory

T-1's step profiler ([`step_profile.py`](../../scripts/research/memory_profile/step_profile.py)), unchanged, with one added profile (`scoring_torch_musiq`) and T-1's `scoring_torch_only` rerun the same day as the control. Fresh process per profile, T-1's synthetic 1600 px input. Data: [memory/](torch-engine-parity-2026-12-07/memory/).

| Profile | End RSS MB | Anon MB | File MB | Peak RSS MB | Device GPU MB at end (idle 228) |
|---|---|---|---|---|---|
| scoring_torch_only, T-1 (2026-11-29) | 1846 | 1279 | 487 | 2212 | — |
| scoring_torch_only, today | 1856 | 1277 | 499 | 2216 | 1607 |
| **scoring_torch_musiq** (+ pyiqa SPAQ, AVA) | **1942** before release, 1879 after | 1357 | 504 | 2216 | 2057 |
| scoring_production, T-1 (TF Hub MUSIQ + torch) | 8531 | 7654 | 782 | 8531 | — |
| scoring_tf_only, T-1 | 7499 | 6742 | 637 | 7651 | — |

The control reproduces T-1 within 10 MB. pyiqa SPAQ and AVA take RSS from 1,853 to 1,942 MB (about 90 MB, loads and first inferences) and VRAM from 1,607 to 2,057 MB (450 MB), against the 7.5 GB TF Hub MUSIQ takes. Each pyiqa model loads in 0.2 s.

## MobileNetV2 on torch: options and reader impact

The default embedding space `mobilenet_v2_imagenet_gap` (1280-d) holds 82,239 vectors, one per image. Its readers: level-1 culling (`modules/two_level_culling.py`, `modules/selection.py`, threshold 0.15), visual clustering / stacks (`culling.default_threshold` 0.24), similar search and duplicates (`modules/api/routers/similar.py`, `duplicates.py`, `embedding.py`, `data_query.py`), projections (`modules/projections_db.py`), MCP similarity (`modules/mcp/tools/similarity.py`) and the gallery's Search page.

| Option | Space | Measured | What readers need |
|---|---|---|---|
| **A. Production Keras weights as a torch module** (onnx2torch from the T-4 ONNX export, or a direct weight port) | same | min cosine **0.999987**, median 0.999997 on T-4's 200 photos ([mnv2_port.json](torch-engine-parity-2026-12-07/mnv2_port.json)) | Nothing: same vectors, thresholds and stored rows; no re-embed, no gallery change. Cost: a converted model to maintain (onnx2torch 1.5.15, or porting code). |
| B. Same weights on ONNX Runtime ([T-4, PR #916](https://github.com/synthet/image-scoring-pipeline/pull/916)) | same | min cosine 0.999987 | Nothing for readers; adds ONNX Runtime beside torch in the process. |
| C. torchvision `mobilenet_v2` ImageNet weights | new | not measured | New `embedding_spaces` row, re-embed 82,239 images, re-tune 0.15 / 0.24 and the duplicate and similarity thresholds, gallery Search change (cross-repo). Different training, so the geometry differs. |
| D. Promote an existing torch space (CLIP B/32 512-d, OpenCLIP L/14 768-d, BioCLIP 2, BLIP) | existing | not measured here; L/14 culling thresholds in [CULLING_MODEL_RECOMMENDATION_2026-05-29](CULLING_MODEL_RECOMMENDATION_2026-05-29.md) | As C, plus different dimensions for every reader; L/14 is already level 2, so level 1 and 2 would share a tower. |

A keeps everything the readers rely on and removes TensorFlow from culling and search; it is the option with evidence.

## Repeat on the pipeline decode route (2026-12-16)

`af-57xk6`. The study above passed each RAW to `preprocess_image`, which decodes with `rawpy_half` where rawpy is allowed. Production scores the JPEG embedded in the RAW ([why this matters](stored-score-reproducibility-2026-12-16.md)). `parity.py` now prepares inputs the production way. The same 1,170 photos were decoded and scored again with both engines on the same RTX 4060.

**Input check:** the pipeline had recorded a hash of its model input for 57 of these photos, and all 57 new inputs are byte-identical. A second decode gave the same bytes for all 1,170 photos and recorded the route: the embedded JPEG for all 1,137 RAWs, with no fallback. The input changed for 451 of the 1,000 random photos.

PR #980 also changed the low end of the percentile rescale on 2026-12-16, so the December scores are shown under both formulas. Compare the last two columns: they differ only in the decode route.

| Random 1,000, pyiqa in place of TF Hub | December, as published | December scores, current formula | Pipeline route, current formula |
|---|---|---|---|
| Star ratings changed | 28 (11 up, 17 down) | 29 (13 up, 16 down) | **24 (10 up, 14 down)** |
| Share, 95% CI | 2.8% (1.9–4.0%) | 2.9% (2.0–4.1%) | **2.4% (1.6–3.5%)** |
| Colour labels changed | 39 | 37 | **33** |
| General score, mean / max absolute change | 0.0066 / 0.044 | 0.0065 / 0.042 | **0.0064 / 0.046** |
| Pairs whose general-score order flips | not counted | 6,908 of 499,412 (1.38%) | **7,300 of 499,405 (1.46%)** |
| SPAQ Spearman (95% CI) | 0.989 (0.987–0.991) | same | **0.988 (0.985–0.990)** |
| AVA Spearman (95% CI) | 0.993 (0.991–0.994) | same | **0.993 (0.991–0.994)** |

- **The engine verdict does not change.** Rank agreement still passes. The star gate (at most 1%) still fails, with every move still a single star. Re-anchoring still does not help: 12 of 512 ratings change with and without it.
- **The differences between the two routes are small** and within the intervals, so they are no evidence that one route is kinder to the swap.
- **The route itself matters more than the engine.** With TF Hub and the same photos, 447 of 1,000 rate four or five stars on the pipeline route and 378 on the direct route. A re-score or comparison that decodes RAWs the wrong way would lower ratings for a reason unrelated to the engine.
- **Stored SPAQ and AVA rows reproduce too.** Against the TF Hub recompute, the 409 photos with `5.x` rows have a median difference of 0.006 (SPAQ, 0–100) and 0.002 (AVA). Three `5.0.0` photos still differ, by up to 3.3 SPAQ points. Their decode route is the normal one; the cause was not traced.

Data: [scores.json](torch-engine-parity-2026-12-07/pipeline-route/scores.json), [summary.json](torch-engine-parity-2026-12-07/pipeline-route/summary.json), [verify.json](torch-engine-parity-2026-12-07/pipeline-route/verify.json). `analyze.py report` on either `scores.json` rebuilds the last two columns.

## What this means for T-6

| Gate (spec, proposed) | Result | Reading |
|---|---|---|
| Spearman ≥ 0.98 per model | SPAQ 0.989, AVA 0.993; CI lower bounds 0.987 and 0.991 | passes |
| ≤ 1% of star ratings changed | 2.8% (CI 1.9–4.0%); 1.8% after re-anchoring | fails; the whole interval is above 1% |
| MobileNetV2 | option A, cosine 0.999987 | the space can stay |

The choice for the owner: accept about 3% of ratings moving by one star (once, at re-score, behind the library-rewrite gate) to get a 1.9 GB torch-only process, or keep MUSIQ on TF and isolate it (T-3), or run pyiqa MUSIQ through ONNX Runtime (T-4 found it exports and runs on CUDA; it would carry this report's gap plus the export's own small error).

## Limits

- One GPU and driver; pyiqa on CPU or another torch version was not run.
- The memory profile feeds MUSIQ T-1's 1600 px synthetic image, not the 512 px production input, as in T-1.
- Culling keepers (pick flags) were not recomputed; MUSIQ enters culling only through the composites measured here.
- Option A was checked on T-4's 200-photo cohort, not this one.

## Reproduce

Scripts: [`scripts/research/torch_engine/`](../../scripts/research/torch_engine/README.md). In image-scoring-gpu-shell, with nothing scoring:

```bash
python scripts/research/torch_engine/parity.py --stage draw --ids-from docs/reports/torch-engine-parity-2026-12-07/cohort.json
for s in renditions verify tf torch; do python scripts/research/torch_engine/parity.py --stage $s || break; done
python scripts/research/torch_engine/analyze.py collect --scores <scores.json>
python scripts/research/torch_engine/analyze.py report --scores <scores.json> --json <summary.json>
python scripts/research/torch_engine/mem_profile.py --out <dir>
```

`analyze.py report` on the committed [scores.json](torch-engine-parity-2026-12-07/scores.json) rebuilds the numbers above without a GPU or database, at a commit before the percentile change of PR #980. Since `af-57xk6` the renditions stage uses the pipeline decode route, so a new run reproduces [the repeat](#repeat-on-the-pipeline-decode-route-2026-12-16), not the December scores.
