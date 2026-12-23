---
type: Documentation Index
title: Reports index
description: Index of historical reports, research, reviews, and debugging sessions under docs/reports/.
resource: docs/reports/INDEX.md
tags: [docs, reports, index]
timestamp: 2026-10-21T02:56:24Z
okf_version: 0.2
---

# Reports — Index

Historical reports, research, reviews, and debugging sessions.

## Work Summaries & Research

| Document | Description |
|----------|-------------|
| [WORK_SUMMARY_2026-03-08.md](WORK_SUMMARY_2026-03-08.md) | Work summary |
| [raw-decode-comparison-2026-10-06](raw-decode-comparison-2026-10-06.md) | Six Nikon fixtures: embedded previews versus rawpy and LibRaw CLI, with failure and pixel evidence. |
| [localization-rollout-operations-2026-10-07](localization-rollout-operations-2026-10-07.md) | Revision 0040 deployment, a 34-image live batch, merged strict-retry fix with 103 cloud checks, and read-only preflight for the remaining production gate. |
| [localization-rollout-continuation-2026-10-08](localization-rollout-continuation-2026-10-08.md) | Merged strict retry fix loaded, full selected-region keypoint coverage, species comparison, and pending production lane gate. |
| [localization-stage4-live-nef-2026-10-09](localization-stage4-live-nef-2026-10-09.md) | Twelve live wildlife NEFs: two automatic lane jobs completed, ten detections, one no-detection, one scene-route skip; normal indexing timestamp mismatch remains. |
| [localization-rollout-next-steps-2026-10-09](localization-rollout-next-steps-2026-10-09.md) | Historical October 9 handoff; supersession link routes to the merged #594 status and current operational tasks. |
| [bird-species-abstention-2026-10-08](bird-species-abstention-2026-10-08.md) | BioCLIP 2 on the 213 panel crops: a 0.5 floor keeps 92% at 93.5% precision; nine list additions help in-sample but add confident look-alike errors; ships `bird_species.min_confidence` (#422). |
| [WORK_SUMMARY_2026-05-26.md](WORK_SUMMARY_2026-05-26.md) | Auto-drive run 3245 investigation + empty composite scores dry-run |
| [bird-species-keywords-2026-08-31/summary.md](bird-species-keywords-2026-08-31/summary.md) | Preserve `birds` on species writes; IPS-only no-match state (replaces `birds:species-exhausted` keyword) |
| [DEEP_RESEARCH_REPORT.md](DEEP_RESEARCH_REPORT.md) | Deep research report |
| [CLIP_MODELS_CULLING_SCORING_2026-05-23.md](CLIP_MODELS_CULLING_SCORING_2026-05-23.md) | CLIP / OpenCLIP / MetaCLIP for culling and prompt-based scoring |
| [CULLING_MODEL_RECOMMENDATION_2026-05-29.md](CULLING_MODEL_RECOMMENDATION_2026-05-29.md) | Model choice for grouping, mishot rejection, and stack selection (post L/14 spike) |
| [CULL_DISTRIBUTION_AUDIT_2026-06.md](CULL_DISTRIBUTION_AUDIT_2026-06.md) | Pick/reject/neutral distribution audit — policy 1.0 vs 2.0, stack/sub-stack invariants |
| [MCP_USAGE_RELIABILITY_AUDIT_2026-07.md](MCP_USAGE_RELIABILITY_AUDIT_2026-07.md) | Compact MCP transcript usage heatmap + live probe matrix; datetime JSON worker crash fix |
| [CODEBASE_SIZE_AUDIT_2026-07.md](CODEBASE_SIZE_AUDIT_2026-07.md) | LoC audit snapshot (July 2026) — post Phase 1 API split; pre/post Phase 1b electron router |
| [CODEBASE_SIZE_AUDIT_2026-06.md](CODEBASE_SIZE_AUDIT_2026-06.md) | LoC audit snapshot (June 2026) — baseline; feeds refactor plan |
| [BRANCH_DOCS_SALVAGE_2026-07.md](BRANCH_DOCS_SALVAGE_2026-07.md) | Branch cleanup audit — docs-only gallery branches archived/deleted; UNMERGED code branches retained |
| [PICKED_ADVISORY_GAP_195193_2026-06-21.md](PICKED_ADVISORY_GAP_195193_2026-06-21.md) | Agent cull picked-image advisory gap — forensics, strict_v2 A/B, production defaults |
| [BIRD_BBOX_CROP_STUDY_2026-08-01.md](BIRD_BBOX_CROP_STUDY_2026-08-01.md) | Bird-bbox crop vs full frame per pipeline phase — pinned 236-image re-sweep; IQA 2.4–17.5× more sensitive, culling no benefit |
| [bird-detection-recall-2026-09-07](bird-detection-recall-2026-09-07.md) | Bird detection recall floor — 39 of 59 eagle frames returned `{"detected": false}`; driver is subject size at `imgsz=640`, floor near `area_frac` 0.04 |
| [cascade-benchmark-2026-09-27](cascade-benchmark-2026-09-27.md) | Spec 03 AC-16 on upstream RTMDet weights: fallback 0.40 without retry gives 83% recall at 4% false positives on the independent strata (passes AC-18); agreement arm reproduced |
| [bird-v1-shadow-rescan-2026-09-28](bird-v1-shadow-rescan-2026-09-28.md) | Complete 35,209-image v1 shadow rescan: 16,666 candidate boxes; owner review found only 29 usable primary boxes among 144 balanced detected examples, so production promotion remains held |
| [bird-v1-owner-review-2026-09-29](bird-v1-owner-review-2026-09-29.md) | Owner review of 216 shadow-rescan frames: 79/144 detected frames had no visible bird, and 29/144 had a usable primary crop; production promotion remains blocked |
| [bird-v1-failure-review-2026-09-30](bird-v1-failure-review-2026-09-30.md) | Complete owner diagnosis of 79 false detections and 35 bad v1 primaries; 26 bad primaries have a usable review-JPEG alternative, but production promotion remains blocked |
| [bird-v1-promotion-gate-2026-10-01](bird-v1-promotion-gate-2026-10-01.md) | All 26 failure-review rescues reproduce on production renditions; the frozen RTMDet-bird rule failed independent owner validation (best stratum 53/60, Wilson lower 0.78 < 0.90), so no v1 box is promoted |
| [scene-route-benchmark-2026-10-02](scene-route-benchmark-2026-10-02.md) | Owner-labelled scene benchmark: SigLIP2 zero-shot best (macro F1 0.75); bird route frozen at p >= 0.065, skipping 5/77 incidental-bird images and 75% of non-bird detector runs; filters 114/182 v1 false detections |
| [model-selection-session-2026-10-01](model-selection-session-2026-10-01.md) | Cursor session: label-free `model_selection_report` implementation; links to live `reports/model_selection/latest/` and Codex study bundle |
| [model-selection-codex-handoff-2026-10-02](model-selection-codex-handoff-2026-10-02.md) | Codex `_2` handoff — frozen snapshot/sample hashes, 900-unit blind review design, 300-stack exploratory audit, CLI commands |
| [scoring-loop-ordering-2026-10-05](scoring-loop-ordering-2026-10-05.md) | Image-major vs model-major scoring: model-major frees no VRAM and breaks resume/XMP; recommend micro-batched image-major with resident models, decode-once first (NEF decode ≈ 3× the 5-model ensemble); reconciles an external generic analysis |
| [model-selection-findings-2026-10-02](model-selection-findings-2026-10-02.md) | Wiki snapshot of label-free verdicts and deprecation hypotheses (statistical only) |
| [model_evaluation_and_curation_plan](model_evaluation_and_curation_plan.md) | Phase 1–3 curation roadmap — canonical evidence-source table, promotion gates, proposed config/culling changes |
| [owner-picks-ranking-evaluation-2026-11-02](owner-picks-ranking-evaluation-2026-11-02.md) | Pre-registered #739 evaluation: a ranker learned from owner exports does not beat `score_general` (top-1 0.371 vs 0.407); not adopted. The dedicated rank (#474) also does not beat `score_general` on owner picks |
| [deliver-master-runbook-2026-10-02](deliver-master-runbook-2026-10-02.md) | Finish PR #471 + consolidate model-selection commits; PowerShell `Consolidate-DeliverToMaster.ps1` |
| [bird-detect-v0-v1-blind-compare-2026-09-28](bird-detect-v0-v1-blind-compare-2026-09-28.md) | Owner blind A/B on 189 divergent #377 frames: v1 won 119/170 decisive picks, mostly one-model-missed cases; v0 won 43/61 when both boxes diverged |
| [detector-benchmark-2026-09](detector-benchmark-2026-09.md) | 339-frame human-labelled comparison of 640, 1280, and tile-on-miss; recall gains carry substantial false positives, so defaults remain unchanged |
| [localization-stage1-control-plane-2026-09-22](localization-stage1-control-plane-2026-09-22.md) | Localization rollout stage 1 — control-plane consolidation; the `/start` endpoints are prefix-expanding, not a gating hole |
| [upstream-weights-identity-2026-09-25](upstream-weights-identity-2026-09-25.md) | Research detector, pose and mask ONNX weights are tensor-identical to upstream RTMDet-tiny COCO, RTMPose-m AP-10K and U²-Net-p; B6 reduces to packaging |
| [eye-keypoint-spot-check-2026-09-27.md](eye-keypoint-spot-check-2026-09-27.md) | #426 shadow eye keypoints: library backfill (20,165 detected) and a Jev-adjudicated judge-panel spot check; consumer threshold 0.8 |
| [bbox-llm-judge-panel-2026-09-24](bbox-llm-judge-panel-2026-09-24.md) | Box quality by blind LLM-agent panel (95% correct on owner bird-free frames): yolo640 73% TIGHT when boxed but misses half; open detector weak on small birds, strong on large/missed; yolo1280 vs open detector tie 24–24; Jev 82% after rubric alignment |
| [keywords-captions-species-comparison-2026-09-24](keywords-captions-species-comparison-2026-09-24.md) | #377 cohort: towers tie (AUC 0.94–0.97) but softmax-over-26 misses ~1/3 of birds; Florence-2 captions 99% / 7%; BioCLIP beats general CLIP on species (4-agent blind panel on 193 disagreements: 134 vs 16; ≈74% vs 25% accuracy; Jev ≥0.7 agrees 92%); 12 misses are species missing from the list |
| [subject-detector-comparison-2026-09-24](subject-detector-comparison-2026-09-24.md) | #377 cohort + open COCO detector (RTMDet-tiny): 82% recall at 4% FP on 640-misses vs YOLO-1280 82% / 63%; rejects 21/28 YOLO false boxes; median IoU 0.82 with YOLO boxes |
| [subject-evidence-probe-2026-09-24](subject-evidence-probe-2026-09-24.md) | Arm A vs subject-evidence probe on 236 agent-labelled frames / 54 bursts — B ≈ A overall (0.574 vs 0.574), B leads best-vs-reject (0.669 vs ≤0.563); small subjects at chance; needs ~300 human-labelled bursts |
| [reference-culling-shadow-scores-2026-09-25](reference-culling-shadow-scores-2026-09-25.md) | Reference culling design on all 76,822 images: 7 headline scores as shadow models, 93 dims + records + bursts + embeddings in schema `refcull`; composite vs general ρ 0.30 (models inter-correlate at 0.40), eye evidence strongest (0.41), best-frame match 37%, no-subject frames diverge; agreement only (no human labels) |
| [localization-stage2-normalized-persistence-2026-09-22](localization-stage2-normalized-persistence-2026-09-22.md) | Localization rollout stage 2 — `image_localization_runs` + `image_regions`; survey of all 76,089 legacy `bird_bbox` rows; landed dormant |
| [BIRD_CROP_FOCUS_MEASURES_2026-08-03.md](BIRD_CROP_FOCUS_MEASURES_2026-08-03.md) | Classical focus measures + camera AF metadata for bird-crop focus decisions — measures at chance; AF geometry available on 91.5% and informative |
| [RESEARCH_SESSIONS_2026-08-05.md](RESEARCH_SESSIONS_2026-08-05.md) | **Hub** — concurrent bird-crop (#317) and student-scorer E2 (#323) research sessions paused 2026-08-05; start here |
| SESSION_BIRD_CROP_FOCUS_2026-08-05.md (private archive) | Session record (Claude Code) — pinned re-sweep → Phase 4 focus research → `modules/focus_quality.py`; 15 corrections |
| SESSION_BIRD_CROP_CLOSEOUT_2026-08-05.md (private archive) | Session record (Cursor Agent) — multi-agent labelling, sequential Track A recovery, Arm B vs labels, CSV exporter |
| [INPUT_SIZE_CULLING_2026-05-29.md](INPUT_SIZE_CULLING_2026-05-29.md) | Thumbnail / long-edge sweep for culling embeddings + IQA signal quality |
| [INPUT_SIZE_CULLING_PRELIMINARY_2026-05-30.md](INPUT_SIZE_CULLING_PRELIMINARY_2026-05-30.md) | Input-size study Phase 0 results, run blockers, future plan (partial run) |
| [AUTO_CULLING_ALGORITHMS_RESEARCH_2026-05-23.md](AUTO_CULLING_ALGORITHMS_RESEARCH_2026-05-23.md) | Image auto-culling algorithms and best practices |
| [PARTNER_UPDATES.md](PARTNER_UPDATES.md) | Updates from partner agents |
| [IAA_PAPER_ANALYSIS.md](IAA_PAPER_ANALYSIS.md) | Analysis of modern IAA models paper |
| [IAA_MODELS_LOCAL_DEPLOYMENT.md](IAA_MODELS_LOCAL_DEPLOYMENT.md) | IAA models overview (converted from PDF) |
| [IAA_MODELS_SURVEY_2024_2025.md](IAA_MODELS_SURVEY_2024_2025.md) | 2024–2025 IAA models survey (converted from PDF) |

## Architecture & pipeline notes

| Document | Description |
|----------|-------------|
| [GRADIO_SERVING_DECISION.md](GRADIO_SERVING_DECISION.md) | Why Gradio + FastAPI fits this product; when Triton/BentoML would matter |
| [CULLING_NO_STACKS_INVESTIGATION_2026-03-15.md](CULLING_NO_STACKS_INVESTIGATION_2026-03-15.md) | Culling phase done but no stacks — SelectionRunner phase-order bug (fixed) |
| [PHANTOM_CULLING_DONE_2026-09-01.md](PHANTOM_CULLING_DONE_2026-09-01.md) | Culling phase done but no stacks, second cause — auto-drive phantom reconcile marked never-clustered images complete, hiding 74 folders from Drive (fixed, #340/#341) |
| [AUTODRIVE_REPROCESSING_INVESTIGATION_2026-05-26.md](AUTODRIVE_REPROCESSING_INVESTIGATION_2026-05-26.md) | Auto-drive false reprocessing (run 3245) — `stale_executor` / executor_version policy |
| [RUN_DATA_GAP_BADGES_FIX_2026-06-30.md](RUN_DATA_GAP_BADGES_FIX_2026-06-30.md) | Misleading "Data gaps" badge on completed runs (run 4555) — hash-based indexing completeness + phase-scoped post-run audit |
| [AUTO_DRIVE_FIX_SUMMARY.md](AUTO_DRIVE_FIX_SUMMARY.md) | Operator summary — fixes for planner version gate + runs_autodrive buckets |
| [AUTODRIVE_REPROCESSING_SUMMARY.md](AUTODRIVE_REPROCESSING_SUMMARY.md) | Short investigation summary (run 3245) — links to fix summary and full RCA |
| [RUN_ORCHESTRATION_AUDIT_2026-04-17.md](RUN_ORCHESTRATION_AUDIT_2026-04-17.md) | Run orchestration audit — MUSIQ import regression, dispatcher busy-as-fail, stale `running` rows, path-validation gap, MCP SSE event-loop stalls |
| [UNIFIED_INPUT_POLICY_2026-05-31.md](UNIFIED_INPUT_POLICY_2026-05-31.md) | Unified input pixel policy across the pipeline (resize / long-edge) |
| [CODE_REVIEW_2026-04-15.md](CODE_REVIEW_2026-04-15.md) | Code review of 2026-04-15 commits — job_type stability, MUSIQ imports, indexing log persistence, conflict-marker guard, `a6fdb34` scratch/junk blocker |
| [UI_RUNS_CODE_REVIEW_2026-04-18.md](UI_RUNS_CODE_REVIEW_2026-04-18.md) | Deep review of `/ui/runs` — 30 findings across cancel/pause races, enqueue-vs-phases race, limit=120 active drop, status enum drift, WS perf |

## Project Reviews

| Document | Description |
|----------|-------------|
| [project-reviews/INDEX.md](project-reviews/INDEX.md) | Project review summaries and detailed reviews |
| [project-reviews/UX_UI_REVIEW_2026-03-12.md](project-reviews/UX_UI_REVIEW_2026-03-12.md) | UX/UI heuristic review of current WebUI |
| [CODE_DESIGN_REVIEW_2026-04-18.md](CODE_DESIGN_REVIEW_2026-04-18.md) | Comprehensive code & design review — 3 critical, 5 high, 7 medium findings (execute_code RCE, cancelled/canceled duality, connection leaks, stuck jobs, god object) |
| [SECURITY_FIXES_2026_04_19.md](SECURITY_FIXES_2026_04_19.md) | Security & architecture fixes (RCE mitigation, connection leaks, thread safety, status normalization) |
| [STATIC_ANALYSIS_2026-05-23.md](STATIC_ANALYSIS_2026-05-23.md) | Static analysis of v7.20.0 (LLM judges, Runs auto-drive, DB Explorer) — 1 critical, 3 high, 5 medium findings; SQL exfiltration, /transaction DDL bypass, loop-guard blind spot |

## Archived point-in-time audits

Superseded or snapshot-only; kept under [`../archive/reports/`](../archive/reports/).

| Document | Description |
|----------|-------------|
| [CODE_DESIGN_REVIEW_legacy.md](../archive/reports/CODE_DESIGN_REVIEW_legacy.md) | Older undated code & design review |
| [2026_02_09_CODE_AND_DESIGN_REVIEW.md](../archive/reports/2026_02_09_CODE_AND_DESIGN_REVIEW.md) | February 2026 review snapshot |
| [RCA_runs_audit_2026-04-22.md](../archive/reports/RCA_runs_audit_2026-04-22.md) | RCA — runs audit (April 2026) |
| [FIX_PLAN_runs_audit_2026-04-22.md](../archive/reports/FIX_PLAN_runs_audit_2026-04-22.md) | Fix plan — runs audit (April 2026) |

## Debugging sessions (historical)

| Document | Description |
|----------|-------------|
| [DEBUGGING_SESSIONS_HUB.md](DEBUGGING_SESSIONS_HUB.md) | Hub — links to archived Gradio/fullscreen incident notes |

**Archive:** [archive/reports/debugging-sessions/](../archive/reports/debugging-sessions/INDEX.md) (full session files).

## Release snapshots (dated)

| Document | Description |
|----------|-------------|
| [RELEASE_HANDOFF_2026-04-10_2026-04-11.md](RELEASE_HANDOFF_2026-04-10_2026-04-11.md) | Cross-repo release handoff (dated snapshot) |
| SESSION TRANSCRIPT DIGESTS (private archive) | Router for wiki digests distilled from gitignored session exports (public fact layer) |
| SESSION_TRANSCRIPTS_OCTOBER_2026.md (private archive) | October 2026 master session transcript catalog, cryptographic hash inventory, and thematic mapping (37 files). |
| SESSION_TRANSCRIPT_DIGEST_2026-10-model-selection.md (private archive) | Session digest: label-free model selection, score analytics, within-stack correlation divergence, and review protocol. |
| SESSION_TRANSCRIPT_DIGEST_2026-10-localization-stage5-shadow.md (private archive) | Session digest: Stage 5 localization rollout, 4,401-image shadow run, 9p ExifTool retry fix, and small-crop geometry promotion. |
| SESSION_TRANSCRIPT_DIGEST_2026-10-orientation-retag-recovery.md (private archive) | Session digest: RAW portrait thumbnail orientation bug #418, keyword ownership fix #586, and job 6945 sleep recovery. |
| SESSION_TRANSCRIPT_DIGEST_2026-10-vector-space-separation-and-meta-skills.md (private archive) | Session digest: 3-repeat timing baseline #416, BioCLIP crop vector space collision #641, migration 0042, and resume meta-skills. |
| SESSION_TRANSCRIPT_DIGEST_2026-10-localization-gaps-and-focus-evidence.md (private archive) | Session digest: localization rollout gap analysis, 11-frame autofocus study in `docs/af-focus-evidence`, and OpenAPI sync. |
| SESSION_TRANSCRIPT_DIGEST_2026-10-runtime-plan-and-phase2-execution.md (private archive) | Session digest: localization runtime plan execution, 143-image `read_normalized_first` rollback drill, and Jev harness repair. |
| SESSION_TRANSCRIPT_DIGEST_2026-10-focus-culling-and-pipeline-integration.md (private archive) | Session digest: eye keypoint sharpness tie-breaker for bursts, `is_image_bird_species_complete` edge case fix, and v9.2.1 release. |
| SESSION_TRANSCRIPT_DIGEST_2026-10-neardupe-experiments-and-pilot.md (private archive) | Session digest: near-duplicate burst culling, variance decomposition, Lightroom XMP soft-culls schema `<xmpDM:pick>-1</xmpDM:pick>`, and the E7 pilot. |
| [localization-species-policy-validation-2026-10-10](localization-species-policy-validation-2026-10-10.md) | Complete frozen 369-species/0.5 comparison: 4,401 distinct expected results, zero final skips; byte-identical staging bypassed shadow-run ExifTool timeouts; frozen inputs/baseline and production state unchanged. |
| [localization-session-work-log-2026-10-10](localization-session-work-log-2026-10-10.md) | Complete 4,401-image frozen comparison, recovery provenance, mounted-source ExifTool diagnosis and requested Docker shutdown. |
| [localization-agent-panel-gates-2026-10-12](localization-agent-panel-gates-2026-10-12.md) | Final gates and #594 merge receipt: cascade passes; small-crop species fails; live activation/refresh and small-selection exclusion remain. |
| [localization-geometry-only-activation-2026-10-13](localization-geometry-only-activation-2026-10-13.md) | Geometry-only species exclusion, box ownership and stopped activation preflight for four changed production boxes. |
| [localization-stage5-activation-2026-10-15](localization-stage5-activation-2026-10-15.md) | Stage 5 live: 4,401 large/medium images refreshed and verified with region BioCLIP; 274 rule/4 small selections geometry-only; cascade enablement held on missing onnxruntime. |
| [bird-species-list-379-gate-2026-10-16](bird-species-list-379-gate-2026-10-16.md) | Agent-panel gate adopting a 379-name Austin-ordered species list; three proposed additions rejected. |
| [bird-species-prompt-gate-2026-12-23](bird-species-prompt-gate-2026-12-23.md) | Taxonomy-plus-common-name BioCLIP 2 prompt on 5,764 stored crops: failed two of five rules, so the common-name prompt stays. |
| [retag-418-session-2026-10-17](retag-418-session-2026-10-17.md) | #418 re-tag (job 6945) recovered after host sleep failed it; restart vs resume, progress timeline, verification and follow-up decisions. |
| [jev-1.14-image-inputs-assessment-2026-10-16](jev-1.14-image-inputs-assessment-2026-10-16.md) | Jev 1.14 image inputs: verified claims, tooling gaps, gate use cases and conditions before use; research only. |
| [timing-baseline-2026-10-18](timing-baseline-2026-10-18.md) | Three-repeat decode and model timing baseline, routed-versus-local control, memory limits and rollout cost gates. |
| [localization-stage8-readiness-2026-10-23](localization-stage8-readiness-2026-10-23.md) | #660 repair close-out, WebUI on v9.2.0, read_normalized_first rollback drill, 43 legacy/view bbox disagreements, backfill reroute and remaining #638 gates. |
| [localization-rollout-summary-2026-10-22](localization-rollout-summary-2026-10-22.md) | One-page summary of the eight-stage localization rollout: goal, timeline, stage status, gates, deployment, open work and documentation drift. |
| [phase-graph-review-2026-10-24](phase-graph-review-2026-10-24.md) | Phase graph rebuilt from data dependencies and timing: #407 AC-9 superseded, culling flag stays on, changes C-1 to C-4. |
| [model-suitability-audit-2026-10-25](model-suitability-audit-2026-10-25.md) | External audit of the model-suitability export: no independent culling labels, within-stack agreement collapse, composite-distorted partial correlation; defects #685–#687. |
| [localization-continuation-2026-10-19](localization-continuation-2026-10-19.md) | Interrupted repair, historical box drift, local reader/outage fixes and fresh-backup admission preparation awaiting checkpoint/runtime acceptance. |
| [localization-promotion-gate-2026-10-26](localization-promotion-gate-2026-10-26.md) | Hook repair verified, backfill/cohort freeze complete and WebUI restored; only Antigravity passes the 18/20 calibration threshold. |
| [localization-rollout-summary-2026-11-04](localization-rollout-summary-2026-11-04.md) | Latest localization rollout overview: intentions, goal, background, live status, specs and features, and blockers. |
| [localization-coverage-recount-2026-12-15](localization-coverage-recount-2026-12-15.md) | Read-only recount for #638/#810: 40,376 bird-tagged images, 0 current v0 runs, 31,636 with an active selection, 6,129 no_detection; R2 shadow accepts 23,519. |
| [localization-owner-validation-694-2026-11-11](localization-owner-validation-694-2026-11-11.md) | #694 owner labels on all 390 frames: no band reaches the 0.90 bar (large 121/130), so nothing is promoted; poor crops dominate. |
| [windows-native-onnx-runtime-spike-2026-11-15](windows-native-onnx-runtime-spike-2026-11-15.md) | #875 ONNX Runtime natively on Windows: DirectML, CUDA, OpenVINO and Windows ML from Python all run on the 8 GB laptop; no NPU there. Covers parity settings (TF32, iGPU FP16) and a DirectML session-lifetime crash. |
| [scoring-design-2026-12-08](scoring-design-2026-12-08.md) | #904 T-5: image-major, micro-batch and model-major scoring on 200 photos. Speed (4.4–4.6 images/s) and peak RAM (8.7–8.8 GB) barely change with loop order. Unloading per model saves about 1 GB of VRAM, and releasing between phases frees VRAM but not host RAM. Overlapping scoring and keywords saves 14%. Only image-major is safe to resume with today's completeness rule. |
| [tf-subprocess-split-2026-12-07](tf-subprocess-split-2026-12-07.md) | #904 T-3: TensorFlow models in a child process (loopback GPU runner or spawn worker), torch scorers in the parent. Total memory rises 0.45 GB, but the child's 6.2 GB comes back when it exits; two CUDA contexts cost 90 MB of VRAM; the parent survives SIGKILL and resumes; start-up is 37–43 s per child. |
| [gpu-studies-2026-12-14](gpu-studies-2026-12-14.md) | RTX 3070, gpu-shell: batching the 5-model torch scoring stack at 8 photos is 1.47x faster in fp32 with unchanged scores; fp16 autocast plus batch 8 is 2.34x faster (Spearman >= 0.9998 vs fp32); fp16 alone helps only LIQE; bf16 not worth it. |
| [gpu-experiments-2026-12-14](gpu-experiments-2026-12-14.md) | RTX 3070, gpu-shell: dropping per-image `empty_cache()` makes the 5-model torch stack 12% faster with identical scores; unloading frees 1,286 MiB of VRAM but no host RAM (`malloc_trim` 10 MB); load, latency, RAM and VRAM for 10 models; #570 input variants on 30 landscape photos (padding moves MUSIQ-SPAQ and ARNIQA most); on an RTX 4060: #413 BioCLIP 2 bird gate AUROC 0.968 (crops), D1 detector fires on fewer no-bird frames than bird_detect_v1, student E2_s42 27.4 ms per photo; re-run on the 3070: identical results, detectors 2.4–4.0x faster, student 9.3 ms per photo. |
| [florence2-caption-shadow-2026-12-14](florence2-caption-shadow-2026-12-14.md) | E7 (#421), RTX 3070: Florence-2-base `<CAPTION>` mentions a bird on 61/63 bird images (BLIP-base 60) and 3/84 non-bird images (BLIP 8) at 198 ms against BLIP's 186; `<DETAILED_CAPTION>` names a type on 40/63 at 2× the cost. Promotion waits on the owner's spot-check of 42 named types. |
| [keyword-threshold-birds-2026-12-15](keyword-threshold-birds-2026-12-15.md) | E6 (#420), `birds` tag on 336 labelled frames (277 by the owner, 59 from one eagle shoot by an earlier audit): a per-tag cosine threshold on CLIP B/32 finds 78% of birds at 10% FP (held out by folder) against 75% at 7% for the production softmax rule; OpenCLIP L/14 with a calibrated softmax threshold reaches 91% at 9%, but still depends on the tag list. No production change. |
| [scoring-inputs-real-photos-2026-12-14](scoring-inputs-real-photos-2026-12-14.md) | Exp 2b (#570), RTX 3070: on 61 seeded real library photos (27 landscape, 29 portrait, 5 square; 26 NEF, 35 JPEG; 0 extreme-aspect), padding shifts MUSIQ-SPAQ and ARNIQA most and hits portraits harder than landscapes (MUSIQ-SPAQ portrait Spearman 0.570, mean +5.48; LIQE 0.879); rawpy NEF decode lowers every model's mean score (MUSIQ-SPAQ 0.641, mean −4.09), runs 2.26× slower (984.1 vs 467.5 ms median) and fails on 4/30 NEFs (`LibRawFileUnsupportedError`). |
| [models-together-8gb-2026-12-16](models-together-8gb-2026-12-16.md) | #416, RTX 3070: nine models in one process peak at 5.6 GB with PyTorch MUSIQ and 7.3 GB with TensorFlow MUSIQ; no out-of-memory failure in 51 runs. Alternating between all nine makes a photo about 16% slower; within a phase there is no measurable cost. No production change. |
| [timing-baseline-rtx3070-2026-12-16](timing-baseline-rtx3070-2026-12-16.md) | #416, RTX 3070: 200 NEFs, 3 runs. Full-size JPEG extraction 248 ms against 108 ms for the five scorers; a subject crop costs the same as a frame; BLIP 245 ms. No production change. |
| [backup-plan-rescore-2026-12-16](backup-plan-rescore-2026-12-16.md) | af-wipho: a library re-score would swap about 2,800 of 29,563 mirrored backup photos, mostly because the 5.1.0 scores are outdated. Until all three drives are updated, about 2,500 photos would be on no backup drive. |
| [stored-score-reproducibility-2026-12-16](stored-score-reproducibility-2026-12-16.md) | af-x5yty, RTX 4060: all 168 sampled 5.x score rows reproduce within 0.0053 on the pipeline's decode route. 19,637 older MobileNetV2 vectors used nearest-neighbour resizing and 231 portraits predate their thumbnail. |
| [torch-engine-parity-2026-12-07](torch-engine-parity-2026-12-07.md) | #904 T-2: pyiqa MUSIQ SPAQ/AVA against TF Hub on 1,170 photos. Spearman 0.989 / 0.993 passes the proposed gate; 2.8% of star ratings move one star, which fails the 1% gate, and re-anchoring does not fix it. Torch-only scoring stack: 1.9 GB RSS. MobileNetV2 keeps its space on torch (cosine 0.99999). Repeated on 2026-12-16 with the pipeline decode route: 2.4%, same verdict. |
| [onnx-engines-2026-12-06](onnx-engines-2026-12-06.md) | #904 T-4: TOPIQ, ARNIQA, LIQE and MobileNetV2 as ONNX on CPU, CUDA, DirectML and OpenVINO against production torch/TF on 200 photos. All four are equivalent where they load; ORT CUDA holds them in 1.3 GB RAM and 1.7 GB VRAM. TF Hub MUSIQ does not convert; pyiqa's MUSIQ port does. DirectML cannot run LIQE. |
| [memory-profile-2026-11-29](memory-profile-2026-11-29.md) | #904 T-1: host RAM and VRAM of every phase's models, step by step, plus a live trace of the import. TF MUSIQ holds most of the scoring RAM (7.5 GB against 1.85 GB for the torch scorers), and unloading frees almost nothing. |
| [memory-profile-2026-12-22](memory-profile-2026-12-22.md) | The same live trace on the torch-only stack with models released between phases: 1,009 images, peak RSS 6.9 GB against 9.7 GB, at least 4.7 GB of VM memory free against 1.1 GB, no OOM kill. Found and fixed 577 MB of CLIP left after culling. |

**See also:** [Main docs index](../INDEX.md) · [Plans & proposals](../planning/INDEX.md)
