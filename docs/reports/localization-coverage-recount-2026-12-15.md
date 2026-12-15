---
type: Report
title: Localization coverage recount after the v1 re-detection and automatic selection
description: Read-only recount of bird-tagged images on the live library DB (2026-12-15) for #638 and #810. 40,376 images; no current run is on the v0 detector; 31,636 have an active selection; the R2 shadow rule has evaluated every current run.
resource: reports/localization-coverage-recount-2026-12-15.md
tags: [localization, coverage, rollout, validation]
timestamp: 2026-12-15T02:49:45Z
okf_version: 0.2
---

# Localization coverage recount, 2026-12-15

This recount covers the second acceptance item of [#810](https://github.com/synthet/image-scoring-pipeline/issues/810): "the coverage table is recounted on [#638](https://github.com/synthet/image-scoring-pipeline/issues/638)". The previous recount is the 2026-10-25 table in [#694](https://github.com/synthet/image-scoring-pipeline/issues/694). Since then:
- the v0 runs were re-detected with v1 (#810);
- the af-gd4fm backfill switched on automatic selection (`auto_select_rule/1`) on 2026-12-10.

**Method.** Every query ran on the live `image_scoring` database (container `image-scoring-postgres`, ZEPHYR) inside `BEGIN TRANSACTION READ ONLY`, with `default_transaction_read_only=on`. `SHOW transaction_read_only` returned `on` before each query. Each transaction ended with `ROLLBACK`. Queries ran between 02:46:10 and 02:49:45 UTC. Nothing was written, and no config or flag changed.

"Bird-tagged" uses the same definition as #694 and `scripts/research/species_parity_858.py`: an image with a keyword whose `keyword_norm` starts with `bird`.

## Summary

| | 2026-10-25 | 2026-12-15 |
|---|---:|---:|
| Bird-tagged images | 38,479 | **40,376** |
| Active selection | 4,636 | **31,636** |
| No selection; current display-space run with a box | 28,475 | **2,295** |
| No selection; current run found no bird | 4,146 | **6,129** |
| No selection; current run disabled | — | **313** |
| No selection; legacy-only run | 1,162 | **3** |
| No selection; no current run | 60 | **0** |

The groups add up to the total (31,636 + 2,295 + 6,129 + 313 + 3 = 40,376).

- **Coverage:** every bird-tagged image now has a current run. 78.4% have an active selection, up from 12.0%.
- **The promotion gap is closed.** #694's gap of 28,475 runs that had a box but no selection is down to 2,295.
- **The open gap is no-detection.** 6,129 images, up from 4,146. That gap was out of scope for #694 and stays a separate Stage 5/7 item.

## 1. Current run by detector version (#810: v0 must be 0)

| detector_version | status | coord_space | Images |
|---|---|---|---:|
| `synthet/bird-detect-v0/bird_detect_v1.pt` | detected | display_normalized | 33,931 |
| `synthet/bird-detect-v0/bird_detect_v1.pt` | no_detection | display_normalized | 6,129 |
| `synthet/bird-detect-v0/bird_detect_v1.pt` | disabled | display_normalized | 313 |
| `legacy_unversioned` | terminal_error | legacy_unverified | 3 |
| `synthet/bird-detect-v0/bird_detect_v0.pt` (v0) | any | — | **0** |
| no current run | — | — | **0** |

**History, across all images.** All 21,371 runs from the v0 producer (`bird_detect_v0.pt`, run ids 1–21,401) are now non-current. The last of them was attempted on 2026-09-27. The library holds 82,179 current `bird_detect_v1.pt` runs, the latest attempted on 2026-12-14 00:32.

```sql
WITH bird AS (
  SELECT DISTINCT ik.image_id FROM image_keywords ik
  JOIN keywords_dim kd ON kd.keyword_id = ik.keyword_id
  WHERE kd.keyword_norm LIKE 'bird%'),
cur AS (
  SELECT r.* FROM image_localization_runs r
  WHERE r.detector_key = 'bird' AND r.is_current),
sel AS (
  SELECT DISTINCT image_id FROM image_localization_selections
  WHERE detector_key = 'bird' AND revoked_at IS NULL)
SELECT COALESCE(c.detector_version,'(no current run)') AS detector_version,
       COALESCE(c.status,'-') AS status, c.coord_space, count(*) AS images
FROM bird b LEFT JOIN cur c ON c.image_id = b.image_id
GROUP BY 1,2,3 ORDER BY 1,2,3;

-- history, all images
SELECT detector_version, is_current, count(*) AS runs, min(id), max(id), max(attempted_at)
FROM image_localization_runs WHERE detector_key='bird' GROUP BY 1,2 ORDER BY 1,2;
```

## 2. Box, no_detection or disabled, with or without a selection

| Current run status | With selection | Without selection |
|---|---:|---:|
| detected (has a box) | 31,636 | 2,295 |
| no_detection | 0 | 6,129 |
| disabled | 0 | 313 |
| terminal_error (legacy) | 0 | 3 |
| **Total** | **31,636** | **8,740** |

Active selections by source:

| selected_by | Images | On the image's current run |
|---|---:|---|
| `auto_select_rule/1:1a2a6976fd483e8d` (af-gd4fm) | 27,002 | yes |
| `v1_regate_rule/3:a1c2e1f64b24cc79` | 4,375 | no |
| `v1_regate_rule/4:cf252cfe8b5876e2` | 240 | no |
| `bbox_review_20261023/jev` | 19 | no |

The 4,634 selections on a non-current run are the older gated selections. They point at their own rule runs (`v1_regate_rule/3` and `/4`) or at the reviewed run, so this is expected, not stale data.

```sql
WITH bird AS (
  SELECT DISTINCT ik.image_id FROM image_keywords ik
  JOIN keywords_dim kd ON kd.keyword_id = ik.keyword_id
  WHERE kd.keyword_norm LIKE 'bird%'),
cur AS (
  SELECT r.* FROM image_localization_runs r
  WHERE r.detector_key = 'bird' AND r.is_current),
sel AS (
  SELECT DISTINCT image_id FROM image_localization_selections
  WHERE detector_key = 'bird' AND revoked_at IS NULL)
SELECT COALESCE(c.status,'(no current run)') AS current_status,
       (s.image_id IS NOT NULL) AS has_selection, count(*) AS images
FROM bird b LEFT JOIN cur c ON c.image_id = b.image_id LEFT JOIN sel s ON s.image_id = b.image_id
GROUP BY 1,2 ORDER BY 1,2;

-- selections by source, and whether each sits on the current run
SELECT x.selected_by, (x.localization_run_id = c.id) AS on_current_run, count(*)
FROM image_localization_selections x JOIN bird b ON b.image_id = x.image_id
LEFT JOIN cur c ON c.image_id = x.image_id
WHERE x.detector_key='bird' AND x.revoked_at IS NULL GROUP BY 1,2;
```

## 3. R2 accept/abstain split (#694 rule, shadow)

The authority is in `shadow`, with 0 policy approvals and selection freshness off. There are 103,261 evaluations; the last one is from 2026-12-14 02:32 UTC. Every current run of a bird-tagged image has an evaluation under `bird-694-promotion-rule/1`. The table uses the latest evaluation per run.

| Outcome | Reason | Images | With selection | Without selection |
|---|---|---:|---:|---:|
| **accept** | `r2_eligible` | **23,519** | 22,388 | 1,131 |
| abstain | `outside_artifact_scope` | 6,288 | 0 | 6,288 |
| abstain | `outside_original_population` | 5,668 | 5,472 | 196 |
| reject | `confidence_below_threshold` | 4,089 | 3,207 | 882 |
| reject | `region_count_outside_rule` | 812 | 569 | 243 |
| abstain | `unknown_producer_scope` (v0) | **0** | — | — |
| **Total** | | **40,376** | 31,636 | 8,740 |

- **No v0 abstentions remain.** The 21,032 `unknown_producer_scope` abstentions behind #810 are gone.
- **R2 judged 28,420 runs** (accept or reject), and accepted 82.8% of them. On 2026-11-04 it had judged 9,171 and accepted 71%.
- **Where `outside_artifact_scope` comes from:** no_detection runs (5,974), disabled runs (311) and the 3 legacy runs.
- **Accepted but unselected:** 1,131 images. These are proposals only; shadow mode creates no selections.

```sql
WITH bird AS (
  SELECT DISTINCT ik.image_id FROM image_keywords ik
  JOIN keywords_dim kd ON kd.keyword_id = ik.keyword_id
  WHERE kd.keyword_norm LIKE 'bird%'),
cur AS (
  SELECT r.* FROM image_localization_runs r
  WHERE r.detector_key = 'bird' AND r.is_current),
sel AS (
  SELECT DISTINCT image_id FROM image_localization_selections
  WHERE detector_key = 'bird' AND revoked_at IS NULL),
ev AS (
  SELECT DISTINCT ON (e.run_id, e.policy_hash) e.run_id, e.policy_hash, e.outcome, e.reason
  FROM localization_authority_evaluations e
  ORDER BY e.run_id, e.policy_hash, e.created_at DESC, e.id DESC)
SELECT p.rule_id, ev.outcome, ev.reason, c.status, (s.image_id IS NOT NULL) AS has_selection, count(*) AS images
FROM bird b JOIN cur c ON c.image_id = b.image_id
JOIN ev ON ev.run_id = c.id
JOIN localization_authority_policies p ON p.policy_hash = ev.policy_hash
LEFT JOIN sel s ON s.image_id = b.image_id
GROUP BY 1,2,3,4,5 ORDER BY 1,2,3,4,5;
```

## What this means for #810 and #638

- **#810:** both acceptance items hold.
  - The v0 route was chosen (D3: re-detect with v1), and no current run remains on v0.
  - The coverage table is recounted here.
  - Recommendation: **close** #810. The owner decides; this report doesn't close it.
- **#638 (BioCLIP detector removal gate):** this gate was waiting on selection coverage. That coverage has gone from about 4.6k to 31,636 of 40,376 bird-tagged images. The remaining 8,740 without a selection are mostly no_detection (6,129) and runs with a box that no rule selected (2,295). Whether 78% coverage is enough to drop the embedded detector is still the owner's call under the #638 checklist.

Not covered here: per-shoot breakdowns, scene-label coverage, and anything in the near-dupe study snapshots, which keep their own frozen boxes.
