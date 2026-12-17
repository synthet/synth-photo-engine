---
type: Report
title: Why some stored scores and MobileNetV2 embeddings did not reproduce (2026-12-16)
description: "af-x5yty: every sampled 5.x IQA score reproduces within 0.0053 when the RAW goes through the pipeline's own decode route; the earlier mismatch came from the check. Stored MobileNetV2 vectors differ because of three older input paths, with counts and what it means for a re-score."
resource: reports/stored-score-reproducibility-2026-12-16.md
tags: [scoring, embeddings, reproducibility, raw, thumbnails, research, report]
timestamp: 2026-12-16T20:00:00Z
okf_version: 0.2
---

# Why some stored scores and MobileNetV2 embeddings did not reproduce (2026-12-16)

agent-flow `af-x5yty`, found by the control arms of the [ONNX engine report](onnx-engines-2026-12-06.md#control-arms). Read-only: no database row, photo, config value or module changed.

## TL;DR

- **The stored 5.x scores are right. The check was wrong.** All 168 sampled photos with LIQE `5.0.0` or `5.2.0` rows (158 of them with TOPIQ and ARNIQA) reproduce within 0.0053 when decoded the way the pipeline does it. Nearly all are stored with two decimals, so up to 0.005 is rounding. The 15 `5.2.0` photos from the ticket are all among them. Where the pipeline recorded a hash of its model input (112 of the 115 `5.2.0` photos), the recomputed input is byte-identical every time.
- **Cause:** the pipeline scores the JPEG embedded in the RAW (`convert_raw_to_jpeg`, then `preprocess_image`). The check called `preprocess_image` on the RAW itself, which follows `raw_conversion.method` and so decoded with `rawpy_half` wherever rawpy can open the file. The remote runner and model version 5.2.0 play no part.
- **MobileNetV2 vectors really do differ**, from three older input paths: 19,637 rows computed with nearest-neighbour resizing, portraits embedded in the wrong orientation (up to 231), and vectors computed from the original instead of the thumbnail (7 of 200 sampled, not counted in the library).
- **For a library re-score:** the 5.x rows are a sound baseline. The May TOPIQ and ARNIQA backfill (59,122 images) was scored from thumbnails, so those scores will move on a re-score even with the same models.

## Scores

200 photos: the 68 photos of the [af-cbrl3 cohort](onnx-engines-2026-12-06.md) with 5.x LIQE rows, 32 of its older ones, and 100 further `5.2.0` photos (seeded). Each photo was prepared twice and scored with the production LIQE, TOPIQ and ARNIQA classes on an RTX 4060. A control run first reproduced the 6 December recompute exactly on all 200 of its photos.

| Stored rows | Model | Photos | Pipeline route: median / max Δ | Direct route: median / max Δ |
|---|---|---:|---|---|
| `5.2.0` | LIQE | 115 | 0.0024 / 0.0053 | 0.0049 / 1.2098 |
| `5.2.0` | TOPIQ | 115 | 0.0026 / 0.0049 | 0.0046 / 0.0821 |
| `5.2.0` | ARNIQA | 115 | 0.0021 / 0.0050 | 0.0037 / 0.0855 |
| `5.0.0` | LIQE | 53 | 0.0023 / 0.0050 | 0.0031 / 0.5297 |
| `5.0.0` | TOPIQ | 43 | 0.0022 / 0.0048 | 0.0025 / 0.0835 |
| `5.0.0` | ARNIQA | 43 | 0.0030 / 0.0046 | 0.0033 / 0.1116 |

**The pipeline's own record agrees.** Scoring runs store the decode route and a SHA-256 of each model input. All 5,107 images with such a record since October used `exiftool:JpgFromRaw`, the embedded JPEG.

**Why it looked like a 5.2.0 problem.** Whether the scorer's check (`_is_safe_for_rawpy`, which reads the file's metadata) allows rawpy decides it, not the version:

| RAW file (5.x rows) | Photos | LIQE within 0.006 on the direct route | Mean shift, direct minus stored |
|---|---:|---:|---:|
| rawpy allowed | 60 | 0 | −0.395 |
| Nikon HE: both routes start from the embedded JPEG | 104 | 99 | +0.001 |

The other four photos are JPEGs and match on both routes. 39 of the 49 `5.0.0` RAWs are HE files, so that version mostly matched by luck of the draw. The five HE photos just outside 0.006 differ by at most 0.043 and are all portraits (orientation 8). The pipeline saves them as an extra upright JPEG first, which probably explains it; that was not tested. The direct-route shift agrees with the [decode-route study](scoring-inputs-real-photos-2026-12-14.md), which measured −0.47 for LIQE.

### Older rows

- **`topiq-nr-1` and `arniqa-1` (May backfill):** `backfill_topiq_nr.py` prefers the thumbnail over the RAW. With the thumbnail as input all 42 sampled photos reproduce within 0.00005. With the pipeline input they differ by a median of 0.017 (TOPIQ) and 0.032 (ARNIQA), at most 0.063 and 0.091.
- **`legacy-backfill` LIQE:** `backfill_legacy_model_scores.py` copies an already normalised 0–1 value into `raw_score`. With the recomputed score on the same scale, `(x − 1) / 4`, 11 of 32 match within 0.01 and the median difference is 0.06. The inputs those rows were scored from were not traced further.

## MobileNetV2 embeddings

The same 200 photos as the ticket, recomputed with the torch engine now in production (the Keras weights). A vector matches at cosine ≥ 0.999. Every one of the 54 mismatches has an explanation:

| Stored vector matches | Photos | Library rows | Why |
|---|---:|---|---|
| The current thumbnail | 146 | | Production path |
| The current thumbnail, resized with nearest-neighbour | 46 | 19,637 | Keras `load_img` defaults to nearest. `d59a1921` (2026-04-13) moved to Lanczos |
| The original photo | 7 | unknown; 3.5% of the sample | Embedded from the RAW, not the thumbnail (April and May) |
| The current thumbnail's pixels, sideways | 1 | up to 231 portraits | Embedded in the wrong orientation; see below |

**Nearest-neighbour rows.** They all carry the same minute, 2026-05-25 02:35. That is when migration 0024 copied them from `images.image_embedding`, not when they were computed. They have no `model_version`, but neither do 326 other vectors, so select them by that timestamp too. All 46 sampled rows match (minimum cosine 0.99999). Against the current recipe their median cosine is 0.949.

**Portraits.** All 2,346 portrait vectors date from 2026-10-09 or later. In a seeded sample of 80, the 72 with a thumbnail older than the vector match upright, and the 8 with a newer thumbnail do not (cosine 0.44–0.72). Seven of those match the new thumbnail's pixels turned by 0° or 180°, so they were embedded in the wrong orientation; the eighth reaches 0.96 at 270°. Across the library 231 portraits have a thumbnail newer than their vector. The newer thumbnail is a marker, not a proven cause: what the embedding step read that day was not traced.

## What this means

1. **Recorded as expected: the scores.** No code fix is needed. Recompute a stored score from `convert_raw_to_jpeg` output, never from `preprocess_image` on the RAW ([input specification](../technical/MODEL_INPUT_SPECIFICATIONS.md)).
2. **The torch-engine parity numbers use the direct route too.** `scripts/research/torch_engine/parity.py` calls `preprocess_image` on the source file. Its comparison is still fair, because both engines read the same file. But its star and colour changes were not measured on the exact input production scores for rawpy-decodable RAWs. `af-57xk6` repeated the count on the pipeline route: 24 of 1,000 star ratings change, against 29 for the December inputs under the same formula ([result](torch-engine-parity-2026-12-07.md#repeat-on-the-pipeline-decode-route-2026-12-16)).
3. **A re-score mixes two changes** for the May backfill rows: the input and the engine. Compare them separately.
4. **Open: the embeddings.** Switching to torch needs no re-embedding, but up to 19,868 known vectors (19,637 + 231), plus the uncounted ones made from originals, come from inputs production no longer uses. Comparing them with newer vectors understates similarity. Re-embedding writes to the database and can change stacks and near-duplicate results, so it waits for the owner (`af-btre3`).

## Limits

One GPU and one seeded sample per question. SPAQ and AVA were not recomputed here; [the parity repeat](torch-engine-parity-2026-12-07.md#repeat-on-the-pipeline-decode-route-2026-12-16) found that their 5.x rows reproduce too, except for three photos. The nearest-neighbour count assumes the migrated batch is uniform, as all 46 sampled rows were.

## Reproduce

[`repro.py`](stored-score-reproducibility-2026-12-16/repro.py) holds the stages and [`results.json`](stored-score-reproducibility-2026-12-16/results.json) the per-photo values and library counts, without file paths. The control run against the 6 December scores used a throwaway script and is not included. Run it in `image-scoring-gpu-shell` with `PGOPTIONS='-c default_transaction_read_only=on'`, in this order: `decode`, `score`, `thumbs`, `embed`, `portraits`, `counts`.
