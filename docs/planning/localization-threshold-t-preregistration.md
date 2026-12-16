---
type: Plan
title: Selection confidence threshold T — pre-registration
description: "Pre-registered protocol for choosing the #638 confidence threshold T on fresh blind labels, with bins, sample and decision rule fixed before any label, plus the read-only count of selections each candidate T would revoke."
resource: docs/planning/localization-threshold-t-preregistration.md
tags: [planning, localization, bird-detection, labels, preregistration]
timestamp: 2026-12-16T18:30:00Z
okf_version: 0.2
status: draft
---

# Selection confidence threshold T — pre-registration (#638)

[Spec 09](../specs/pipeline-streamlining/09-automatic-selection.md) (D3, AC-12) blocks turning off the embedded bird detector until a confidence threshold T is recorded with its labels and no active `auto_select_rule` selection sits below it. This page fixes how T is chosen **before any label exists**.

**Draft: nothing here is in force until the owner accepts it.** The labelling run, T, the revoke and the detector switch are each the owner's decision. Tracked as af-7vus9.

## What it protects

- **Consumer outcome:** correct species labels once species classification relies on selected boxes alone. A box that isn't on a bird can put a wrong species on the Birds page and can hold a photo back through the unique-species cull block.
- **If no T passes:** the embedded detector stays on, and #638 stays blocked.
- **Never a cull:** a photo whose selection is revoked only loses a species label. It must not be culled, rejected or deleted for having no bird box (owner rule, 2026-12-15).

## What each T would revoke

Active `auto_select_rule/1` selections, counted read-only on the live database on 2026-12-16 at 18:27 UTC. Total 42,327, none without a confidence.

| T | Selections below T | Share | Shoots touched |
|---:|---:|---:|---:|
| 0.30 | 687 | 1.6% | 208 |
| 0.35 | 1,309 | 3.1% | 263 |
| **0.40** | **1,936** | **4.6%** | **287** |
| 0.45 | 2,619 | 6.2% | 309 |
| **0.50** | **3,355** | **7.9%** | **318** |
| 0.55 | 4,162 | 9.8% | 335 |
| **0.60** | **5,044** | **11.9%** | **348** |
| 0.65 | 6,054 | 14.3% | 361 |
| **0.70** | **7,356** | **17.4%** | **373** |
| 0.75 | 9,122 | 21.6% | 387 |
| **0.80** | **11,785** | **27.8%** | **399** |

Bold rows are the candidates for T. The 4,667 selections from other selectors are not affected, because the revoke is limited to `auto_select_rule`.

<details>
<summary>SQL</summary>

```sql
-- session: default_transaction_read_only = on
WITH s AS (
  SELECT s.image_id, (s.evidence->>'confidence')::float AS c, i.folder_id
  FROM image_localization_selections s JOIN images i ON i.id = s.image_id
  WHERE s.detector_key = 'bird' AND s.revoked_at IS NULL
    AND s.selected_by LIKE 'auto_select_rule/1:%'
), t(v) AS (VALUES (0.30),(0.35),(0.40),(0.45),(0.50),(0.55),(0.60),(0.65),(0.70),(0.75),(0.80))
SELECT t.v AS threshold,
       count(*) FILTER (WHERE s.c < t.v) AS revoked,
       round(100.0 * count(*) FILTER (WHERE s.c < t.v) / count(*), 1) AS pct,
       count(DISTINCT s.folder_id) FILTER (WHERE s.c < t.v) AS shoots,
       count(*) AS total, count(*) FILTER (WHERE s.c IS NULL) AS no_conf
FROM t CROSS JOIN s GROUP BY t.v ORDER BY 1;
```

</details>

## Labelling protocol

**Bins, fixed now:**

| Confidence | Selections | Labelled |
|---|---:|---:|
| 0.25 to 0.40 | 1,936 | 120 |
| 0.40 to 0.50 | 1,419 | 120 |
| 0.50 to 0.60 | 1,689 | 120 |
| 0.60 to 0.70 | 2,312 | 120 |
| 0.70 to 0.80 | 4,429 | 120 |
| 0.80 and above | 30,542 | 120 |

1. **Freeze.** Re-run the count, then write the candidate list with its SHA-256 before drawing. Leave out every image labelled in #879, whose bins were chosen after the data.
2. **Draw.** Simple random sample per bin, seed 638, with no cap per shoot. A cap would bias the rates; shoots are handled in the interval instead.
3. **Render.** One tile per selection: the whole photo with the box, and a crop of the box with a margin. Shuffle all bins together. Show no confidence, bin, species, file name or path.
4. **Label.** Two independent agent judges answer "is this box on a bird?": yes, no or unsure. Yes means most of one bird is inside and the box isn't mostly background. A third judge settles splits. Anything still unsure counts as not on a bird.
5. **Controls.** Mix in 40 boxes drawn on places with no bird and 40 owner-confirmed bird boxes from #879. If the judges get fewer than 36 of either 40 right, the labels are not used.
6. **Owner check.** The owner labels a random 60 blind. If they disagree with the judges on more than 6, stop and revise before choosing T.

## Decision rule

**T is the lowest of 0.25, 0.40, 0.50, 0.60, 0.70 and 0.80 for which every bin at or above it has at most 10% of boxes not on a bird.** T = 0.25 means nothing is revoked.

- The 10% limit is a proposal, taken from the false-positive limit in spec 03 AC-18. The owner confirms or changes it before labelling.
- At 120 labels, a bin at exactly 10% has a 95% Wilson interval of about 6% to 17%. Report the interval for each bin, plus one that resamples shoots.
- If the rates do not fall as confidence rises, report that and choose no T.
- The earlier #879 rates (3 of 17 off-bird at 0.6 to 0.8, 4 of 92 at 0.8 and above) are background. They don't enter the decision.

## After T is chosen

All owner steps, in this order:

1. Record T in `localization.auto_selection.min_confidence`, with a link to the labels.
2. Run `auto_select_selections.py revoke --below-confidence T`. Without `--confirmed` it only prints the count; compare that with the table above.
3. Approve the real revoke.
4. Run `auto_select_selections.py check-638`. It must pass before the embedded detector is turned off.

## Revisions

None. Any change after the first label is listed here with its reason, and results are reported against both versions.
