---
type: Report
title: What a library re-score would do to the Gallery backups (2026-12-16)
description: "af-wipho: the Gallery fleet planner run on one frozen library with the stored and the new scores. A re-score would replace about 2,800 of 29,563 mirrored photos, mostly because the 5.1.0 scores are outdated, and about 2,500 photos would be on no backup drive until all three drives are updated."
resource: reports/backup-plan-rescore-2026-12-16.md
tags: [scoring, backup, gallery, rescore, musiq, research, report]
timestamp: 2026-12-17T05:00:00Z
okf_version: 0.2
---

# What a library re-score would do to the Gallery backups (2026-12-16)

agent-flow `af-wipho`. The owner reads this before deciding on a library re-score. Read-only: no database row, photo, sidecar or backup drive changed.

## TL;DR

- **No photo ends up without a backup, but only once all three drives are updated.** After a re-score, the first drive you update removes photos that now belong to another drive. Until that other drive is updated too, **about 2,500 photos (95% CI 2,200–2,900) are on no backup drive**, only in the library.
- **About 2,800 of the 29,563 mirrored photos would be swapped** (95% CI 2,500–3,100). The best two photos of each stack go to every drive; a re-score changes that pair in about 2,400 stacks. Another 10,000 or so single-copy photos move to a different drive.
- **Each drive would replace roughly 4,000–5,000 photos** (about 95–120 GiB) at its next backup. Without a re-score, the next backup removes at most 3.
- **Old scores are the main cause.** Scores of version `5.1.0` (59,242 of 82,559 photos) don't match what today's models give. With TensorFlow, 2,600 mirrored photos would still change.
- **The torch engine matters where the stored scores are current.** In those stacks it changes the best two in about 14%, TensorFlow in 2%. It also moves about 3,400 more single-copy photos between drives.
- **The PR #980 formula fix alone is small:** 96 mirrored photos swapped. This is an exact count for the whole library.

## What to do with it

If the library is re-scored:

1. Finish the re-score before the next backup. A backup in the middle would move photos twice.
2. Then update WD, T9 and SanDisk one after the other, and don't delete or move library photos until all three are done.
3. Allow for the writes: about 110 to 120 GiB on WD and T9 and 95 to 105 GiB on SanDisk.

The planner doesn't know what the other drives hold, so it can't warn about the gap in between. Gallery ticket `isgal-w4kmq` covers that.

## Method

The Gallery planner itself decided every placement (`placeFleetPhotos` and `planFleetDrive`, Gallery commit `81cbe76`, `mirrorTopN` 2, 2% free-space buffer). Its inputs were read once and frozen: 82,277 photos with their stack, rejection flag, file size and destination path, plus the state of each drive. Only the scores differ between plans. Every plan was computed twice, with identical results.

| Drive | State used | Photos on it | Free |
|---|---|---:|---:|
| WD (1 of 3) | scan of 2026-12-16 04:54 UTC | 39,430 | 2.6 GiB |
| T9 (2 of 3) | scan of 2026-12-16 05:02 UTC | 40,231 | 8.1 GiB |
| SanDisk (3 of 3, keeps rejected photos) | live, 2026-12-17 01:15 UTC | 68,823 | 37.3 GiB |

**Which photos count.** A score can change a photo's placement only in a stack with more than two photos that are not rejected: 6,124 stacks, 38,003 photos. All other photos keep their place.

**New scores.** 800 of those stacks were drawn at random within three size groups, and all their 7,899 photos were scored again with the production models (RTX 4060): pyiqa MUSIQ on torch, and TF Hub MUSIQ for comparison. All 559 inputs that the pipeline had recorded a hash for are byte-identical. In this sample, torch changes 1,301 star ratings and 1,758 colour labels against the stored ones. That is far more than the 2.4% of the [engine comparison](torch-engine-parity-2026-12-07.md#repeat-on-the-pipeline-decode-route-2026-12-16), which changed only the engine.

**Checks**

- The old formula reproduces all 82,559 stored general scores exactly from the stored model scores.
- Scaled up, the sample gives 101 swapped photos for the formula fix (CI 48–164). The exact count is 96.
- Stored `0.0.0` and `5.2.0` scores (1,810 sampled photos) match the TensorFlow run to within rounding.

## Photos on every drive

| | Formula fix only (exact) | Re-score, TensorFlow (estimate) | Re-score, torch (estimate) |
|---|---:|---:|---:|
| Stacks whose best two change | 95 | 2,222 (2,004–2,441) | **2,423 (2,199–2,654)** |
| Photos leaving the mirrored set | 96 | 2,607 (2,353–2,873) | **2,786 (2,525–3,058)** |
| Their size | 2.4 GiB | 67 GiB | **69 GiB (62–77)** |
| Single-copy photos that change drive | 577 | 6,608 (6,119–7,129) | **9,986 (9,318–10,714)** |

As many photos enter the mirrored set as leave it. Ranges are 95% bootstrap intervals over stacks.

**Where the change comes from:**

| Stored score version | Stacks that can change | Sampled | Best two change, torch | Best two change, TensorFlow |
|---|---:|---:|---:|---:|
| `5.1.0` | 4,542 | 564 | 48% | 47% |
| `5.0.0` | 627 | 95 | 17% | 4% |
| `5.2.0` | 345 | 46 | 6% | 1% |
| `0.0.0` | 530 | 85 | 15% | 0.5% |
| Mixed | 80 | 10 | 47% | 47% |

The percentages are weighted to the library, because large stacks were sampled more heavily. Those for `5.2.0` and mixed stacks rest on few stacks.

The `5.1.0` rows combine older SPAQ, AVA and LIQE scores with the May TOPIQ and ARNIQA backfill, which was [scored from thumbnails](stored-score-reproducibility-2026-12-16.md). Most of the change comes from the older three: replacing only those moves the general score by 0.054 on average, replacing only TOPIQ and ARNIQA by 0.015. Why the older three differ was not traced. On a re-score the general score of `5.1.0` photos moves by 0.058 on average (TensorFlow, current formula). The engine change moves it by 0.005 to 0.008, whatever the version. In half of the stacks that can change, the second and third photo are less than 0.014 apart.

## Each drive at its next backup

**What each drive is for.** The mirrored set is the same on all three drives, so the 2,800 photos above leave and enter it on each of them. The other photos belong to one drive. After a re-score:

| | WD | T9 | SanDisk |
|---|---:|---:|---:|
| Single-copy photos it owns | 8,620 (197 GiB) | 8,605 (197 GiB) | 8,530 (195 GiB) |
| Move to another drive | 3,183 (72 GiB) | 3,214 (73 GiB) | 3,202 (72 GiB) |
| Move here from another drive | 3,179 (72 GiB) | 3,212 (73 GiB) | 3,208 (73 GiB) |

**What the next backup does:**

| | WD | T9 | SanDisk |
|---|---:|---:|---:|
| Removed, no re-score | 3 | 2 | 0 |
| Removed, formula fix only | 261 (5.9 GiB) | 251 (5.8 GiB) | 259 (6.0 GiB) |
| **Removed after a re-score** | **4,831 (115 GiB)** | **4,590 (108 GiB)** | **4,020 (94 GiB)** |
| Copied after a re-score | 4,811 (115 GiB) | 4,572 (108 GiB) | 3,958 (94 GiB) |
| Left out for lack of room, no re-score | 16,245 (374 GiB) | 15,456 (353 GiB) | 13,463 (309 GiB) |
| Left out for lack of room, after a re-score | 11,436 (259 GiB) | 10,886 (244 GiB) | 9,506 (215 GiB) |

Every photo left out for lack of room belongs to another drive, with and without a re-score. Copies whose size differs from the library file are never touched: 2,330 on WD, 1,663 on T9 and 228 on SanDisk.

**Between drives.** Photos that are not rejected and on no backup drive after only some drives are updated:

| Updated so far | Formula fix only (exact) | 800 scored stacks (measured) | Whole library, re-score (estimate, 95% CI) |
|---|---:|---:|---:|
| One drive | 185–193 | 752–764 | 2,490–2,570 (2,250–2,820) |
| Two drives | 183–194 | 738–787 | 2,430–2,620 (2,200–2,870) |
| All three | 0 | 0 | 0 |

The range in each cell depends on which drives come first. The estimate is scaled up directly from the scored stacks, weighted by size group.

A copy whose size differs from the library file counts as a backup here, as it does for the planner. 310 photos have only such copies today, and about 345 would after a re-score.

The formula fix is already in the code, but stored scores keep the old values until they are scored again. So this gap opens with a re-score, not before.

**How far to trust the per-drive tables.** A drive's plan depends on every photo, so for the two tables above the gap table, the stacks that were not scored again borrowed the score changes of a similar scored stack. The figures are means of 40 draws, each from a fresh resample of the scored stacks. Tested on the scored stacks themselves, the method is close for the mirrored set and low for removals:

| On the 800 scored stacks | Measured | Method |
|---|---:|---:|
| Photos leaving the mirrored set | 433 | 438 |
| Removed from WD | 1,226 | 1,179 |
| Removed from T9 | 1,214 | 1,112 |
| Removed from SanDisk | 1,072 | 947 |

So read the removals and writes as 4–12% low, most of all for SanDisk.

## Picks and manual ratings

- **The planner gives picks no protection.** It ranks by score only. Of the photos leaving the mirrored set, about 1,900 (95% CI 1,690–2,130) are flagged as picks. The formula fix alone affects 65.
- **The pick flags match automatic culling.** All 33,400 photos flagged as picks also carry the culling decision "pick". A hand pick that agreed with it would look the same.
- **Six photos have a hand edit of a pick or rating in the audit log,** which starts on 2026-05-31. None can lose a mirrored copy: one is rejected and the other five are single-copy photos today. Six is a minimum, because edits the Gallery writes directly to the database leave no entry.
- **The stored star ratings show no others.** All of them follow from the stored score, except six that are 0.
- **Some sidecar ratings are of unknown origin.** For 20,410 photos the rating read from the sidecar differs from the stored one. 7,973 of them are consistent with the app's own earlier scoring formulas, though some of those match by chance. The other 12,437 come from 269 capture days, up to 1,849 photos in one day. That looks like software rather than hand rating, but it isn't proven.

| Photos leaving the mirrored set | Formula fix only (exact) | 800 scored stacks (measured) | Whole library (estimate) |
|---|---:|---:|---:|
| Flagged as pick | 65 | 312 | about 1,970 |
| Sidecar rating differs | 40 | 140 | about 870 |
| … and unexplained | 30 | 95 | about 530 |

The estimates in the last column use the borrowed scores. For the two sidecar rows that method ran 17% and 26% low on the scored stacks.

The ids behind the first two columns are in `results.json` under `leaving_mirror_ids`. A complete list needs the other 5,324 stacks scored too, about 30,000 photos and roughly 7 hours on the laptop.

## Limits

- **Rejection flags were frozen.** Scoring rewrites the colour label, and the Gallery treats Red as rejected when a photo has no pick decision. For the formula fix this adds little (99 photos leave the mirrored set instead of 96). Among 3,472 re-scored photos without a decision, 5 would turn Red. Photos that would stop being Red were not sampled.
- **Running culling again after the re-score would change picks and rejections** and move more photos. That was not measured.
- WD and T9 were not connected. Their state is the scan from after their last backup; the session that ran those backups reports no later change.
- About 3,000 photos from 2024 were added to the library folder on 2026-12-17 and are not in the database yet. They are in neither plan.
- 282 of the 82,559 photos in the database are in neither plan, because their camera or lens is unknown.
- A few `5.0.0` photos differ from the recompute by up to 0.13. The cause was not traced.

## Data and reproduction

[results.json](backup-plan-rescore-2026-12-16/results.json) holds the figures above, with the control and context figures under `checks`. [sample.json](backup-plan-rescore-2026-12-16/sample.json) holds the stored and new general score of each sampled photo. Both contain ids only. The frozen library and drive lists contain file names, so they are not committed. Steps: [scripts/research/backup_plan_compare/README.md](../../scripts/research/backup_plan_compare/README.md).
