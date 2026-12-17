---
type: Plan
title: Selection confidence threshold T — pre-registration
description: "Pre-registered protocol for choosing the #638 confidence threshold T on fresh blind labels, with bins, sample and decision rule fixed before any label, plus the read-only count of selections each candidate T would revoke."
resource: docs/planning/localization-threshold-t-preregistration.md
tags: [planning, localization, bird-detection, labels, preregistration]
timestamp: 2026-12-17T21:45:00Z
okf_version: 0.2
status: draft
---

# Selection confidence threshold T — pre-registration (#638)

[Spec 09](../specs/pipeline-streamlining/09-automatic-selection.md) (D3, AC-12) blocks turning off the embedded bird detector until a confidence threshold T is recorded with its labels and no active `auto_select_rule` selection sits below it. This page fixes how T is chosen **before any label exists**.

**Draft: nothing here is in force until the owner accepts it.** The labelling run, T, the revoke and the detector switch are each the owner's decision. Tracked as af-7vus9 and af-n7z7q. On 2026-12-17 the owner decided three points: the 10% limit, agent judges with the owner's 60-box check, and the species run after the revoke (af-jtzyf). The rest is still a proposal.

## What it protects

- **Consumer outcome:** correct species labels once species classification relies on selected boxes alone. A box that isn't on a bird can put a wrong species on the Birds page and can hold a photo back through the unique-species cull block.
- **If no T passes:** the embedded detector stays on, and #638 stays blocked.
- **Never a cull:** the photo must not be culled, rejected or deleted for having no bird box (owner rule, 2026-12-15). A revoke rejects nothing itself. It can change the stored box and, once species runs again, change or remove the species label.
- **Protection that is kept:** agent cull turns a "remove" into "keep" when a photo holds the only one of its species in the group (`block_unique_species` in `modules/agent_cull/safety.py`). A photo can lose its species label because its box is below T. Agent cull then keeps it too, whether its selection was revoked or its newest run was declined (af-zccva). A "remove" recorded earlier is checked again when it is applied, approved or deleted: if the photo is now below T and has no species label, that group returns `stale_group_state` until the recommendation is rejected. A new review starts a new group. A photo that still has its old label is treated as labelled, so it isn't covered until species runs on it again. While `localization_authority_control.mode` is `off` (the default), that takes an overwrite run, and nothing schedules one. The owner delegated this choice to Jev on 2026-12-17 (0.91).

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

### A revoke does not always remove the box

`revoke_selection` restores the `bird_bbox` value the selection replaced, if the column still holds the selected box. Species ignores that older box after a revoke below T: with the embedded detector off it abstains until the photo gets a new selection (`stored_box_input` in `modules/bird_species.py`, af-x4ej7). The box itself stays in `bird_bbox` for anything else that reads it. `check-638` counts only active selections.

Counted read-only on 2026-12-16, for selections below each candidate T:

| T | Revoked | Older box comes back | of those, about the same box (IoU 0.5 or more) | "No bird" comes back | Never scanned |
|---:|---:|---:|---:|---:|---:|
| 0.40 | 1,936 | 1,214 | 748 | 680 | 42 |
| 0.50 | 3,355 | 2,138 | 1,363 | 1,141 | 76 |
| 0.60 | 5,044 | 3,228 | 2,110 | 1,697 | 119 |
| 0.70 | 7,356 | 4,816 | 3,271 | 2,368 | 172 |
| 0.80 | 11,785 | 7,829 | 5,568 | 3,677 | 279 |

<details>
<summary>SQL</summary>

```sql
-- session: default_transaction_read_only = on
WITH s AS (
  SELECT (s.evidence->>'confidence')::float AS c,
         s.projected_bird_bbox AS cur,
         -- revoke_selection restores the old value only if the column still holds the selected box
         CASE WHEN i.bird_bbox = s.projected_bird_bbox THEN s.previous_bird_bbox ELSE i.bird_bbox END AS old
  FROM image_localization_selections s JOIN images i ON i.id = s.image_id
  WHERE s.detector_key = 'bird' AND s.revoked_at IS NULL
    AND s.selected_by LIKE 'auto_select_rule/1:%'
), n AS (
  SELECT c, old,
         (old->>'x1')::float / (old->>'img_w')::float AS a1, (old->>'x2')::float / (old->>'img_w')::float AS a2,
         (old->>'y1')::float / (old->>'img_h')::float AS b1, (old->>'y2')::float / (old->>'img_h')::float AS b2,
         (cur->>'x1')::float / (cur->>'img_w')::float AS e1, (cur->>'x2')::float / (cur->>'img_w')::float AS e2,
         (cur->>'y1')::float / (cur->>'img_h')::float AS f1, (cur->>'y2')::float / (cur->>'img_h')::float AS f2
  FROM s
), o AS (
  SELECT *, greatest(0, least(a2, e2) - greatest(a1, e1)) * greatest(0, least(b2, f2) - greatest(b1, f1)) AS ov FROM n
), k AS (
  SELECT c, old, ov / nullif((a2 - a1) * (b2 - b1) + (e2 - e1) * (f2 - f1) - ov, 0) AS iou FROM o
), t(v) AS (VALUES (0.40), (0.50), (0.60), (0.70), (0.80))
SELECT t.v AS threshold, count(*) AS revoked,
       count(*) FILTER (WHERE old ? 'x1') AS older_box,
       count(*) FILTER (WHERE old ? 'x1' AND iou >= 0.5) AS about_same_box,
       count(*) FILTER (WHERE old->>'detected' = 'false' AND NOT old ? 'x1') AS no_bird,
       count(*) FILTER (WHERE old IS NULL OR old = 'null'::jsonb) AS never_scanned
FROM t JOIN k ON k.c < t.v GROUP BY t.v ORDER BY 1;
```

</details>

The table shows what the column goes back to. After a revoke below T, species abstains in every one of these cases. The "no bird" column can include failed scans, because its filter doesn't separate them. This comes from reading the code and counting rows; no revoke was run. A photo without a selection whose newest declined run is below the current T abstains as well (af-f1ws4).

## Labelling protocol

**Bins, fixed now.** Each bin includes its lower bound and excludes its upper one.

| Confidence | Selections | Labelled |
|---|---:|---:|
| 0.25 to 0.40 | 1,936 | 120 |
| 0.40 to 0.50 | 1,419 | 120 |
| 0.50 to 0.60 | 1,689 | 120 |
| 0.60 to 0.70 | 2,312 | 120 |
| 0.70 to 0.80 | 4,429 | 120 |
| 0.80 and above | 30,542 | 120 |

1. **Freeze.** Re-run the count, then write the candidate list with its SHA-256 before drawing. Leave out every image the owner labelled in #694 or #879.
2. **Draw.** Simple random sample per bin, with no cap per shoot. A cap would bias the rates; shoots are handled in the interval instead. Use one Python `rng = random.Random(638)` for every draw, and take `rng.sample(pool, k)` from a pool that holds one box per photo, sorted by image id. Draw in this order: the bins from lowest to highest, the no-bird controls, the on-bird controls, the owner's 60.
3. **Render.** One tile per selection: the whole photo with the box, and a crop of the box with a margin. Shuffle all bins together. Show no confidence, bin, species, file name or path.
4. **Label** (agent judges instead of people, with the owner's check in step 6: decided by the owner on 2026-12-17). Two independent agent judges give one label per box. If their labels differ in any way, a third judge labels the box without seeing theirs. The final label is the one at least two judges gave. If all three differ, the box is reported as "no majority". Its side, off-bird or on-bird, is the one at least two of the three labels fall on. A bin's off-bird count is the number of its 120 boxes whose side is off-bird, "no majority" boxes included. Report that share, the five label shares and the "no majority" share per bin.
   - `usable`: the main bird sits wholly inside the box.
   - `poor_crop`: on the main bird, but cut off, too loose or holding several birds.
   - `other_bird`: on a real bird that isn't the main one.
   - `off_bird`: no real bird in the box.
   - `unsure`.

   **Only `off_bird` and `unsure` count against a bin** (proposal, owner to confirm before labelling), and the page calls both off-bird. The other three are on a real bird, and spec 09 does not gate on framing. #694 used `wrong_target` for both `other_bird` and `off_bird`, so its labels don't map one to one.
5. **Controls.** Mix in 40 boxes with no bird in them and 40 on a bird, all from owner labels. Build both pools before any draw, with one box per photo:
   - **No bird, 57 photos:** the 13 `no_bird` frames of #694, and the 44 photos of #879 with at least one off-bird box (16 from v1 and 32 from v0, 4 photos have both). Use the off-bird box, or v1's if both are.
   - **On a bird, 444 photos:** the 91 remaining photos of #879 with an on-bird box (v1's if both are), and the 353 `usable` and `poor_crop` frames of #694.

   #879 left out every #694 photo, so the two sets don't overlap. Frames the owner marked `unsure` in either set are not used. Draw 40 from each pool. If a recount finds fewer than 40 in one, stop and change the protocol before labelling. No #694 `wrong_target` or `unsure` box is used. The controls are scored only as off-bird or on-bird, because #879 recorded no crop quality. Each of the first two judges, and the final side, must get at least 36 of the 40 right in both sets. Otherwise the labels are not used.
6. **Owner check.** The owner labels 60 boxes blind with the same five labels, drawn at random from the 720 sample boxes, controls left out. Agreement with the judges' final side is counted on off-bird or on-bird only. If they disagree on more than 6, stop and revise before choosing T.

## Decision rule

**T is the lowest of 0.25, 0.40, 0.50, 0.60, 0.70 and 0.80 for which every bin at or above it has at most 10% off-bird boxes.** T = 0.25 means nothing is revoked.

- The owner accepted the 10% limit on 2026-12-17. The number is borrowed from spec 03 AC-18, which limits a different measure: the cascade's false-positive rate on its independent strata.
- At 120 labels, a bin at exactly 10% has a 95% Wilson interval of about 6% to 17%. Report the interval for each bin, plus one that resamples shoots.
- Choose no T if a bin over the 10% limit has a higher off-bird share than at least one lower-confidence bin, with a one-sided Fisher exact p below 0.01. Test each such pair on its off-bird counts, with no correction for the number of pairs. A single result below 0.01 is enough. That would mean confidence does not order the boxes. Other reversals count as noise.
- Earlier owner labels are background and don't enter the decision. #879 had 3 of 17 off-bird at 0.6 to 0.8, and 4 of 92 at 0.8 and above.

### What the #694 labels suggest

Tabulated on 2026-12-16, after the bins, the 10% proposal and the stop rule were written and before any new label. The `off_bird` definition and the choice of controls were revised after seeing them. The stop rule was also narrowed in the commit that added this section (`ffebad32`): it had covered any pair of bins, and now covers only a bin over the 10% limit. That makes "no T" less likely. The owner can restore the wider rule before labelling. The #694 labels are development data from another sample.

- **Agent judges fit this question better than box quality.** In the 2026-11-05 calibration all four judges caught all 8 `wrong_target` boxes, and nearly every miss was a `poor_crop` ([rollout plan](localization-rollout-plan-2026-11-04.md)). But only one of those four passed the usable-box bar, and none of three did on 2026-11-09. No calibration has tested off-bird against on-bird alone, so step 5 decides.
- **The 10% limit is reachable, not safe.** 150 of the 390 labelled boxes are active rule selections today. At 0.80 and above, 14 of 123 were labelled `wrong_target`, `no_bird` or `unsure`, and the owner's notes put 7 of those 14 on another real bird. That sample also over-picked smaller birds. Weighted to the real mix of box sizes, the off-bird share is about 5%, or 7% if those 7 count. Only 19 large boxes support either figure.
- **Chance matters.** With 120 labels, a bin whose true rate is 8.5% fails the limit about 1 time in 5, and one at exactly 10% about 2 times in 5. If the top bin fails, no T passes and the embedded detector stays on.

## After T is chosen

All owner steps, in this order:

1. Confirm that the running version has af-x4ej7, af-f1ws4 and af-zccva, so species ignores older boxes and agent cull keeps the photos that lose a label. This comes first because once T is recorded, re-detecting a photo below T revokes its selection automatically (`apply` in `modules/localization_auto_select.py`).
2. Record T in `localization.auto_selection.min_confidence`, with a link to the labels.
3. Run `auto_select_selections.py revoke --below-confidence T`. Without `--confirmed` it only prints the count; compare that with the table above.
4. Approve the real revoke. The revoked photos keep their old species label until species runs on them again (see "Protection that is kept").
5. Run `auto_select_selections.py check-638`. It must pass before the embedded detector is turned off.
6. Turn off the embedded detector: set `bird_species.embedded_detector` to `false`.
7. Run species with `overwrite` on the revoked photos (owner, 2026-12-17). Only now does it clear their old labels, so agent cull keeps them. While the detector is on, an overwrite run relabels from the detector's own box and clears a label only where it finds no bird (`modules/bird_species.py`). `POST /api/bird-species/start` takes `image_ids` with `overwrite: true`. `revoke` prints only counts, so take the ids from the selections revoked with reason `below_confidence`.

## Revisions

Any change after the first label is listed here with its reason, and results are reported against both versions. None so far.

Before any label, on 2026-12-17, a review found steps that could be read two ways (af-n7z7q). These were settled, each as a proposal for the owner to confirm:

- how judge splits are resolved and reported;
- the random generator, the draw order, and the pools for the controls and the owner's 60;
- the 36-of-40 bar applies to each of the first two judges as well as the final side;
- "any lower-confidence bin" means at least one, with no correction for the number of pairs;
- a bin's off-bird count includes "no majority" boxes that fall on the off-bird side.

The page also now states what happens to the cull protection, the later narrowing of the stop rule, and how af-x4ej7 and af-f1ws4 settled the older-box case. Bins, sample sizes, the 10% limit and the candidate values for T did not change.

On 2026-12-17, still before any label, the owner decided three points (af-jtzyf): the 10% limit stands, agent judges label with the owner's 60-box check, and species runs with `overwrite` on the revoked photos once the embedded detector is off. Nothing else changed.
