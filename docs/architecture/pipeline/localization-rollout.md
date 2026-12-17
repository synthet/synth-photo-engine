---
type: Architecture Plan
title: Early Localization — Eight-Stage Rollout
description: Staged rollout for moving bird/object localization ahead of downstream inference while preserving full-frame semantics and pipeline convergence.
resource: architecture/pipeline/localization-rollout.md
tags: [pipeline, architecture, localization, bird-detection, rollout]
timestamp: 2026-11-05T18:30:00Z
okf_version: 0.2
status: stable
---

# Early localization — eight-stage rollout

This document defines an additive, reversible rollout for making object regions available soon
after metadata processing. The initial provider is the existing bird detector, but persistence and
phase boundaries are generic so another object class does not require another one-off JSON column
or hidden downstream side effect.

This is a **target design**, not a description of behavior already present in production. The
current graph and its implementation are documented in [phase-graph.md](phase-graph.md) and
[phases/bird-species.md](phases/bird-species.md).

## Consolidated status (2026-10-04)

This page is the status of record, with operational updates through 2026-11-05.
Epic #345's issue body still describes September 2026
(the live import "not yet run", stage 4 "open questions pending"). Replacing that body
needs a token that can edit issues; this page and #527 are the update.

This page remains the design of record for the eight stages. Later plans that change a stage
are folded into the table, not into a second rollout:

- [pipeline streamlining](../../planning/pipeline-streamlining.md) (#410) and its
  [spec hub](../../specs/pipeline-streamlining/INDEX.md)
- [blockers and decision register](../../specs/pipeline-streamlining/07-blockers-and-decisions.md)
  (historical snapshot 2026-09-25, with a 2026-10-04 delta at the top)
- [subject-aware culling evidence](../../planning/subject-aware-culling-evidence.md)
- [updated rollout plan, 2026-11-04](../../planning/localization-rollout-plan-2026-11-04.md), with the owner's production rule

Diagrams of the data model, box flow, authority lifecycle and stage gates are in
[localization-diagrams.md](localization-diagrams.md).

**Status 2026-11-11 ([#694 owner validation](../../reports/localization-owner-validation-694-2026-11-11.md)):**

- **#694 gate failed; nothing promoted.** The owner labelled all 390 frames. Large 121/130 (lower bound
  0.874), medium 86/129 and small 79/126 all miss the 0.90 bar, mostly on poor crops. Active selections
  are unchanged.
- **Next:** label a sample of current production selections under the same standard, to separate a
  stricter standard from weaker crops in this cohort.

**Status 2026-11-05 ([rollout summary](../../reports/localization-rollout-summary-2026-11-04.md)):**

- **Partly in production.** Localization runs on new images and region BioCLIP is live. Automatic
  promotion is in `shadow` with 0 approvals, and `bird_bbox` is still the production read.
- **Owner direction (2026-11-04).** The target is a fully automated workflow. Judge panels and labels
  may calibrate it but are never a production step. #345 is reopened.
- **Authority runtime delivered and dormant** (#697 to #710, migrations 0045 to 0048). Production is at
  0048. Shadow scan: 6,504 R2 accepts, stopped at cursor 239,048 of 241,459 because the WebUI has been
  down since the laptop slept on 2026-11-03.
- **Coverage.** 4,665 active selections. R2 alone cannot reach detector removal, because 21,032 v0 runs
  are outside its producer scope (#810).
- **#780 shadow agreement.** Code merged in #802 and #803, full-size AC-9 passed at 129 of 131, and the
  owner review missed the bar: 12.0% of false-eye regions removed, 2.6% of birds lost. Agreement stays a
  shadow measurement. About 72% of false-eye regions are real birds with a misplaced eye mark, which moves
  to `image-scoring-model#48`.
- **Gate tooling.** `promotion_694_gate.py` merged in #807. One of three judges has qualified.

**Status 2026-10-26 ([promotion-gate continuation](../../reports/localization-promotion-gate-2026-10-26.md)):**

- **#683 superseded by #694.** Extra shadow runs do not become species inputs without selections.
  #694 pre-registers a fresh promotion gate over the existing unselected runs.
- **R2 frozen; calibration fails its prerequisite.** Confidence >= 0.70, at most three regions;
  small remains geometry-only. Antigravity scores 19/20; Codex and Claude each score 17/20.
  Only one judge meets the frozen 18/20 requirement; three must qualify. No fresh validation,
  promotion or flag activation occurred. Claude's deferred-read hook defect was repaired with
  owner approval; 11 installed tests and 40 actual image reads verify it.
- **Backfill and freeze complete.** The separate worker completed chunk 024 at 14:20 UTC. All
  24 driver markers match their input checksums. The cohort has 30,046 runs; the fresh sample
  has 390 frames (130 per size band), excluding 1,467 prior sample/control IDs.
- **WebUI restored.** Health is 200, job 7049 is interrupted after recovery, and the localization
  lane has no hold. The live suitability API verifies independent global/culling evaluation sets
  and null composite partial correlations; browser rendering was not re-tested.
- **Backup.** A fresh local archive passed a complete archive read, with no pruning or mirror.
  #638's full compatibility-release and selection-coverage gates remain open.

**Status 2026-10-25:**

- **Disagreement recount (read-only).** Legacy/view disagreements are now **6 selected, 0
  unselected**. The image-scoring-skills backfill replaced the imported runs, so the view falls back
  to the column for those images. The 6 are exactly the review's held items (Jev confidence ≤ 0.5);
  they keep serving the selection's box when the flag is on. The 43-disagreement gate is closed.
- **#407 closed.** Phase graph follow-ups from the
  [review](../../reports/phase-graph-review-2026-10-24.md) are filed as #681 (C-1), #682 (C-2),
  #683 (C-3: localization attempt-before `bird_species`, which cuts embedded-detector use) and #684
  (C-4).
- **Still gating #638.** A full v9.2.0 compatibility release, and BioCLIP detector removal, which
  waits until selections cover about 33.8k bird-tagged images. The stored-box parity probe
  (2026-10-24, 40 images) agreed on top-1 species for 37 but on the box for only 9, so the
  `bird_species.embedded_detector` flag stays `true`.

**Status 2026-10-23 ([Stage 8 readiness report](../../reports/localization-stage8-readiness-2026-10-23.md)):**

- **#660 repair complete** at 19:09 UTC: 33,753 of 33,753 target full-frame vectors, with
  preservation checks unchanged. Three originals (71048, 71062, 71135) are zero-filled on disk
  and were excluded with their rows unchanged.
- **WebUI is running v9.2.0** since 20:32 UTC. The #653 lane-hold field is live, and #639 is
  closed.
- **Gallery.** The normalized consumer merged as gallery #185 (default off), after contract sync
  #187.
- **Rollback drill passed.** `read_normalized_first` on → off against the running service: 143
  images checked per phase, 0 mismatches, 0.04 s switch each way, and `config.json` restored
  byte-identical. The flag stays false.
- **Disagreements reviewed without human labels** (swarm judges + Jev, late 2026-10-23): 25 of the 31 selected images were resolved (19 re-projected, 6 revoked), leaving 6 selected and 7 unselected. Zero-filled originals: Jev chose keep.
- **Disagreements: 43, not 31.** The 31 selected images differ materially, not by 1 px; two are
  on different birds. 12 unselected images would replay a stale imported payload. Owner review is
  pending.
- **`scripts/backfill_bird_bbox.py` rerouted** to queue localization jobs (#664).
- **Still gating #638.** A full compatibility release; owner review of the 43; and BioCLIP's
  embedded detector, which still crops species for about 33.8k bird-tagged images with no
  selection.

**Status 2026-10-22 (#655):**

- **Merged to `master`.** The #646 selection-ownership guard for legacy bbox writes
  (PR #647) shipped in **v9.1.2** (PR #648). Merged after that release: the
  selection-aware compatibility reader and the additive migration **0043**
  `image_bird_bbox_compat` view (PR #652, `localization.read_normalized_first`
  still false), the masked focus-grid fix the evidence overlay needs (#649, PR #651),
  and #639 outage-hold visibility in drive status and diagnostics (PR #653). #639
  stays open: an indefinite hold still needs a restart. *(Later: #706 removed the indefinite
  hold; see the as-built note under Stage 4.)*
- **Deployed 2026-10-22 23:13 UTC (#661).** After a verified backup
  (`image_scoring_20261022_180151.dump`, full archive read), revision **0043** was
  applied. The installed `image_bird_bbox_compat` view matched the Python reader on
  5,137 images (all 4,675 selections, 449 unselected controls, imported samples) in
  0.2 s; the 31 known disagreements remain. **v9.2.0** (#659) releases #651–#654.
  `read_normalized_first` and the gallery switch stay off. WebUI stays stopped until
  the repair below finishes, so the automatic lane is idle and no service has
  loaded v9.2.0 yet.
- **Gallery.** The default-off normalized consumer is implemented and verified
  locally in image-scoring-gallery (58 focused Vitest cases, renderer and Electron
  typechecks, view parity over 5,137 images). It is not committed.
- **BioCLIP repair (#641).** The approved resume started 2026-10-21 21:09 UTC and
  stopped after a decode failure on image 36503, whose original is missing.
  Reconciliation at 01:35 UTC on 2026-10-22 verified **9,920** rebuilt repair
  images (7,920 from this run) and **23,844** remaining, with 50,291
  `bioclip_2_image` and 4,029 `bioclip_2_crop` vectors. Later on 2026-10-22, after a
  fresh verified backup, the owner-approved removal deleted the database records of
  the **8** images whose originals are missing (tombstones in `deleted_images`; no
  files changed), leaving **23,836** repair images. The owner approved the resume;
  it started at 23:25 UTC under #660 with a 14-hour cap, fresh preservation baselines
  and all sources present, and had rebuilt 2,840 by 00:16 UTC at about 0.93 images/s.
- The cascade pilot stays stopped pending a reviewed recovery policy.

**Operational continuation 2026-10-18:** the [#416 timing report](../../reports/timing-baseline-2026-10-18.md)
records three complete repeats on 170 pinned images and a separate ten-image local
control. Routed YOLO includes full-frame PNG serialization; disabled keypoint calls
were invalid and are excluded from inference results. The report retains unsupported
provider and memory limits, so #416 remains open for review. No detector/rendition
default or consumer gate changed.

**Cascade pilot 2026-10-19:** the frozen 200-image shadow replay stopped at its
three-error limit after 38 images: one detected, 34 no detection, three retryable
errors. Two renditions differed from their bird-run identities and one image
failed decoding. All eight protected-state digests matched; no pilot is running.
Read-only diagnosis on October 20 found changed source fingerprints for both
rendition mismatches; decode route, orientation and dimensions still match.
The third image now decodes and matches its stored rendition. A source-only
audit of the frozen 200 found four changed identities and 196 matches, with
all 473 localization rows unchanged. Full replay remains blocked pending a
reviewed recovery policy. Bird refresh must follow completion or explicit
reconciliation of the BioCLIP repair to preserve its state fingerprints.
A verified local backup and an exact BioCLIP repair preflight
are retained. After owner confirmation, 4,029 proven crop vectors were moved
to `bioclip_2_crop` with exact payload and non-target preservation checks;
then, after separate owner approval and a fresh backup, exactly 33,764 frozen
mixed vectors were deleted. All non-target embedding rows were preserved.
The separately approved full-frame rebuild pilot then passed: 200/200 exact
IDs, valid normalized 768-d vectors, zero decode failures and unchanged
protected/non-target state. Backfill took 199.71 seconds; peak sampled GPU use
was 2,619 MiB and child peak RSS about 4.04 GiB. WebUI is restored and healthy.
Post-pilot counts were 40,571 full-frame vectors and 4,029 crop vectors. The
owner approved the remaining 33,564 rebuilds under a 12-hour cap. That run
started at 01:39:52 UTC on October 20 but was interrupted by a Windows restart
at 02:21 UTC. Reconciliation verified 2,000 surviving repaired vectors, all
valid, with unchanged pilot/non-target/protected-state fingerprints. Current
counts are 42,371 full-frame and 4,029 crop vectors; 31,764 repair IDs remain.
WebUI is restored and health returns HTTP 200. A controlled resume passed its
read-only preflight and focused tests, but needs a renewed budget because the
original deadline expired. A 14-hour cap is proposed from observed throughput;
no retry has started and completion is not claimed.
See the
[continuation report](../../reports/localization-continuation-2026-10-19.md).

**Stage 8 readiness audit 2026-10-20:** the dormant normalized reader uses
current shadow runs rather than active production selections. A read-only
probe across all 4,675 active selections found that its output would change
legacy box geometry on 4,646 images. All selected regions reproduce their
recorded projections; 31 legacy column values differ from those projections
and need separate reconciliation. No production caller currently uses the
helper, and gallery still reads the legacy column. The flag remains false.
The 67 focused tests pass but do not cover competing shadow and selected
artifacts. Selection-aware reader semantics, cross-repo contract migration,
actual rollback telemetry and a full compatibility release remain required
under #638; no retirement or flag change ran. A subsequent local helper patch
passed 76 focused tests and a read-only probe reproducing all 4,675 selection
projections exactly, plus 449 unselected native controls retaining legacy output.
The 31 pre-existing legacy/selection disagreements remain unresolved.
An October 21 read-only historical comparison shows all 31 still matched their
selection projections in the October 5 backup and already held today's legacy
values in the October 10 backup. Twenty-nine match native detector geometry
exactly; all 31 are within one pixel. The responsible writer and box quality
remain unproven. The generic bbox update helper still bypasses selection
ownership at that audit checkpoint. After owner approval, the local #646 patch
routes this helper through the transactional selection guard; 42 unit/adjacent
and three actual PostgreSQL interleaving tests pass. It is not committed or
deployed. The legacy backfill still produces no normalized runs and remains a
retirement/routing gate.

At 22:40 UTC the refreshed embedding preflight was held by real image-state
drift. Offline comparison to the recovery dump found 28 repair images differing
only in `cull_decision` and `pick_status`. Other protected categories, surviving
vectors and non-target embeddings still pass. Preserve current culling choices
and reconcile a new preservation checkpoint before any resumed execution;
the earlier passed preflight is historical. At 22:56 UTC, a new unaccepted
checkpoint proposal passed read-only preflight while preserving those 28 current
culling choices. A SELECT-only reconstruction reproduced the original image
digest using exactly their old pairs, and a fresh verified backup matched all
32 fields for every repair image. Sixteen guard/selector tests passed. The
controller requires the exact proposed checkpoint hash plus renewed runtime
approval before apply; the host requires it before any service pause. No resume
has launched, and this does not satisfy the final repair gate.

**Stage 7 diagnostic preparation, October 21 UTC:** a local #639 patch exposes
JSON-safe lane hold state through drive status and a scoped diagnostic anomaly.
It preserves the existing outage scheduling policy. The simulated three-outage
then healthy-detector regression and surrounding lane/policy/auto-drive checks
pass (119 tests); OpenAPI cases and frontend typechecking also pass. A live HTTP
poll still lacks the added field, so running-service activation is not verified.
Checkpoint/runtime approval remains pending. UTC date rollover also requires a
fresh backup admission check before any prepared resume can launch.
The prepared host/controller now bind a fresh execution-backup proof to the
unchanged proposed state and validate it before pausing WebUI. Twenty-eight
admission/selector tests pass; the full new backup-to-proof path is unrun and
approval remains pending. The locally prepared v9.1.1 bump does not count as a
delivered compatibility release or change any rollout gate.

The additive legacy import created **1,159** current bird runs and **1,113** regions
after a fresh verified backup. Read-only postflight found **77,993** current bird
runs and zero remaining non-null legacy boxes eligible for import. This runs no
inference and does not project `bird_bbox`. The #641 code fix is deployed, but its
data repair is partly applied: **4,029** proven crops moved on October 19,
**33,764** mixed vectors removed (2,000 rebuilt and verified, 31,764 remaining),
and **40,371** valid full-frame vectors preserved. A frozen image-ID
selector is required so the rebuild does not fill unrelated gaps.

Automatic-lane job **7034** completed 357 images: 271 detected, 59 no detection,
27 disabled, and zero failed actions. This adds a live completion observation;
production retry timing remains unobserved. Stage 6 now belongs to research epic
[#645](https://github.com/synthet/image-scoring-pipeline/issues/645), preserving
full-frame scoring/culling defaults and its owner-labelled burst prerequisites.

**Update 2026-10-05:** #558–#561 are merged. Stage 4's exit-gate code is on `master`; the gate
itself waits on one live lane cycle (an operator step). S4-4 was revisited and kept.

**Operational update 2026-10-07:** #368 is merged in
[PR #575](https://github.com/synthet/image-scoring-pipeline/pull/575) and closed.
Production is on migration **0040**. A verified database backup and a successful
full restore preceded a bounded live batch: three existing folders, 34 images,
15 completed jobs. All three culling parents waited for their linked children;
the six delegated stage projections matched child outcomes and timestamps.
Aggregate quality scores were preserved. See the
[operations report](../../reports/localization-rollout-operations-2026-10-07.md)
and [deployment and rollback procedure](../../technical/RUNS_QUEUE_AND_RESTART.md#deployment-and-rollback-0040).
These were explicit legacy-image submissions. Production still has no images
indexed after the enablement boundary and no current retryable localization
runs, so this batch does **not** meet the Stage 4 automatic-lane exit gate.
An isolated real-clock exercise verified automatic admission, bounded retries,
recovery and exhaustion. It exposed a strict phase-transition retry bug; the
minimal runner fix and PostgreSQL regression are now merged in
[PR #577](https://github.com/synthet/image-scoring-pipeline/pull/577).
Cloud continuation verified 103 focused unit/PostgreSQL tests with zero skips.
The operations report includes the evidence and a
[read-only preflight](../../reports/localization-rollout-operations-2026-10-07.md#read-only-preflight-for-the-next-production-cycle).

**Continuation 2026-10-08:** the strict retry fix merged in
[PR #577](https://github.com/synthet/image-scoring-pipeline/pull/577) with eight
successful checks and is loaded into the restarted backend. Three isolated
PostgreSQL repair regressions passed with zero skips. The four remaining
selected-region keypoint gaps were filled: all 4,401 active selected regions now
have final outcomes (4,370 detected, 31 no_keypoints). The canonical selected-region
species shadow comparison classified all 4,401 images with zero skips, finding
977 changed labels and 272 newly labelled images under its 360-species / 0.1
snapshot. The later workspace #422 policy (369 species / 0.5) needs its own
comparison before promotion. Production still has zero new images
after the enablement boundary and zero current retryable bird-localization runs;
the automatic-lane gate remains pending. See the
[continuation report](../../reports/localization-rollout-continuation-2026-10-08.md).

**Live observation 2026-10-09:** twelve user-supplied wildlife NEFs entered
the live automatic lane after metadata through jobs **6939** and **6941**.
Both completed: ten detected, one no detection, and one expected scene-route
skip, with no retryable failures. This verifies automatic admission and
completion while core work is idle. Normal indexing of two other new NEFs
overwrote `images.created_at` with their older camera capture dates, leaving
them outside the new-image boundary. The documented one-live-cycle observation
condition is met; production retry backoff remains unobserved and the normal
indexing boundary defect remains open. See the
[dated live report](../../reports/localization-stage4-live-nef-2026-10-09.md).

**Boundary fix delivered 2026-10-09:** [PR #585](https://github.com/synthet/image-scoring-pipeline/pull/585)
changed the new-image policy to `images.registered_at`, preserving eligibility when
indexing stores an older camera capture date in `created_at`. Migration **0041** was
verified live. The staged NEFs and their database rows were subsequently removed;
the live report remains historical evidence. Production retry timing remains
unobserved. See the [October 9 handoff](../../reports/localization-rollout-next-steps-2026-10-09.md).

**Species-policy continuation 2026-10-10:** the frozen 369-species / 0.5
comparison completed **4,401/4,401** distinct expected predictions with zero final
skips. Outcomes: 2,961 unchanged labels, 753 changed labels, 234 newly labelled,
403 new abstentions and 50 abstentions in both results. Byte-identical local
staging bypassed repeated mounted-source ExifTool timeouts; two retained controls
matched exactly. The final merge verified frozen inputs/baseline, retained
successes, decode/crop provenance and 1,660 source/staged hash bindings. This is
stored-label agreement evidence; labelled validation and promotion remain separate
gates. No keywords or rollout flags changed. See the
[validation report](../../reports/localization-species-policy-validation-2026-10-10.md).

Stage sections below stay the original design. Where a section's own status heading is older
than this table, this table wins.

**Agent-panel gates 2026-10-12:** selected-region species on the existing
large/medium cohort recorded a passing gate and 200/200 production-path parity.
The fresh rule/4 small-box geometry gate passed, but species on those small crops
failed its registered precision requirement (Wilson lower bound **0.8123**, below
**0.85**). Cascade AC-17/AC-18 passed (TIGHT 98/141 versus YOLO 97/140; independent
recall 65/78 versus 63/78; false positives 5/71). Four-judge quorum and thresholds
were preserved; low-confidence split decisions remained unresolved. These are
agent-panel labels, not owner species/box-quality labels. No promotion, flag
change or species refresh occurred. Geometry-only small promotion needs a
consumer exclusion before those selections feed species. See the
[gate report](../../reports/localization-agent-panel-gates-2026-10-12.md).

**Delivery:** [PR #594](https://github.com/synthet/image-scoring-pipeline/pull/594)
merged the selection-based species reader, strict floor, ExifTool retry, shadow
cascade persistence and gate reports into `master` at `0e24a43`. #592 closed
automatically with the merge; live flag enablement and cohort refresh were not
performed. Use [the current handoff](../../../NEXT_STEPS.md) for those remaining
tasks. Code delivery does not override the failed small-species gate.

**Geometry-only follow-up 2026-10-13 (#593):** the follow-up implementation
excludes selections with unpadded normalized area < 0.005 from region species;
ordinary jobs use legacy inference and `bioclip` provenance. Exactly 0.005 stays
eligible. A transaction locks the image before checking active selection ownership
on every species box-write path. The tracked refresh operator admits only the
hash-bound frozen 369-name large/medium cohort and matching selected geometry.
Implementation delivery is pending; production activation stopped at preflight:
270 of 274 rule/4 rows ready, four production boxes changed. All 4,401 existing
selection identities/geometries match and job 6945 is paused. No selections,
flags or species state changed. See the
[implementation and stopped activation report](../../reports/localization-geometry-only-activation-2026-10-13.md).

**Activation 2026-10-15 (#592, #593):** Stage 5 is live.
- `bird_species.use_regions: true` with floor 0.5 is set in live `config.json`.
- All 4,401 frozen large/medium selections were refreshed with region BioCLIP. Each image has a verified per-image receipt, and the final verification passed.
- 3,948 `bioclip_region` labels and 453 abstentions, exactly the frozen counts. Non-species keyword membership and metadata were preserved.
- The 274 rule/4 small selections are active for geometry only. Their species stays legacy.
- #608 fixed a preservation stop: a refresh adding a parent `birds` tag.
- #408 cascade was enabled later the same day once `onnxruntime` was in the production image (#613).

See the
[activation report](../../reports/localization-stage5-activation-2026-10-15.md).

| Stage | Status through 2026-10-22 | Still open | What changed from the original design |
|---|---|---|---|
| 1. Control plane | **Done** (#346 and follow-ups). `localization` is a real phase after `metadata`. **#368 deployed and live-verified on 2026-10-07** (PR #575, revision 0040). | **#407** attempt-before edge and burst/picks split, not started. | Spec 02 adds **attempt-before** for `localization` → `scoring`. |
| 2. Normalized persistence | **Done.** Legacy import 2026-09-27: 76,475 current runs. Reader exists; `localization.read_normalized_first` stays off, so `bird_bbox` is still the production read. | Mask artifacts and a second keypoint pass (#426). | Region-linked keypoints landed in shadow (migration 0036, eye-pose backfill, [spot check](../../reports/eye-keypoint-spot-check-2026-09-27.md)). |
| 3. Rendition and crops | **Code complete** (#375). Detector benchmark done (#377). Default weights are `bird_detect_v1.pt` (#462), still `imgsz=640`. Upright ML inputs are deployed (#418); the 80-image re-embed check matched upright pixels. The portrait re-tag (job 6945) completed on 2026-10-17 and #418 is closed. | Shared decode-once for every phase (#406). Slice 1 cache/pruner landed (#446). | One ~2048 px inference rendition for every phase (spec 01), not only localization. |
| 4. Shadow localization | **Slice 1 + M0 done** (#395, #414); lane code and registration boundary delivered (#527, #585). Live admission/completion observed October 9. Cascade persistence merged in #594; AC-17/AC-18 pass at fallback 0.60 without retry; AC-15 holds (zero cascade runs). | Production retry timing remains. Cascade **enabled 2026-10-15** (`localization.cascade.enabled: true`, `onnxruntime` in the image via #613). Live `subject_cascade` runs were observed on 2026-10-16 on all three paths, and #408 is closed. Cascade consumer-source adoption needs its own rule and gate. #639: an indefinite outage hold still needs a restart; its visibility merged in #653 but no running service has it yet. *(Later: #706 removed the indefinite hold; recovery no longer needs a restart.)* | `subject_cascade` stays a shadow provider; production YOLO remains `bird_detect_v1` at 640. Scene route can skip detection (#412). |
| 5. BioCLIP on regions | **Live 2026-10-15.** `use_regions` on, floor 0.5. All 4,401 large/medium selections were refreshed and verified (3,948 labels and 453 abstentions under the 369-name list, matching the frozen comparison; 4,029 and 372 after the 379-name relabel on 2026-10-16, #619). Small selections (< 0.005 area) are excluded from region species (#598). | Small-crop species stays failed (0.8123 < 0.85) and needs new pre-registered evidence. Other #422/#413/multi-region work remains. #641 full-frame vector repair complete 2026-10-23 (#660): 33,753 rebuilt; 3 zero-filled originals excluded. | Species reads active production selections, not current shadow runs. `read_normalized_first` stays off; `bird_bbox` projections preserve compatibility. |
| 6. Crop / fusion | **Moved to research epic #645; not started.** | #409 (crop score storage + fusion), #423 (evidence JSONL), #415 (~300 labelled bursts), gallery #176. | Region IQA is scoring design, gated on those bursts, not a global crop switch. Captions, accessibility, and Jev stay shadow. Stage 8 close-out is tracked separately from this research. |
| 7. Repair and backfill | **Split.** Legacy import is done (stage 2). v1 rescan of 35,209 legacy misses is done and stays shadow unless a selection says otherwise. Bounded repair and the dispatcher-idle repair lane are merged as stage 4 work (#559, #561). Live lane cycles were observed on 2026-10-09. | Production retry timing remains unobserved. Crop-score backfill waits on #409. `scripts/backfill_bird_bbox.py` is rerouted to queue localization jobs and no longer writes the JSON column (#664). | No unbenchmarked full-library rescan. The v1 rescan was an explicit, resumable job, not an automatic scan of every new image. |
| 8. Retire `bird_bbox` | **Compatibility view deployed, flag off** (#484, #646, #652). 4,675 selections (4,401 rule/3 + 274 rule/4) project `bird_bbox`. The selection-aware reader shipped in v9.2.0; migration 0043 was applied on 2026-10-22 with verified view parity. | Column stays. Gallery's normalized consumer is merged, default off (gallery #185). `read_normalized_first` stays false; its rollback drill passed on 2026-10-23. Waiting on a full compatibility release and owner review of the 43 legacy/view disagreements (#638). | `image_localization_selections` (migration 0038) is the revocable production decision. For a selected image, `bird_bbox` is a projection written only by `modules/localization_selection.py`. |

**Beside the stages**

| Track | State |
|---|---|
| Scene route (#412) | **Closed.** SigLIP2 bird route at p ≥ 0.065 ([benchmark](../../reports/scene-route-benchmark-2026-10-02.md)). Wired in the localization runner. `config.example.json` sets `scene_route.enabled` true. Per-label thresholds remain #420. |
| Keywords / captions | #420, #421 open. |
| Burst segmentation and picks | #424, #407 open. |
| Timing baseline | [Three-repeat baseline and local control measured](../../reports/timing-baseline-2026-10-18.md). #416 stays open for unsupported-provider, keypoint-cohort and exclusive-VRAM limits. Matched quality evidence still gates the 2048 px revisit; a full-frame pilot sets repair throughput. |
| Remote GPU phases | #440, #441 open. Localization is not on that rollout yet. |

**Promotion of v1 boxes**

The [2026-10-01 gate](../../reports/bird-v1-promotion-gate-2026-10-01.md) (#469) **failed**.
Rule `ecbb646e6649b3c2` did not clear a 0.90 Wilson lower bound on a fresh 207-image sample
(best stratum 53/60, lower bound 0.78). Those 16,666 v1 boxes were not promoted as a set.

#472 re-gated the cohort with the scene route. Rule `v1_regate_rule/3`
(`v1_regate_rule/3:a1c2e1f64b24cc79`: RTMDet conf ≥ 0.55, ≤ 3 RTMDet birds, SigLIP2
`scene_v3` p(bird) ≥ 0.5) passed owner validation on large (93/95) and medium (123/123).
The small stratum failed (42/45 usable, Wilson lower bound 0.821) and stays in shadow.

Step 6 finished on 2026-10-03 after the #488 clamp. The closing note on #472 records
**4,401** active selections, each projecting `images.bird_bbox`, each replacing
`{"detected": false}`. Promoted runs are stored and are not `is_current` (the v1 shadow
run stays current). Backup: `backups/postgres/image_scoring_20261002_184257.dump`.
Rollback is `promote_localization_selections.py revoke` on the same manifest.

Follow-ups, not part of the apply: eye keypoints on the selected region (#492), and a
shadow species re-run on those 4,401 images (#493).

Rule `v1_regate_rule/4:cf252cfe8b5876e2` passed the agent-panel geometry gate:
128/128 resolved frames usable, Wilson lower bound 0.971. Its 274 small selections
were promoted on 2026-10-15, including four reviewed replacements. They are
geometry-only: small-crop species failed its gate, so their species stays legacy
(#598). Rollback is `revoke` on the rule/4 manifest.

### What is left

**Current order (2026-11-05):** the [updated plan](../../planning/localization-rollout-plan-2026-11-04.md)
holds the phases and owner decisions. In short:

1. Calibrate R2 once through **#694**, which supersedes closed #683. The four-seat panel stopped on
   2026-11-05 with 1 of the 3 seats it needs at the unchanged 18/20 threshold, so the frozen fresh
   sample is unjudged and the next route is an owner decision. After a panel qualifies and R2
   passes, rehearse the authority path on a restored backup, and the owner approves each
   activation step.
2. Close the coverage gap automatically (#809, #810), then observe the compatibility release and
   retire the embedded detector (#638).
3. Eye placement on real birds, which is the larger false-eye problem (`image-scoring-model#48`).
4. Route by subject class (#811), and the lane gaps: retry timing and the cascade pilot recovery policy.

The #660 rebuild, the WebUI start on v9.2.0, the #653 hold field, the gallery consumer, the
rollback drill, the disagreement review (6 held, 0 unselected after the 2026-10-25 recount) and
the writer reroute (#664) are done. BioCLIP detector removal waits until selections cover the bird-tagged
images that still use it. Evidence work (#610, #422, #413, #416) can proceed alongside; Stage 6
stays in #645.

Rows 1–5 below are completed history and do not block that order. Rows 6–7 remain.

1. **#492 and #493** after the 4,401 promotions: both implementation issues closed
   on 2026-10-04. Selected-region keypoint coverage was verified and completed
   on 2026-10-08 (4,401 final outcomes); the full-cohort species comparison
   classified all 4,401 images with zero skips. Its retained snapshot used
   360 species and threshold 0.1. See the
   [continuation report](../../reports/localization-rollout-continuation-2026-10-08.md).
   The later frozen 369-species/0.5 comparison completed all 4,401 expected IDs
   on 2026-10-10 with zero final skips. Exact-byte local staging unblocked the
   shadow run. The decoder timeout stays at ten seconds; the one-retry fix is
   now merged in #594. The existing-cohort agent-panel gate and 200/200 parity
   passed, while small-crop species failed. Apply the separate activation and
   small-selection exclusion requirements before writes. See the
   [report](../../reports/localization-species-policy-validation-2026-10-10.md).
   The small stratum stays in shadow.
2. **#527 stage 4 remainder: closed.** Its slices #538–#541 (repair lane, new-image boundary,
   auto-drive bucket, phantom reconciliation) closed on 2026-10-05. The exit-gate text is:
   bounded repair (3 attempts, 1 min / 5 min, one repair job while core work is idle);
   a persisted enablement boundary for new or source-changed images;
   auto-drive must not use localization as the earliest blocking bucket;
   phantom reconciliation only when a current terminal attempt exists.
   Code for all four is merged (#558–#561). The live `config.json` already has
   `localization.enabled: true` and `localization.repair.enabled: true`. An eligible
   production lane cycle was observed on 2026-10-09: automatic jobs 6939 and 6941
   were admitted while core work was idle and logged their backlogs. No retryable
   failure occurred, so the 1 min / 5 min schedule still has no production observation.
   Normal indexing's capture-date mismatch was fixed and deployed by #585 /
   revision 0041: the boundary now uses `images.registered_at`. The staged
   NEFs and their rows have since been removed. See the
   [handoff](../../reports/localization-rollout-next-steps-2026-10-09.md) and
   [historical live report](../../reports/localization-stage4-live-nef-2026-10-09.md).
   On 2026-10-05, the live library had no images after the enablement boundary and no current
   retryable runs, so the lane had no candidates; this did not meet the exit gate.
   The same conditions were rechecked on 2026-10-07 after the successful explicit
   34-image batch. Isolated fault-injection validation is separate evidence and
   cannot substitute for an eligible production lane cycle.
   S4-4 was revisited and is kept (see Open questions).
3. **#418: done on 2026-10-17.** The upright-input fixes and re-embed check were
   delivered earlier; the restored species and hand-entered keywords were verified,
   and portrait job 6945 completed with 0 failed actions. See the
   [session report](../../reports/retag-418-session-2026-10-17.md).
4. **#408** cascade enabled on 2026-10-15 after `onnxruntime` reached the production image
   (#613). AC-15 held, with zero cascade runs before the flip. Live shadow runs were observed on
   2026-10-16 on 10 newly localized images (#408 closed):
   - 7 frames where YOLO detected a bird: the cascade adopted YOLO's box.
   - 2 frames where YOLO found nothing: RTMDet ran as the fallback and wrote `coco` runs.
   - 1 frame the scene route marked `other`: the cascade recorded `disabled`.
   Start WebUI with `docker compose up`, which recreates the container. A plain `docker start` revives the
   pre-onnxruntime image. AC-17/AC-18 pass at 0.60 without retry.
   Production detection remains YOLO `bird_detect_v1` at 640; consumer region
   adoption remains a separate decision and gate. Do not change `imgsz` here.
5. **Stage 5 activation: done on 2026-10-15.** See the
   [activation report](../../reports/localization-stage5-activation-2026-10-15.md).
   On 2026-10-16 the 124 cohort images affected by the gated 379-name list were relabelled (#619).
   All 4,401 now carry 379-list outcomes: 4,029 labelled and 372 abstaining. See the
   [list gate report](../../reports/bird-species-list-379-gate-2026-10-16.md).
   Small-crop species needs new independent evidence before small selections
   feed region species. Other #422 list/routing follow-ups stay open.
6. **Stage 6** waits on #415 labels, then #409 storage (prefer a sibling score table over
   changing the `image_model_scores` primary key; see the decision register) and #423.
7. **Stage 8 (#638)**: the reader and view are on `master` since 2026-10-22.
   - Rollback of `read_normalized_first` was exercised on the running service on 2026-10-23.
   - It still waits on a complete compatibility release, owner review of the 43
     disagreements, and selection coverage before BioCLIP's embedded detector can go.
   - Physical drop of `bird_bbox` stays out of this rollout.

### Open questions

| ID | Question | Current answer | Revisit when |
|---|---|---|---|
| S4-4 | Should a localization job with retryable per-image failures end `failed`? | **No, kept 2026-10-05 now that the repair lane exists.** Completed, failures in the summary. The lane re-attempts them (3 attempts, 1 min / 5 min) and holds on an outage, so a failed job would add no repair path and would turn every detector outage into a pipeline failure. This supersedes the "run stage remains failed" sentence under [Status semantics](#status-semantics). | Exhausted failures pile up unnoticed after the live lane cycle. |
| S4-5 | Keep the 2048 px embedded-JPEG threshold? | **Yes.** | #416 measures decode cost per route. |
| C-1, C-2 | Refine IoU/padding, and whether COCO boxes are extra regions when YOLO also fires. | Unresolved. Cascade is not production. | #408 adoption review. |
| Promo | Which v1 boxes are production? | **4,401** large and medium selections (`v1_regate_rule/3`). Small stratum stays shadow. | A new rule and a fresh sample, not a rerun of #469. |
| Flags | `config.example.json` enables `localization` and `scene_route`. Live `config.json` is not in git. | Example is the intended default, not proof the library is running that way. | Next operator config review. |
| G-2 | Drop the `keywords` → `bird_species` edge? | **No, kept 2026-10-16** after Stage 5 went live. `bird_species` picks its images by the `birds` keyword that the keywords phase writes (`modules/bird_species.py`, `get_images_with_keyword`). Region mode does not change that: a selection decides which crop is classified, not whether the image is processed. Without the edge, a new image could reach species before it has a `birds` tag and be skipped. Dropping the edge would not help #586 either: a keywords re-run deletes `species:*` rows whichever phase ran first, so #586 needs its own fix in the keywords write path. | Species eligibility stops reading the `birds` keyword, for example by using the scene route's p(bird) or an active selection. |
| SR-1 | Multi-label scene routing? | Store all probabilities; route on the bird threshold. | A second specialist workflow. |
| O-storage | Crop scores in `image_model_scores` or a sibling table? | **Sibling table**, unless a single table is required. | #409 design. |

### Blockers

| Blocker | Stops | Issue |
|---|---|---|
| Small v1 stratum failed the owner gate | Promoting the rest of the 16,666 shadow boxes | #472 (closed; small stays shadow) |
| ~300 labelled bursts do not exist | Promoting subject-aware scores | #415 |
| Timing baseline measured 2026-10-18; its review is open | Crop-backfill cost and the 2048 px decision | #416 |
| Gallery must filter `input_mode` before a score-table migration | #409 | gallery #176 |

**Design ideas from the reference-design analysis, and where they are tracked:**

| Idea | Where |
|---|---|
| decode once from the embedded preview | spec 01 |
| multi-class detector with a class-agnostic "animal present" rule | spec 03 |
| targeted second pass for small subjects | spec 03 refine, #426 |
| keypoints and mask | #426 |
| subject-conditioned evidence and named bands | #423 |
| code-owned burst ranking with ties surfaced | #424, gallery |
| abstaining species suggestions with burst propagation | #422 |
| determinism lessons | [ONNX feasibility](../../planning/models/ONNX_CONVERSION_FEASIBILITY.md) |

## Decision summary

Add an optional first-class `localization` phase after `metadata`, backed by a shared rendition and
crop service. Localization is attempted before downstream inference when co-requested, but its
artifacts are **preferred inputs, not hard prerequisites**, for scoring, culling, or keywords.

```mermaid
flowchart LR
    I["indexing"] --> M["metadata"]
    M --> L["localization"]
    M --> S["scoring"]
    S --> C["culling"]
    S --> K["keywords"]
    K --> B["bird_species"]

    L -. "optional regions" .-> S
    L -. "optional regions" .-> K
    L -. "optional regions" .-> B
```

The initial behavior is deliberately conservative:

- Localize all **new or source-changed, metadata-complete** images without requiring a `birds`
  keyword.
- Persist region metadata and provenance; materialize padded crop files on demand.
- Keep culling and the production IQA/aesthetic result full-frame.
- Let BioCLIP consume bird regions first and fall back to a full frame.
- Add crop or fused inputs to other consumers only behind shadow flags and benchmark gates.
- Import existing `images.bird_bbox` values before scheduling any broad backfill.
- Keep shadow localization isolated from `bird_bbox` and every production completeness predicate;
  enable normalized authority and the legacy projection together only when BioCLIP migrates.

## Current-state constraints carried into the rollout

The current prerequisite registry places `bird_species` after `keywords`
(`modules/phases.py:56-64`). The bird-species runner selects only images with the `birds` keyword,
runs detection, crops the highest-confidence box when present, and otherwise classifies the full
frame (`modules/bird_species.py:258-294`, `:689-703`). The detector returns only the best box even
when more are available (`modules/bird_detection.py:179-225`), and the result is stored as one
unversioned `images.bird_bbox` JSONB value (`modules/db_postgres.py:544-592`).

The rollout must also preserve four independent convergence layers:

1. data-completeness predicates;
2. per-image `image_phase_status`;
3. per-run `job_phases` and image×phase work claims; and
4. folder rollups, auto-drive buckets, and heal/reconcile behavior.

`PhaseExecutor.depends_on` has historically been informational, and the submission paths have not
consistently enforced the same phase vocabulary, selector scope, ordering, or prerequisite policy.
Stage 1 resolves those control-plane differences before a seventh phase is introduced. Some of
that consolidation may already be in progress in the working tree; it remains part of the gate
until its routing, continuation, and recovery behavior is verified.

The September 7 recall audit found real boxes for only 20 of 59 frames in one bald-eagle set; the
remaining 39 were valid `{"detected": false}` outcomes even though every frame visibly contained a
bird. Subject size at `imgsz=640` is the leading mechanism, and one accepted box covered 93% of the
frame. This is a regression cohort rather than a library-wide recall estimate, but it means the
rollout must evaluate negative observations and suspicious geometry before relying on them
downstream ([bird-detection-recall-2026-09-07.md](../../reports/bird-detection-recall-2026-09-07.md)).

## Rollout invariants

Every stage must preserve these invariants:

- A missing, negative, stale, or failed localization result never suppresses core full-frame
  inference.
- `no_detection` is a versioned observation, not proof that no subject exists forever.
- Retryable detector errors remain repairable without pinning a folder ahead of core work.
- Full-frame and crop embeddings never share an embedding identity unless the input mode is part
  of that identity.
- Detector boxes are unpadded facts. Padding belongs to a versioned consumer crop policy.
- Region coordinates use one documented, display-oriented coordinate space.
- Multiple detections are retained up to a configured cap; consumers decide how many to use.
- A text-only decision model cannot create, validate, or complete a localization artifact. It may
  consume separately versioned evidence derived from a region, but never satisfies localization
  completeness or replaces pixel-conditioned confidence.
- Detector confidence, visual-evidence confidence, and downstream decision confidence remain
  separate signals. They are never multiplied into one undocumented score.
- A rollout stage can be disabled without deleting normalized region history.
- No stage requires an unbenchmarked full-library rescan.

## Feature flags and compatibility controls

Use flags with explicit defaults so each stage is independently deployable:

| Flag | Initial default | Purpose |
|---|---:|---|
| `localization.enabled` | `false` | Register/schedule the new phase. |
| `localization.new_images_only` | `true` | Prevent automatic legacy-library scanning. |
| `localization.detectors.bird.enabled` | `false` | Enable the initial detector provider. |
| `localization.read_normalized_first` | `false` | Prefer normalized regions over `bird_bbox`. |
| `localization.auto_selection.enabled` | `false` | Spec 09 (#867): select the rank-0 region of each new current v1 bird run inside `write_run`, or record a decline reason. Enabled in production 2026-12-10. |
| `localization.auto_selection.min_confidence` | unset | Spec 09 threshold T (D3); set once at #638 planning. A different value is a different rule version. |
| `localization.repair.enabled` | `false` | Enable bounded retry and the independent repair lane. |
| `bird_species.use_regions` | `false` | Remove detection ownership from BioCLIP. |
| `bird_species.embedded_detector` | `true` | `false` retires BioCLIP's embedded detector (#638): unselected images crop to the stored compatibility box (or the full frame), except that an image whose selection was revoked, or whose newest run was declined, below the recorded threshold T abstains with `no_bird_box` (af-x4ej7, af-f1ws4); the bbox-only pass is off, and bird-species completion no longer waits on `bird_bbox`. |
| `bird_species.multi_region_enabled` | `false` | Classify more than the primary bird region. |
| `scoring.subject.enabled` | `false` | Spec 04 subject-aware scoring. Also turns on the `localization` → `scoring` attempt-before edge (#681). |
| `scoring.subject_crop_shadow` | `false` | Compute non-authoritative crop IQA metrics. |
| `tagging.crop_fusion_shadow` | `false` | Evaluate full-frame plus region keyword/caption signals. |
| `accessibility.crop_fusion_shadow` | `false` | Evaluate supplemental subject descriptions. |
| `typesafe.enabled` | `false` | Enable the shared text-only Jev client; never enables a consumer by itself. |
| `typesafe.keyword_shadow.enabled` | `false` | Report-only Jev keyword verification over allowlisted textual evidence. |
| `typesafe.culling_shadow.enabled` | `false` | Proposed stack-scoped Jev culling experiment; no production effect. |

`config.example.json` (2026-10-02) turns `localization.enabled`, `localization.detectors.bird.enabled`,
and `scene_route.enabled` **on**. `bird_species.use_regions` stays off. `localization.new_images_only`
is enforced on folder-scoped localization work against the `localization_enablement` boundary
(migration 0039, #527). The bounded-repair limit is in the runner and is derived from run
history (no attempt column); it applies to jobs submitted by the auto repair lane.
The repair lane landed with #527 (closed 2026-10-05); `localization.repair.enabled` turns on bounded retry and that lane (`modules/localization.py:119-120`).

Flags are configuration controls, not provenance. Detector/model/config and crop-policy versions
must still be persisted with artifacts. Calibration-sensitive Jev experiments pin a versioned model
ID rather than a moving alias and persist the resolved model returned by the service.

---

## Stage 1 — Consolidate the control plane

### Goal

Make one phase registry authoritative before adding localization. Existing behavior should remain
unchanged except for correcting inconsistent or misleading phase state.

### Changes

- Use the canonical phase registry for ordering, prerequisite lookup, executor registration,
  dispatcher routing, run planning, retries, and orchestration.
- Stop stripping the string `bird_species` in `normalize_phase_codes`; it is already a
  `PhaseCode` member (`modules/phases.py:250-273`).
- Apply the same prerequisite check to `/api/runs/submit`, `/api/pipeline/submit`, dedicated
  phase submission, auto-drive, and heal-generated runs.
- Resolve the submitted selector before checking prerequisites so paths, folder IDs, image IDs,
  exclusions, and mixed selectors use the same scope. Validate requested execution order: a hard
  prerequisite may be satisfied already or appear earlier in the same plan, not merely anywhere
  in the submitted set.
- Bring `bird_species` under the same dispatcher/plan vocabulary while retaining its dedicated
  runner.
- Replace culling follow-up behavior that marks or presents a delegated parent phase as terminal
  before its child runs with durable parent/child linkage and outcome propagation. The parent
  remains unfinished until the child succeeds, fails, or is canceled; enqueue failure is visible.
- Define separate registry fields for hard prerequisites and preferred-before/artifact edges.

### Exit gate

- Every phase accepted by one run-submission API is either accepted by the others or explicitly
  documented as unsupported.
- Registry drift, phase normalization, all selector forms, invalid ordering, resume/restart, and
  parent/child success/failure/cancellation tests pass.
- Existing six-phase runs have unchanged work selection and outputs.

### Status — met, with one item deferred

Landed as #346 (PRs #350, #352, #353, #354) plus #364, #365, #366 and #367.

| Item | Where |
|---|---|
| Canonical registry for ordering, prerequisites, executors, planning | `modules/phases.py`, `modules/phase_executors.py`, `modules/pipeline_orchestrator.py:15` |
| `normalize_phase_codes` keeps `bird_species` | `modules/phases.py:326-346` |
| Same gate on `/api/runs/submit`, `/api/pipeline/submit`, auto-drive, heal | #351, #363 |
| Selector resolution before the gate (paths, folder ids, ordering) | #354, #352 |
| `bird_species` in the dispatcher/plan vocabulary | `tests/test_phase_submission_vocabulary_parity.py` |
| Hard vs preferred-before registry fields | `PHASE_PREREQUISITES` / `PHASE_PREFERRED_BEFORE` (#364) |
| Enqueue failure on a delegated hand-off is visible | #353 |

Two things this stage did **not** resolve, both carried forward:

- **Delegated parent/child lifecycle.** `modules/selection_runner.py:419-461` still marks the
  parent's remaining stages `skipped` with a delegation note and completes the parent regardless
  of the child's outcome. The planned contract — persist the link, leave the parent unfinished,
  propagate child success/failure/cancellation — needs a durable link column and DB-backed
  recovery tests, so it is scheduled with the schema work rather than here (#368).
- **Dedicated `/start` endpoints are prefix-expanding, not gated.** Gating them would be dead
  code; the reasoning is recorded in
  [phase-preconditions.md](phase-preconditions.md#why-the-start-endpoints-are-not-in-that-table)
  and satisfies the "explicitly documented as unsupported" clause above.

### Rollback

This stage contains correctness and consolidation work rather than a runtime feature. Revert the
registry integration as one unit if compatibility tests find an unhandled legacy caller; do not
partially retain multiple ordering authorities.

---

## Stage 2 — Add normalized persistence and a compatibility reader

### Goal

Represent positive, negative, failed, and multi-box localization outcomes with enough provenance
to determine whether an artifact is current.

### Schema

Add `image_localization_runs` with:

- image and originating job IDs;
- detector key, detector version, and detector-config hash;
- source hash/hash version and canonical-rendition hash/version;
- display-oriented coordinate space, orientation, width, and height;
- status: `detected`, `no_detection`, `retryable_error`, `terminal_error`, or `disabled`;
- retryability, error code, redacted error detail, and immutable attempt timestamps; and
- start, completion, and update timestamps.

Add `image_regions` with:

- localization-run ID;
- object class and provider class ID;
- confidence and deterministic rank;
- normalized `x1`, `y1`, `x2`, `y2` coordinates;
- geometry hash and timestamps; and
- uniqueness and range constraints.

Use one localization-run row even when zero regions are found. Absence of `image_regions` alone
must never mean either “not attempted” or “no detection.”

Keep immutable attempt history separate from mutable repair scheduling. Publish an attempt as the
current artifact only in the same transaction that persists its regions, and only if its source,
detector, configuration, and rendition identities still match the requested work. A source change
during inference leaves the attempt as superseded history rather than current output.

### Legacy import

Import without running inference:

| Legacy `bird_bbox` shape | Normalized interpretation |
|---|---|
| real coordinates | `detected`, one `bird` region |
| `{"detected": false}` | `no_detection` |
| `detector_unavailable` sentinel | `retryable_error` |
| other scan-failure sentinel | `terminal_error` unless explicitly classified retryable |
| NULL | not attempted |

Imported rows use `legacy_unversioned` detector and rendition provenance and retain the original
payload for exact compatibility, including malformed or unrecognized shapes. Do not infer a
historical source hash, orientation, or rendition from the current image row. Legacy geometry is
eligible for normalized crops only after its dimensions and orientation are verified; otherwise it
remains readable through the compatibility representation and eligible for controlled refresh.

### Compatibility behavior

- Continue reading `images.bird_bbox` while normalized reads are dark.
- Add a normalized-first reader with legacy fallback.
- Keep dual-write disabled during migration and shadow execution because `bird_bbox` already
  participates in production bird-species work selection.
- Do not alter existing species keywords or force new classification.

### Exit gate

- Migration is idempotent and preserves counts for every legacy shape.
- A synthesized legacy payload matches the pre-migration API representation.
- Unknown legacy provenance cannot silently become a current crop artifact.
- Query plans cover current artifact lookup by image and detector without table scans.
- Database growth per positive, negative, and error outcome is measured.

### Status — schema, import and reader landed; normalized reads stay off

The live import **has** run (2026-09-27, #414): 76,475 current runs. The paragraph
below is the 2026-09-22 survey that sized that import. The reader is still not on the
production path — `localization.read_normalized_first` is false — because turning it on
changes `is_image_bird_species_complete`. See the [2026-10-04 status](#consolidated-status-2026-10-04).

Issue #370. `migrations/versions/0034_image_localization.py` creates both tables, mirrored in
`modules/db_postgres.py` and registered in `POSTGRES_APP_TABLES`.
`modules/localization_legacy.py` carries the classification, the import
(`scripts/import_legacy_localization.py`) and the normalized-first reader.

Live-column survey (read-only, 2026-09-22) — the population is more uniform than this plan
assumed:

| Rows | Legacy shape | Normalized |
|---:|---|---|
| 41,001 | box, uniform keys `area_frac,conf,img_h,img_w,x1,x2,y1,y2` | `detected` |
| 35,085 | `{"detected": false}` | `no_detection` |
| 3 | `decode_error: …` | `terminal_error` |
| 320 | `NULL` | not attempted (no row) |

Zero constraint violations among the 41,001 boxes, and **no `detector_unavailable` sentinels at
all**, so nothing currently classifies as `retryable_error`. The plan's retryable-import row is
still implemented, just unexercised by this library.

Two clarifications the implementation forced:

- Coordinates are normalized against the `img_w`/`img_h` **in the payload itself**, and land in
  `coord_space = legacy_unverified` rather than the verified display space. The plan says not to
  infer orientation or rendition from the current image row; the payload's own dimensions are not
  such an inference, but the orientation genuinely is unrecoverable, so the space is marked.
- Unusable geometry (inverted, zero-area, missing dimensions) produces a `detected` run with **no
  region** rather than a clamped box. The detection is a historical fact; clamping would invent a
  box nobody detected.

Still open after the import: the reader is not wired into any production read path. That
wiring changes `is_image_bird_species_complete`, which feeds work selection, so it stays
off until stage 5 promotes `bird_species.use_regions`.

### Rollback

Disable normalized-first reads and continue using `bird_bbox`. The additive tables remain dormant;
do not drop imported data during rollback.

---

## Stage 3 — Establish the rendition and crop service

### Goal

Give localization and downstream consumers one deterministic way to obtain orientation-correct
full frames and region crops without making metadata own detector inference.

### Changes

- Define a canonical inference-rendition descriptor containing source/rendition hashes, decode
  route, orientation transform, display dimensions, color policy, and version.
- Bake orientation before detection and express region coordinates in normalized
  display-oriented space.
- Record which RAW path produced the pixels: embedded preview, `rawpy`, or ImageMagick. The
  existing decode chain can select different representations (`modules/thumbnails.py:420-527`).
- Materialize crops on demand from the region plus a named padding policy.
- Cache crops by source/rendition, orientation, geometry, padding policy, target size, format, and
  color-policy versions.
- Add bounded decoded-image reuse inside a job/process. Do not make runner correctness depend on
  another runner retaining tensors or model state.
- Retain up to the detector cap (initially 10) and rank by confidence, then stable geometry
  tie-breakers. Preserve the existing best-box interface as a compatibility projection.
- Reject out-of-range, inverted, or zero-area geometry. Record suspicious near-full-frame boxes in
  evaluation metrics; do not set a universal `area_frac` ceiling from a single observed outlier.
- Benchmark the current `imgsz=640` path against `imgsz=1280` and a targeted second-pass candidate
  on a pinned set containing detector positives, misses, true negatives, small subjects, textured
  backgrounds, and multiple species. Production defaults remain unchanged until the benchmark.

Current thumbnail generation resizes the image and copies the orientation tag for RAW files rather
than calling `bake_orientation` (`modules/thumbnails.py:671-739`). The service must therefore not
assume that stored thumbnail pixels already match display orientation.

### Exit gate

- Orientation fixtures 1–8 produce the same visual crop from original, RAW preview, and supported
  resized renditions within the defined tolerance.
- Crop keys change when any provenance or padding input changes.
- Cache eviction leaves durable metadata valid and crops reproducible.
- Concurrent crop requests coalesce or safely produce the same artifact.
- Detector evaluation reports recall, false positives, latency, and memory for the pinned cohort;
  the 59-frame eagle set is retained as a regression slice, not presented as a population rate.

### Status — code complete (#375); detector evaluation complete, pending review (#377)

Issue #375. `modules/rendition.py` supplies the identity half of this stage:

| Piece | What it fixes |
|---|---|
| `RenditionDescriptor` | Pixel identity — source hash, decode route, orientation, display dimensions, colour-policy and descriptor versions. Frozen; `source_path` is excluded from the hash so reorganising a folder does not invalidate cached crops for bytes that did not change. |
| `DecodeRoute` | Records *which* of embedded-preview / `rawpy` / ImageMagick produced the pixels. They differ in size, colour and sometimes crop, so two runs that picked different routes did not see the same image. |
| `CropPolicy` | Replaces the bare `padding` float `BirdDetector.crop_to_box` reads from config. As a float, a config edit silently changed every crop with no way to tell old from new; as a named, versioned policy it moves the cache key instead. |
| `crop_cache_key` | Content address over rendition identity + geometry + full policy. Geometry is quantised to 6 decimals, because float noise below a thousandth of a pixel would otherwise miss the cache for byte-identical crops. |
| `padded_pixel_box` | Pads by a fraction of the box's own size, then clamps at the frame edge rather than shifting inward — shifting would move the subject off-centre and pull in context the detector never saw on that side. |
| `normalize_pixel_box`, `is_suspicious_geometry` | Rejects inverted / zero-area / out-of-frame geometry rather than clamping; near-full-frame boxes are **recorded, never rejected**. |

`COORD_SPACE_DISPLAY` (`display_normalized`) is the verified counterpart to the
`legacy_unverified` space stage 2's import had to use, since historical orientation could not be
recovered.

Part 2 added the three remaining pieces:

| Piece | What it fixes |
|---|---|
| `thumbnails.open_rendition_for_ml` | Returns `(image, DecodeRoute)`. `open_image_for_ml` is now a one-line wrapper over it, so its 11 callers across 7 modules are unchanged. |
| `rendition.build_rendition_descriptor` | Builds a descriptor from already-decoded, already-oriented pixels. Display dimensions come from the *oriented* image — for EXIF 5..8 the transpose of the stored file. |
| `modules/crop_cache.py` | Content-addressed crops under `thumbnails/crops/{key[:2]}/`. Atomic temp-file + `os.replace` writes, per-key in-process locks, deterministic encoding, `prune_crop_cache` oldest-first. |
| `BirdDetector.detect_boxes`, `bird_detection.rank_boxes` | Up to `max_det` boxes ranked by confidence then `(y1, x1, y2, x2)`, geometry validated, near-full-frame flagged. |

**Exit-gate progress.** All five deliverables are present; the detector findings await review:

- *Orientation fixtures 1–8* — pass (part 1).
- *Crop keys change on any provenance or padding input* — pass (part 1).
- *Cache eviction leaves metadata valid and crops reproducible* — pass. The key is the durable
  identity; encoding is deterministic, so an evicted crop regenerates **byte-identically**.
- *Concurrent requests coalesce or safely produce the same artifact* — pass, both halves. Sixteen
  threads on one key render once. With the in-process lock removed to simulate separate processes,
  sixteen uncoordinated writers still never error.
- *Detector evaluation on a pinned cohort* — **complete, pending review**, tracked as #377.
  The [339-frame report](../../reports/detector-benchmark-2026-09.md) versions the cohort,
  human labels, results, and GPU allocation measurements. At 1280 the eagle slice improves
  from 20/59 to 53/59 detections, but 35/54 verified negatives in the no-keyword miss stratum
  become false detections (versus 0/54 at 640); tile-on-miss also has substantial false positives.
  The report includes confidence intervals and sampling/provenance limits. Keep production
  defaults unchanged; stage 4 may be designed in disabled shadow mode, with promotion and
  downstream crop use still gated on false-positive and localization-quality evaluation.

**Two findings from part 2.**

*Windows breaks the "last rename wins" assumption.* Removing the per-key lock made the losing
`os.replace` raise `PermissionError` 13 — a sharing violation, since Windows will not replace a file
another writer has open. POSIX would simply swap the inode. Nothing locks across processes, so this
was a real failure mode for webui + gpu-shell writing the same crop, hidden in tests only by the
in-process lock. The losing writer now treats the refusal as success once the winner's file is in
place (the bytes are identical by construction); a refusal with no winner still raises.

*`detect_best_box` is deliberately left non-deterministic.* It resolves equal confidences to
whichever box the model emitted first, and does not validate geometry. `images.bird_bbox` was
written under exactly that behaviour, so changing it would silently move stored boxes.
`detect_boxes` is the deterministic, validated API; the two are expected to disagree on malformed
predictions.

**Deferred to stage 5:** bounded decoded-image reuse. It was listed in the stage 3 scope but carries
no acceptance criterion, and while nothing may consume this service for authoritative output an
image cache would have no caller. BioCLIP becomes the first consumer in stage 5, which is where the
reuse pattern can be designed against a real access pattern.

**Also unchanged by design:** no production caller uses any of this yet. `bird_species.py` still
calls `detect_best_box` and `crop_to_box`; moving it onto regions is stage 5.

### Rollback

Disable cache reads and regenerate through the legacy full-frame path. No downstream consumer is
using the service for authoritative output yet.

---

## Stage 4 — Introduce first-class localization in shadow mode

### Goal

Run localization early for new or changed images, persist its artifacts, and integrate phase
convergence without changing downstream results.

### Phase behavior

- Add `localization` after `metadata` in canonical order.
- Hard prerequisite: `metadata`.
- Preferred-before consumers: `scoring` and `bird_species`.
- Default scope: every new or source-changed metadata-complete image.
- Initial provider: the existing bird YOLO detector.
- Persist every accepted region up to `max_regions_per_class`, ranked deterministically.
- Define “new” with a persisted enablement boundary. Automatically select images indexed after
  that boundary and images whose source identity changes; unchanged legacy images require an
  explicit repair/backfill selection.
- When localization and consumers are co-requested, attempt localization first, but release the
  consumers to their full-frame paths after that attempt. Later retries run independently and do
  not hold the core run open.

**As built (spec 05, #412):** with `scene_route.enabled`, a zero-shot CLIP scene classifier runs on
the decoded rendition before detection. The bird detector runs only when `p(wildlife_bird)` reaches
its calibrated threshold (`modules/scene_route.py`, `detectors_to_run`). A label with no calibrated
threshold fails open, so the detector still runs. A skipped image gets a `disabled` run with
`error_code = 'scene_route'`, and consumers keep the full frame.

### Status semantics

| Artifact result | IPS outcome | Downstream effect |
|---|---|---|
| one or more regions | `done` | regions available |
| valid scan, zero regions | `done` | full-frame fallback remains available |
| terminal source/decode error | `skipped` with reason | core phases continue |
| detector disabled | `skipped` with versioned reason | enabling invalidates the skip |
| retryable detector/runtime error | `failed` with backoff | repair lane retries; core phases continue |

A localization job with retryable per-image failures ends `completed`, with the failures in its
summary (S4-4, decided 2026-10-05; see [Open questions](#open-questions)). The per-image rows stay
`failed` and the repair lane re-attempts them. The job must not rewrite failed image outcomes as
successful localization.

### Convergence work

- Add localization to `image_phase_status`, `job_phases`, executor-version policy, work claims,
  folder summaries, JIT repair planning, restart/recovery, and diagnostics.
- Define data completeness as a matching `detected`, `no_detection`, or terminal outcome for every
  enabled provider. A retryable error is an attempt but never proof of completeness.
- Add safe phantom reconciliation only when a current terminal attempt proves work completion.
- Report localization backlog separately from core completion.
- Add bounded repair with this stage: at most three automatic attempts for one artifact identity,
  with delays of one minute and five minutes after the initial failure. Exhausted failures require
  an explicit retry or a changed source/detector/configuration/rendition identity.
- Reuse the image×phase claim across normal and repair submissions. Admit at most one repair job
  while core work is idle so repair cannot starve ingestion.

**As built (#527, #706):** a detector outage (`detector_unavailable`) holds the whole lane instead
of spending per-image attempts: 1 min after the first outage job, then 5 min after each later one.
While the outage streak lasts, each admitted lane job is a one-image canary; the first clean canary
clears the streak and full batches resume. There is no indefinite hold, so recovery never needs a
process restart (`modules/localization_lane.py:18-22`; `restart_required` in drive status stays
false). *(Before #706 the hold became permanent after the second outage, until the process
restarted.)*

**As built (#954, #955):** a `source_unavailable` failure (the source file or its mount is gone,
including a mount that drops during decode, `modules/localization.py`) backs off on the same
1 min / 5 min schedule but never counts as an attempt, so it never exhausts the identity
(`modules/localization_policy.py`, `repair_state`). The image is retried once the source is back.

### Exit gate

- Shadow localization changes only normalized artifacts and localization diagnostics. It never
  changes `bird_bbox`, scores, tags, captions, culling, species outputs, embeddings, or production
  work-selection predicates.
- Duplicate submissions produce one open image×localization claim.
- Detector outage, restart, cancellation, retry exhaustion, and stale-claim recovery converge while
  core phases continue.
- Throughput, decode/inference time, GPU memory, region-count distribution, and failure taxonomy are
  available in metrics.

### Rollback

Set `localization.enabled=false`. Existing normalized artifacts remain readable but no new phase
work is planned. Disable `localization.repair.enabled` to stop queued retry admission without
invalidating artifacts; a lane job already queued still runs.

### Status — slice 1, M0 and live automatic lane cycle observed

Registry, gated runner, provenance-stamped regions, and the S4-1..S4-5 decisions are in.
`config.example.json` enables the phase. The #527 remainder is merged:

- `localization.new_images_only` and the `localization_enablement` boundary (migration 0039), #558;
- bounded repair derived from run history (3 attempts, 1 min / 5 min), #559;
- phantom reconciliation from the current terminal run, #560;
- the repair lane in `modules/localization_lane.py`: one job at a time, only while no pipeline
  job is queued or running, outage hold, backlog logged apart from core completion. Localization
  stays out of auto-drive's folder buckets, #561.

The exit gate is met once one live lane cycle has run. S4-4 is kept; see
[open questions](#open-questions).
Details: [consolidated status](#consolidated-status-2026-10-04).

---

## Stage 5 — Move BioCLIP to normalized regions

### Goal

Make bird-species classification a consumer of localization rather than the owner of YOLO
detection.

### Candidate scope

Select the union of:

- images with one or more current `bird` regions; and
- images carrying the canonical `birds` discovery keyword.

This processes detector-positive images even if keyword scoring misses `birds`, while preserving
the existing full-frame fallback for keyword-positive detector misses.

**As built (G-2, 2026-10-16):** the scope stays the `birds` keyword (`get_images_with_keyword`), and
the `keywords` → `bird_species` edge is kept. Most current bird runs are unpromoted shadow runs, so
a region-based scope would use boxes that no gate has passed. Revisit when species eligibility stops
reading the `birds` keyword (see [Open questions](#open-questions)).

### Inference behavior

- Classify the primary region first.
- Behind `bird_species.multi_region_enabled`, classify up to the configured region cap and persist
  region-linked predictions.
- Use full frame when the image is keyword-positive and no usable region exists.
- If a current `no_detection` conflicts with a later `birds` keyword, enqueue a targeted
  relocalization attempt once per artifact identity; do not wait before allowing full-frame
  classification, and do not rescan forever because the discovery keyword persists.
- Keep image-level `species:*` keyword projection for filtering and compatibility.
- Separate full-frame and region BioCLIP embedding provenance. The current implementation can
  persist either input into one image-level space (`modules/bird_species.py:258-294`, `:344-378`).
- Enable `localization.read_normalized_first`, `bird_species.use_regions`, and the legacy
  `bird_bbox` projection together. While normalized authority is active, the embedded legacy
  detector path must not overwrite that projection.
- Preserve existing species results unless an operator explicitly requests refresh. Record input
  mode, region/rendition identity, crop policy, and model identity on new predictions so later
  changes can identify stale results. Treat existing mixed-input BioCLIP embeddings as legacy.

**As built (#484, #592, #593, #422; live 2026-10-15):** the flag trio above was replaced by
*selections*.

- **Selections as authority.** A selection (`image_localization_selections`, migration 0038) is a
  revocable decision that one stored region is the production answer. It records who decided (rule
  version and hash) and why (evidence). It is the only writer of the `bird_bbox` projection
  (`modules/localization_selection.py`). The legacy species detector's write is refused, in the same
  transaction, while a selection is active. No `dual_write_bird_bbox` flag exists.
- **Region input.** With `bird_species.use_regions`, species classifies a padded crop of the active
  selection. It does not read the current run, because most current runs are unpromoted shadow runs.
  - With no selection, a failed lookup, or a selected area under 0.005 (unpadded, #593), species
    falls back to the legacy embedded-detector path. The small stratum stays in shadow.
  - Region predictions are written with keyword source `bioclip_region`.
- **Abstention (#422).** When the top-1 probability is at or below `bird_species.min_confidence`
  (default 0.5), no species is stored and the image takes `no_species_match`. The 0.5 floor was
  calibrated on 199 judge-panel frames.
- **Not built yet:**
  - `bird_species.multi_region_enabled`;
  - targeted relocalization of keyword-positive `no_detection` images;
  - separate full-frame and region BioCLIP embedding spaces. The current code writes every input
    mode into one space, which breaks the invariant above (#641).

### Exit gate

- With `bird_species.use_regions=false`, outputs match the legacy path.
- Region mode handles no region, stale region, crop failure, multi-bird frames, and detector outage
  without losing full-frame fallback.
- Detector-positive images without a `birds` keyword enter species scope, and keyword-positive
  detector misses keep the existing full-frame fallback.
- Planner decisions, SQL completeness, runner selection, and folder rollups agree on the expanded
  candidate scope.
- Human/expert evaluation covers species accuracy, calibration, small-subject images, and multiple
  subjects before multi-region results become authoritative.

  **As built:** promotions so far used a pre-declared rule (`v1_regate_rule/3`, then rule/4)
  gated by blind multi-vendor vision-CLI panels, with Jev on species-blind text for split frames.
  A frozen manifest was then applied by `scripts/maintenance/promote_localization_selections.py`.
  These are *agent-panel* labels, not owner labels, so this gate is still open (#422).
- The legacy detector-only bbox repair path is no longer needed for new work.

### Rollback

Disable `bird_species.use_regions` and normalized-first reads together. The legacy detector path
and existing `bird_bbox` values remain available during the compatibility period.

---

## Stage 6 — Run optional downstream crop/fusion experiments

### Goal

Evaluate region inputs without changing established full-frame semantics prematurely.

### Mode contract

Every experimental output records one of:

- `full_frame`;
- `region`; or
- `fusion`.

The input artifact hash, region ID, crop-policy version, model version, and fusion version are part
of provenance.

**Storage prerequisite.** `image_model_scores` is keyed `(image_id, model_name)` and has no region
or input-mode dimension, so a full-frame and a region score from the same model cannot both be
stored as rows today; `is_shadow` only separates experimental models. Until a migration adds that
dimension, region IQA results stay in research artifacts (JSONL/reports), never in
`image_model_scores`. Whatever key extension is chosen, scoring completeness and fusion must keep
counting only non-shadow full-frame rows. Details:
[region scores and backfill](../../planning/localization-region-scores-and-backfill.md).

### Text-evidence and Jev decision boundary

Jev is a text/structured-state decision model, not a vision model. It cannot receive image bytes,
validate a detector box, measure crop quality, or recover visual facts omitted by an upstream
captioner. A Jev experiment therefore uses an explicit downstream boundary rather than becoming a
localization provider:

```text
region/crop -> visual evidence extractor -> versioned structured evidence
            -> Jev atomic judgments -> code-owned gate/policy -> shadow recommendation
```

The visual evidence extractor owns pixel-conditioned facts and their reliability: grounded subject
attributes, named quality bands, region/full-frame agreement, and pairwise differences within a
burst. Jev owns only semantic judgments over that state, such as keyword support, distinctiveness,
redundancy, or a bounded action choice. Geometry validation, thresholds, ranking, probability
composition, and all arithmetic remain in code.

Prefer compact, typed attributes over long prose or raw numeric dumps. Convert detector and quality
values to named, versioned bands for model-visible state while retaining the raw values in the
durable evidence record. Allowlist model-visible fields: file paths, GPS/EXIF, credentials, arbitrary
metadata, and unfiltered diagnostic text must not enter the hosted request.

Persist visual evidence separately from semantic judgments:

- an evidence artifact records its scope (`image`, `region`, or `stack`), source/rendition and
  region identities, extractor/model/config versions, evidence-schema version, raw measurements,
  model-visible state hash, evidence-confidence signal, and stated limitations; and
- a Jev judgment records the evidence hash, pinned and resolved model IDs, rubric key/version,
  primitive and option/level definitions, full probability vector, model confidence,
  evidence-sufficiency result, calibration version, decision-policy version, and shadow/authority
  state.

Stack judgments additionally record the ordered member-set hash and retained-set hash. A culling
judgment is stale when either context changes even if every image and region artifact remains
current. It must not reuse the image-scoped localization work claim as proof of group-scoped
completion.

Ask evidence sufficiency and the atomic consumer questions in the same request when they share one
state, matching the existing batched client behavior. The answers are independent: application code
must ignore or route a recommendation when evidence sufficiency, evidence confidence, or calibrated
decision confidence misses its action-specific gate. Never treat Jev confidence as confidence in
the original pixels.

Run Jev through a separate bounded, rate-limited queue with timeouts, `429` backoff, a circuit
breaker, and evidence-hash deduplication. SDK absence, missing credentials, timeout, or service
failure produces no verdict and never fails localization, scoring, tagging, or culling. Jev retry
work does not share or consume the localization GPU-repair lane.

### Consumer policy

| Consumer | Stage-6 mode |
|---|---|
| Production IQA/aesthetic score | full frame remains authoritative; region score is shadow-only |
| Technical failures | global full-frame metrics plus separately named subject-region metrics |
| MobileNet/culling embeddings | full frame only |
| CLIP/OpenCLIP similarity spaces | existing image spaces stay full-frame; region spaces are separate |
| Keyword scoring | shadow full-frame + region score fusion |
| Captioning | canonical scene caption plus optional subject-region clause |
| Accessibility | full-frame description plus optional subject detail |
| BioCLIP | region-first with full-frame fallback after Stage 5 gates |
| Keyword verification with Jev | report-only region-aware evidence; never removes or adds a production keyword |
| Culling with Jev | stack-scoped shadow only after pairwise visual evidence exists |

The existing crop study supports experimentation, not unconditional replacement: crop IQA is more
sensitive to constructed subject degradation, captions become more distinct, and culling does not
show a material crop benefit (`docs/reports/BIRD_BBOX_CROP_STUDY_2026-08-01.md:23-29`, `:72-100`).
Its species and caption results are not human accuracy evidence (`:118-125`).

The existing Jev Phase-0 arm is also a control, not promotion evidence. On 5,893 shadow calls over
whole-frame scores, captions, concepts, and retained-set similarity, direct historical-label
agreement was 0.256, pick recall was 0.017, multiclass Brier score was 0.997, mean decision
confidence was 0.454, and mean evidence sufficiency was 0.482
(`reports/typesafe-culling-real-data/phase0-jev-full-score-summary.md`). Typed output held under load,
but the supplied evidence did not support the requested decision.

Evaluate new region/pairwise evidence and Jev separately on folder-grouped splits:

| Arm | Evidence | Decision | Question answered |
|---|---|---|---|
| A | existing scores | deterministic/ranker baseline | what does the current evidence support? |
| B | scores plus region/pairwise evidence | the same ranker | does the new evidence add signal? |
| C | exactly Arm B evidence | Jev | does Jev add value over code/ranking? |
| D | existing whole-frame captions | Jev | does the known weak-evidence control reproduce? |

Arm B must beat Arm A before Arm C can be credited to Jev. Arm C must then beat Arm B on the same
evidence and meet calibration, coverage-risk, cost, and latency gates. Otherwise retain the ranker
and restrict Jev to narrower shadow judgments such as distinctiveness, redundancy, or keyword
support.

### Exit gate

- Full-frame, region-only, and fusion modes are evaluated on the same pinned population.
- Accuracy/factuality, false-negative propagation, throughput, GPU memory, model loading, and
  end-to-end runtime are reported.
- Region-aware keyword shadowing compares against genuine source confidence/similarity and human
  labels rather than treating default-filled `image_keywords.relevance_weight` values as a
  calibrated baseline.
- Evidence extractors are evaluated independently before their output is credited to Jev; the
  four-arm comparison reports folder-grouped discrimination, calibration, coverage, cost, and
  latency.
- Detector, evidence, evidence-sufficiency, and Jev decision confidence are reported separately,
  with action-specific thresholds calibrated on held-out data.
- Stack membership and retained-set changes invalidate group-scoped judgments, while Jev outage and
  retry exhaustion leave core and localization convergence unchanged.
- A consumer ships crop/fusion only when its own quality gate passes; there is no global “crops
  enabled” switch.

### Rollback

Disable the individual consumer flag. Disabling `typesafe.enabled` stops all new Jev calls without
invalidating evidence artifacts. Shadow rows may remain for research but cannot influence production
scores, culling, keywords, or metadata.

---

## Stage 7 — Controlled repair and backfill

### Goal

Refresh missing or stale localization artifacts without requiring an immediate full-library scan
or starving core pipeline work.

### Scheduling order

1. Import existing `bird_bbox` values and sentinels.
2. Process new and source-changed images.
3. Repair `birds`-keyword images with no current attempt, a retryable error, or a deduplicated
   keyword/negative-observation conflict.
4. Process explicitly requested folders.
5. Sample the remaining legacy-unversioned population.
6. Expand to the remaining library only after cost and quality gates pass.

### Auto-drive model

Do not make localization the one earliest blocking folder bucket. Maintain:

- the existing core pipeline bucket; and
- a separately rate-limited localization-repair lane.

Reuse Stage 4's bounded retry and claim mechanism. Exhaustion remains visible for operator action
instead of looping. Source, detector, config, or rendition-version changes reset eligibility
deliberately. Backfills persist their cursor/progress so an interruption resumes without replaying
completed partitions.

### Cost gate

Measure rather than assume:

```text
current incremental cost = N(birds-keyword candidates) × (decode + detector)
all-image incremental cost = N(metadata-complete new/changed images) × (decode + detector)
cost multiplier = N(all eligible images) / N(birds-keyword candidates)
```

The crop-study snapshot contains 37,417 real boxes and 29,068 no-detection sentinels with no NULL
remaining (`docs/reports/BIRD_BBOX_CROP_STUDY_2026-08-01.md:62-70`). The stage 2 live survey
(2026-09-22) has since grown to 76,086 outcomes: 41,001 boxes, 35,085 sentinels, 3 decode errors
and 320 NULLs (see the stage 2 status above). Those outcomes should be imported, not recomputed
blindly.

`scripts/backfill_bird_bbox.py` was a detector-only backfill that wrote `images.bird_bbox` alone,
bypassing normalized regions. It is rerouted (#638): it now queues ID-scoped localization jobs for
the same candidates and never writes `bird_bbox`, which only the selection projection writes.

This stage backfills **boxes**, not scores. There is no plan to backfill region IQA into production
tables; that remains Stage 6 shadow work behind its own gates.

### Exit gate

- Repair claims are idempotent under concurrent manual, auto-drive, and run-submission requests.
- Core pipeline folders continue advancing while localization repairs are failed or cooling down.
- Operators can see current, stale, negative, retryable, terminal, and legacy-unversioned counts.
- Every broad backfill exposes a dry-run count and estimated detector/decode cost before execution.
- A representative benchmark establishes whether direct all-image detection meets the agreed
  GPU-hour and ingest-latency budgets. A two-pass triage design is considered only if it does not.

### Rollback

Disable `localization.repair.enabled`, leave new-image localization active if healthy, and retain
the last successful artifacts. Cancel queued repair jobs without invalidating normalized rows.

---

## Stage 8 — Retire compatibility paths

### Goal

Remove duplicate sources of truth after all consumers and operational workflows use normalized
localization artifacts.

### Preconditions

- Backend and gallery contracts read normalized regions.
- No supported consumer performs authoritative reads directly from `images.bird_bbox`.
- No supported writer, including `scripts/backfill_bird_bbox.py`, writes `images.bird_bbox` without
  a normalized run.
- BioCLIP no longer owns detector loading or bbox-only repair.
- Normalized artifacts, repair, restart/recovery, and auto-drive have completed a compatibility
  period of at least one complete release with no unresolved convergence regressions.
- Rollback telemetry confirms that normalized-first reads can be disabled independently.

### Changes

- Stop dual-writing `images.bird_bbox`.
- Retain a synthesized compatibility field or database view for supported external readers.
- Remove the embedded bird-detection path and legacy bbox-only repair code.
- Remove legacy completeness predicates that make bird-species completion depend on `bird_bbox`.
- Deprecate the JSONB column. Any physical drop is a later, separately reviewed migration after
  compatibility consumers have been removed.
- Promote only benchmark-approved crop/fusion modes; leave rejected experimental paths disabled or
  remove them.

### Exit gate

- Searches, API telemetry, and compatibility tests show no direct legacy reads.
- A rollback rehearsal can re-enable the synthesized legacy representation without rerunning
  detection.
- Documentation and API/schema references identify normalized regions as the sole authority.

### Rollback

Before the eventual column-drop migration, re-enable synthesized or dual-written `bird_bbox`.
After the drop, rollback uses the normalized-to-legacy projection; it must not require restoring a
database backup or rescanning image files.

---

## Cross-stage validation matrix

| Area | Required scenarios |
|---|---|
| Unit | coordinate transforms, orientation, padding, hashes, multi-box ranking, status mapping, invalidation, input-mode selection |
| Integration | submit → plan → claim → localize → consume, every selector form, ordering rejection, both submission APIs, dual-read/write, region/full-frame fallback, strict shadow isolation |
| Migration | every legacy bbox/sentinel shape, malformed payload, NULL, unknown provenance, existing species keywords, repeat upgrade, rollback projection |
| Recovery | crash during detection, region transaction, crop creation, consumer inference, parent/child success/failure/cancellation, enqueue failure |
| Concurrency | duplicate runs, repair versus normal run, source change during inference, detector-version transition |
| Auto-drive | retryable failures do not block core work, backoff converges, terminal outcomes stop requeueing, stale versions reopen work |
| RAW/orientation | EXIF orientations 1–8, embedded preview/rawpy differences, display/source coordinate round trips |
| ML quality | full frame vs region vs fusion, false-negative recovery, multi-subject accuracy, calibration and small-subject slices |
| Semantic decisions | evidence-schema and rubric versioning, allowlisted state, evidence-hash deduplication, image/region/stack invalidation, independent confidence gates, same-evidence ranker-vs-Jev comparison, model pinning, timeout/429/outage fail-open behavior |
| Performance | decode/detector/crop/model time, throughput, GPU memory, model-load overhead, cache hit rate, DB growth, end-to-end run time |

## Promotion checklist

Before promoting any stage:

- The previous stage's exit gate is met in a production-shaped environment.
- Metrics and failure taxonomy are available before enabling the feature broadly.
- Rollback is configuration-only or additive-data-safe.
- New output carries source, model, detector, input-mode, and crop-policy provenance.
- Text-only judgments additionally carry the evidence hash/schema, scope identity, rubric and policy
  versions, full probabilities, calibration version, and pinned/resolved model IDs.
- Core full-frame inference has an explicit fail-open path.
- Tests cover restart, concurrent claims, auto-drive convergence, and stale-artifact invalidation.
- A release note states which behavior is authoritative and which remains shadow-only.

## Decisions that remain benchmark-gated

The rollout does not pre-decide:

1. whether direct all-new-image detection meets the processing budget or needs validated triage;
2. which non-BioCLIP consumers should promote crop/fusion output; or
3. how many simultaneous subject regions should be authoritative in product-facing species results;
   or
4. whether Jev adds a calibrated decision benefit over a deterministic/ranker consumer of the exact
   same region and pairwise evidence.

Defaults until those decisions are made are direct localization for new/changed images, no broad
legacy rescan, three consumer crops at most, full-frame culling, and full-frame production scoring.

## Related pages

Default-off [authority shadow observation](../../technical/LOCALIZATION_AUTHORITY_SHADOW.md)
adds durable evaluations and proposed lifecycle actions. It does not promote #694
selections, qualify a policy, expand species scope or change the Stage 8 gates.

- [localization-rollout-supplement-2026-09-08.md](localization-rollout-supplement-2026-09-08.md) — review evidence, current implementation snapshot, and resolved design details
- [../../planning/localization-region-scores-and-backfill.md](../../planning/localization-region-scores-and-backfill.md) — box vs region-score backfill, and full-frame vs crop score storage today vs Stages 5–7
- [phase-graph.md](phase-graph.md) — current phase order and prerequisites
- [phase-preconditions.md](phase-preconditions.md) — completeness and work-claim gates
- [phase-status-machines.md](phase-status-machines.md) — IPS, run-stage, and folder states
- [control-plane.md](control-plane.md) — dispatcher, planner, auto-drive, and healing
- [persistence.md](persistence.md) — current phase persistence
- [phases/metadata.md](phases/metadata.md) — thumbnail and RAW-rendition boundary
- [../../reports/localization-stage1-control-plane-2026-09-22.md](../../reports/localization-stage1-control-plane-2026-09-22.md) — stage 1 completion report
- [../../reports/localization-stage2-normalized-persistence-2026-09-22.md](../../reports/localization-stage2-normalized-persistence-2026-09-22.md) — stage 2 completion report
- [phases/bird-species.md](phases/bird-species.md) — current embedded detector and BioCLIP path
- [../../reports/BIRD_BBOX_CROP_STUDY_2026-08-01.md](../../reports/BIRD_BBOX_CROP_STUDY_2026-08-01.md) — current crop evidence and limits
- [../../reports/bird-detection-recall-2026-09-07.md](../../reports/bird-detection-recall-2026-09-07.md) — small-subject recall finding and detector benchmark rationale
- [../../reports/subject-detector-comparison-2026-09-24.md](../../reports/subject-detector-comparison-2026-09-24.md) — extra #377 arm: an open COCO detector (RTMDet-tiny) at 640 reaches YOLO-1280 recall on 640-misses (82%) at 4% vs 63% FP; candidate second provider for Stages 3–4
- [../../planning/pipeline-streamlining.md](../../planning/pipeline-streamlining.md) — reviewed target pipeline built on this rollout (#410), with its [spec hub](../../specs/pipeline-streamlining/INDEX.md): rendition #406, phase graph #407, cascade #408, subject-aware scoring #409, scene route #412, species #413
- [../../planning/subject-aware-culling-evidence.md](../../planning/subject-aware-culling-evidence.md) — proposed Stage 6 evidence extractor (six subject-conditioned criteria, pairwise stack evidence, Arm B ranker) and its stage-by-stage mapping: keypoint/mask artifacts (2, 4), rendition fit/resampler identity and targeted second pass (3), burst propagation (5)
