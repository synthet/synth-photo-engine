---
type: Report
title: What a library re-score would do to the Gallery backups (2026-12-16)
description: "af-wipho: the Gallery fleet planner run on one frozen library with the stored and the new scores. A re-score would replace about 2,800 of 29,563 mirrored photos, mostly because the 5.1.0 scores are outdated, and about 2,300 photos would be on no backup drive until all three drives are updated."
resource: reports/backup-plan-rescore-2026-12-16.md
tags: [scoring, backup, gallery, rescore, musiq, research, report]
timestamp: 2026-12-17T05:00:00Z
okf_version: 0.2
---

# What a library re-score would do to the Gallery backups (2026-12-16)

agent-flow `af-wipho`. The owner reads this before deciding on a library re-score. Read-only: no database row, photo, sidecar or backup drive changed.

## TL;DR

- **No photo ends up without a backup, but only once all three drives are updated.** After a re-score, the first drive you update removes photos that now belong to another drive. Until that other drive is updated too, about **2,300 photos (54 GiB) are on no backup drive**, only in the library.
- **About 2,800 of the 29,563 mirrored photos would be swapped** (95% CI 2,500–3,100). The best two photos of each stack go to every drive; a re-score changes that pair in about 2,400 stacks. Another 10,000 or so single-copy photos move to a different drive.
- **Each drive would replace 4,000–4,800 photos** (94–115 GiB) at its next backup. Without a re-score, the next backup replaces at most 3.
- **The cause is old scores, not the new engine.** Scores of version `5.1.0` (59,242 of 82,559 photos) don't match what today's models give. TensorFlow would change almost as many mirrored photos as torch does (2,600 against 2,800).
- **The PR #980 formula fix alone is small:** 96 mirrored photos swapped. This is an exact count for the whole library.

## What to do with it

If the library is re-scored:

1. Finish the re-score before the next backup. A backup in the middle would move photos twice.
2. Then update WD, T9 and SanDisk one after the other, and don't delete or move library photos until all three are done.
3. Allow for the writes: about 115 GiB on WD, 109 GiB on T9 and 94 GiB on SanDisk.

The planner doesn't know what the other drives hold, so it can't warn about the gap in between. A Gallery ticket covers that.

## Method

The Gallery planner itself decided every placement (`placeFleetPhotos` and `planFleetDrive`, Gallery commit `81cbe76`, `mirrorTopN` 2, 2% free-space buffer). Its inputs were read once and frozen: 82,277 photos with their stack, rejection flag, file size and destination path, plus the state of each drive. Only the scores differ between plans. Every plan was computed twice, with identical results.

| Drive | State used | Photos on it | Free |
|---|---|---:|---:|
| WD (1 of 3) | scan of 2026-12-16 04:54 UTC | 39,430 | 2.6 GiB |
| T9 (2 of 3) | scan of 2026-12-16 05:02 UTC | 40,231 | 8.1 GiB |
| SanDisk (3 of 3, keeps rejected photos) | live, 2026-12-17 01:15 UTC | 68,823 | 37.3 GiB |

**Which photos count.** A score can change a photo's placement only in a stack with more than two photos that are not rejected: 6,124 stacks, 38,003 photos. All other photos keep their place.

**New scores.** 800 of those stacks were drawn at random within three size groups, and all their 7,899 photos were scored again with the production models (RTX 4060): pyiqa MUSIQ on torch, and TF Hub MUSIQ for comparison. All 559 inputs that the pipeline had recorded a hash for are byte-identical.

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
| `5.1.0` | 4,542 | 564 | 309 (55%) | 305 (54%) |
| `5.0.0` | 627 | 95 | 22 (23%) | 7 (7%) |
| `5.2.0` | 345 | 46 | 7 (15%) | 1 (2%) |
| `0.0.0` | 530 | 85 | 14 (16%) | 1 (1%) |
| Mixed | 80 | 10 | 6 | 6 |

The `5.1.0` rows combine older SPAQ, AVA and LIQE scores with the May TOPIQ and ARNIQA backfill, which was [scored from thumbnails](stored-score-reproducibility-2026-12-16.md). On a re-score their general score moves by 0.058 on average (TensorFlow, current formula). In half of the stacks that can change, the second and third photo are less than 0.014 apart.

## Each drive at its next backup

A drive's plan depends on every photo, so the stacks that were not scored again borrowed the score changes of a similar scored stack. The table shows the mean of 20 such draws; they differ by less than 3%. Tested on the scored stacks, this method gives 451 photos leaving the mirrored set where 433 were measured, and 873 photos losing a copy where 764 were measured. So read the figures as slightly high.

| | WD | T9 | SanDisk |
|---|---:|---:|---:|
| Removed, no re-score | 3 | 2 | 0 |
| Removed, formula fix only | 261 (5.9 GiB) | 251 (5.8 GiB) | 259 (6.0 GiB) |
| **Removed after a re-score** | **4,834 (115 GiB)** | **4,590 (109 GiB)** | **4,021 (94 GiB)** |
| Copied after a re-score | 4,816 (115 GiB) | 4,573 (109 GiB) | 3,958 (94 GiB) |
| Left out for lack of room, no re-score | 16,245 | 15,456 | 13,463 |
| Left out for lack of room, after a re-score | 11,431 | 10,885 | 9,506 |

Every photo left out for lack of room belongs to another drive, with and without a re-score. Copies whose size differs from the library file are never touched: 2,330 on WD, 1,663 on T9 and 228 on SanDisk.

**Between drives.** Photos that are not rejected and on no backup drive after only some drives are updated:

| Updated so far | Formula fix only | After a re-score |
|---|---:|---:|
| One drive | 185–193 | about 2,260–2,380 |
| Two drives | 183–194 | about 2,320–2,390 |
| All three | 0 | 0 |

The formula fix is already in the code, but stored scores keep the old values until they are scored again. So this gap opens with a re-score, not before.

## Picks and manual ratings

- **The planner gives picks no protection.** It ranks by score only. Of the photos leaving the mirrored set, about 1,900 (1,690–2,130) are flagged as picks. The formula fix alone affects 65.
- **Those flags come from automatic culling**, not from the owner. The audit log, which starts on 2026-05-31, records a hand edit of a pick or rating for six photos only.
- **None of the six can lose a mirrored copy:** one is rejected and the other five are single-copy photos today.
- **Other manual ratings can't be identified.** All stored star ratings follow from the stored score, except six that are 0. Edits made before the log began, or directly in the database, would not show.

The ids of the affected picks are in `results.json` for the formula fix (65) and for the 800 scored stacks (312). A complete list needs the other 5,324 stacks scored too, about 30,000 photos and roughly 7 hours on the laptop.

## Limits

- **Rejection flags were frozen.** Scoring rewrites the colour label, and the Gallery treats Red as rejected when a photo has no pick decision. For the formula fix this adds little (99 photos leave the mirrored set instead of 96). Among 3,472 re-scored photos without a decision, 5 would turn Red. Photos that would stop being Red were not sampled.
- **Running culling again after the re-score would change picks and rejections** and move more photos. That was not measured.
- WD and T9 were not connected. Their state is the scan from after their last backup; the session that ran those backups reports no later change.
- About 3,000 photos from 2024 were added to the library folder on 2026-12-17 and are not in the database yet. They are in neither plan.
- 312 database entries are in neither plan: 282 without a known camera or lens, 30 whose file is missing.
- A few `5.0.0` photos differ from the recompute by up to 0.13. The cause was not traced.

## Data and reproduction

[results.json](backup-plan-rescore-2026-12-16/results.json) holds every figure above. [sample.json](backup-plan-rescore-2026-12-16/sample.json) holds the stored and new general score of each sampled photo. Both contain ids only. The frozen library and drive lists contain file names, so they are not committed. Steps: [scripts/research/backup_plan_compare/README.md](../../scripts/research/backup_plan_compare/README.md).
