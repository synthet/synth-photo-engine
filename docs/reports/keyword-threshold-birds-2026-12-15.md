---
type: Report
title: Calibrated threshold for the birds keyword on the #377 cohort (2026-12-15)
description: "E6 (#420), birds tag only, from stored vectors of 336 owner-labelled frames: with CLIP B/32, a per-tag cosine threshold finds 186 of 237 birds (78%) at 10/99 false positives, held out by folder; the production softmax rule finds 177 (75%) at 7/99. The best held-out result is OpenCLIP L/14 with a lower threshold on the softmax probability: 216 of 237 (91%) at 9/99, but that score still depends on the tag list. No production change."
resource: reports/keyword-threshold-birds-2026-12-15.md
tags: [keywords, clip, openclip, birds, calibration, research, report]
timestamp: 2026-12-16T03:13:00Z
okf_version: 0.2
---

# Calibrated threshold for the `birds` keyword (2026-12-15)

Research only, for [#420](https://github.com/synthet/synth-photo-engine/issues/420). Nothing under `modules/`, config or `image_keywords` changes. Ticket `af-0guvh`. It covers the `birds` tag only, because the other tags have no labelled sample.

## Setup

- **Labels:** the owner's bird/no_bird labels of the [#377 cohort](detector-benchmark-2026-09.md), 339 frames. Left out: 2 marked unsure, and image 40630, which has no stored vector. That leaves **336 frames from 132 folders: 237 bird, 99 no_bird**.
- **Scores:** computed from the stored image vectors (`clip_vit_b32_image`, `openclip_l14_laion2b_image`) and the text vectors of `"a photo of {keyword}"` over the 26 `DEFAULT_KEYWORDS`. The stored `relevance_weight` was not used: 800 of the 815 automatic keyword rows on these frames still hold the default 1.0 (#360 is open).
- **Old rule (production):** softmax probability of `birds` at least 0.2, and in the top 5.
- **New rule (#420):** raw cosine of `"a photo of birds"` at or above a threshold. It does not depend on the other tags. `relevance_weight` is a monotonic function of this cosine, so it would give the same ranking.
- **Reference rule:** a threshold calibrated on the softmax probability. It still depends on the tag list.
- **Calibration:** the lowest threshold with at most 10% false positives on the calibration frames. **Held out** means 5 folds split by folder, so frames of one shoot are never on both sides. The rule, folds and seed were fixed before the run.
- **Not covered:** SigLIP2, which has no stored vectors.
- **Run:** CPU, read-only database session, exit code 0.

Script and result, with every score: [`keyword-threshold-birds-2026-12-15/`](keyword-threshold-birds-2026-12-15/).

## Results

| Tower | Rule | Recall | False positives |
|---|---|---|---|
| — | `birds` keyword stored today, any source | 176/237 = 74% | 18/99 = 18% |
| CLIP B/32 (production) | old rule | 177/237 = 75% | 7/99 = 7% |
| CLIP B/32 | **new rule**, held out | 186/237 = 78% | 10/99 = 10% |
| CLIP B/32 | softmax threshold, held out | 194/237 = 82% | 12/99 = 12% |
| OpenCLIP L/14 | old rule | 128/237 = 54% | 5/99 = 5% |
| OpenCLIP L/14 | **new rule**, held out | 173/237 = 73% | 12/99 = 12% |
| OpenCLIP L/14 | softmax threshold, held out | **216/237 = 91%** | 9/99 = 9% |

With the threshold set on all frames (in-sample, so optimistic), every calibrated rule lands at 9/99 false positives:

| Tower | Score | AUC | Threshold | Recall |
|---|---|---|---|---|
| CLIP B/32 | cosine | 0.945 | 0.2467 (`relevance_weight` 0.798) | 183/237 = 77% |
| CLIP B/32 | softmax probability | 0.953 | 0.155 | 194/237 = 82% |
| OpenCLIP L/14 | cosine | 0.940 | 0.2184 (`relevance_weight` 0.771) | 167/237 = 70% |
| OpenCLIP L/14 | softmax probability | 0.945 | 0.0066 | 223/237 = 94% |

On the unbiased strata (`det_*` and `eagle`, 160 bird and 28 no_bird), B/32 recall goes from 107/160 = 67% (old) to 116/160 = 72% (new, held out), with 1 and 0 false positives.

## Reading

- **The rule #420 proposes gains little on the production tower:** 9 more birds and 3 more false positives out of 336 frames. The 95% intervals overlap (recall 69–80% against 73–83%), so this sample does not show a real improvement.
- **The cut-off matters more than the softmax.** The largest gain comes from lowering the 0.2 cut-off, above all for L/14, where 0.2 loses 4 birds in 10.
- **The best rule does not meet #420's goal.** L/14 with a softmax threshold reaches 91%, but its threshold changes whenever the tag list changes.

## Limits

- 99 no_bird frames are few: 10% false positives has a 95% interval of about 6–18%. Held-out false positives exceed the 10% target in three of the four calibrated rules.
- The `miss_*` strata were drawn using the stored `birds` keyword, so the first row of the results table is biased.
- [The September comparison](keywords-captions-species-comparison-2026-09-24.md) gave B/32 74% and L/14 94% at the same false-positive limit. It embedded thumbnails; this run uses the stored vectors, so the B/32 figures are not comparable one to one.

## Recommendation

Do not promote a cosine threshold for `birds` yet. If #420 continues, first test a score that is independent of the tag list but still has a contrast, such as `birds` against a few fixed neutral prompts. That is untested here. Any other tag needs a labelled sample first.
