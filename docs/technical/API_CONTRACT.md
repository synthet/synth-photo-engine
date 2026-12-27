---
type: Technical Reference
title: API Contract Summary
description: "REST contract for the Vexlum Scoring FastAPI backend: endpoints, request/response models and error codes."
resource: docs/technical/API_CONTRACT.md
tags: [api, rest, contract]
timestamp: 2026-12-27T00:00:00Z
okf_version: 0.2
---

# API Contract Summary

REST API for the Vexlum Scoring Scoring WebUI. Base path: `/api`.

Image detail responses (`GET /api/images/{id}` and UUID/hash lookups) include optional
`af_metadata` and `eye_keypoints` for preview overlays. AF uses cached camera metadata;
`crop_box` takes precedence over `box` in display-normalized coordinates. Eye points
come from the selected bird region while that selection is fresh (never a newer
unselected run) and its current detected keypoint run, filtered to visible left/right
eyes using `EYE_CONSUMER_MIN_CONF`. `eye_keypoints` contains `display_width`,
`display_height`, and `points` (`name`, normalized `x`/`y`, `confidence`). Missing
artifacts are null. Reading details never runs inference or modifies metadata.


## Overview

| Category | Endpoints |
|----------|-----------|
| **Scoring** | start, stop, status, fix-db, single, fix-image |
| **Tagging** | start, stop, status, single |
| **Clustering** | start, stop, status |
| **Data Queries** | images, images/{id}, folders, stacks, stacks/{id}/images, stats |
| **Pipeline** | submit |
| **Import** | register |
| **General** | status, health, schema |
| **Jobs** | recent, {job_id} |
| **Runs** | `/api/runs/*`, `/api/queue` (queue: [RUNS_QUEUE_AND_RESTART.md](RUNS_QUEUE_AND_RESTART.md); submit options / `run_mode`: [RUN_OPTIONS_MODE_MATRIX.md](RUN_OPTIONS_MODE_MATRIX.md)) |
| **Utilities** | raw-preview, similar, duplicates/find |

**Runs queue & restart:** [RUNS_QUEUE_AND_RESTART.md](RUNS_QUEUE_AND_RESTART.md) describes how `GET /api/queue` and `JobDispatcher` relate to `jobs` rows and recovery on WebUI startup.

`GET /api/runs/drive/status` also returns additive `localization_authority` diagnostics
for the default-off observational worker. The object reports availability/running
state and, when initialized, mode/revision, scan cursor/watermark, backlog age,
evaluation reasons, proposed actions, reservation conflicts, fenced publication
rejections and scan faults. Existing `state`, `outstanding` and `localization_lane`
fields retain their behavior. Clients may ignore the optional object. No authority
write endpoint is added; see [LOCALIZATION_AUTHORITY_SHADOW.md](LOCALIZATION_AUTHORITY_SHADOW.md).

**Delegated culling runs (#368):** Job list/detail responses expose nullable
`parent_job_id`; phase detail and `/api/runs/{id}/stages` expose nullable
`delegated_job_id`. Existing fields and status vocabulary remain compatible.
A waiting parent reads `status: running`, `runner_state: waiting_child`, with no
completion timestamp until its child finishes. Completed child stages stay completed
when a later stage fails. Parent pause/resume/cancel forwards to linked child work;
force-start and manual skip/retry of delegated parent stages return **409**. A fresh
run-level retry is independent of the failed chain; an in-place child retry reopens
its parent. Historical payload-only `parent_job_id` values are audit metadata.
If the child has already finished, conflicting parent cancel/resume requests return
**409**. A parent failed by its own post-run audit retains that outcome through
reconciliation and duplicate completion callbacks; use a fresh Retry for that run.

**Runs submit mode:** [RUN_OPTIONS_MODE_MATRIX.md](RUN_OPTIONS_MODE_MATRIX.md) documents the single canonical `run_mode` (`process_stale_or_missing`) for `POST /api/runs/submit`, JIT planner behavior, and removed legacy options.

**Localization repair diagnostics (#639):** `GET /api/runs/drive/status` adds
`localization_lane` alongside the existing `state` and `outstanding` fields.
It reports process-local lane state, including `outage_streak`, `last_job_id`,
`last_job_kind` (`localization` or `species`; under active authority the lane also
admits queued GPU species work as `bird_species` jobs after detection candidates),
cached `backlog`, `hold_reason`, `hold_until`, `hold_seconds_remaining`,
`restart_required` and `canary_pending`. Outage backoff is 60 s after the first
outage lane job and 300 s after each later one; it never parks until restart
(#706), so `restart_required` is always `false`. While `canary_pending` is true
the next admitted lane job carries a single image, and a clean canary resumes
full batches. Holds report their Unix-time deadline and remaining seconds;
expired holds have no hold reason. Reading diagnostics
does not advance or reset the lane, query candidates, or block core auto-drive.
The existing `get_drive_diagnostics` result includes the same status and a scoped
`detector_outage_hold` anomaly. Use the WebUI HTTP endpoint or its live MCP
context to inspect the running service; a separate stdio worker has its own
process-local state.

**Run/job manifest (`jobs.queue_payload`):** Parsed on `GET /api/runs/{id}` and related job endpoints. New enqueues include a structured **`reason`** object explaining why the run was queued:

| Field | Type | Description |
|-------|------|-------------|
| `source` | string | Enqueue origin: `manual_submit`, `auto_drive`, `workflow_healing`, `phase_followup`, `retry`, `force_run`, `legacy_api`, `maintenance`, `websocket`, `mcp`, `pipeline_submit`, … |
| `trigger` | string? | Audit channel (mirrors top-level `queue_payload.trigger`, e.g. `api`, `gradio`, `mcp`) |
| `tool_id` | string? | Stable UI/control id (mirrors `queue_payload.tool_id`) |
| `summary` | string | One-sentence human explanation |
| `criteria` | object? | Machine-readable context: `enqueued_phases`, `requested_phases`, `planner_reason_counts`, `auto_drive_bucket`, `run_mode`, `retried_from_run_id`, maintenance `action`, … |

Older jobs may omit `reason`; clients must tolerate absence. Implementation: `modules/run_manifest.py`.

---

## WebSocket Events

**Endpoint:** `ws://127.0.0.1:7860/ws/updates`

**Direction:** Server → client only (push). HTTP handles request-response via `apiService.ts`; no bidirectional WebSocket commands.

**Message format:**
```json
{
  "type": "<event_type>",
  "data": { ... }
}
```

| Event Type | Description |
|------------|-------------|
| `job_started` | Batch job started (scoring, tagging, clustering, fix_db) |
| `job_progress` | Job progress update (current, total) |
| `job_completed` | Job finished (status: completed/failed) |
| `image_updated` | Image record changed in DB |
| `folder_updated` | Folder metadata changed |
| `folder_deleted` | Folder removed |
| `stack_created` | New stack created |
| `stack_updated` | Stack metadata changed |
| `stack_deleted` | Stack removed |
| `stacks_cleared` | Stacks cleared (optionally scoped to folder) |
| `image_discovered` | New image found during scan |
| `folder_discovered` | New folder found during scan |
| `folder_scanned` | Folder scan completed |
| `image_scored` | Single image scored |

---

### Utilities

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/raw-preview` | Get RAW file preview (JPEG) |

**GET /api/raw-preview** — Use query param `path` (not `file_path`):
```
GET /api/raw-preview?path=<url-encoded-file-path>
```

### fix-db (no request body)

`POST /api/scoring/fix-db` takes **no request body**. It processes all incomplete records in the database. Do not send `input_path`.

---

## Standard Response Models

### ApiResponse (operation results)
```json
{
  "success": true,
  "message": "string",
  "data": { ... }  // optional
}
```

### StatusResponse (job status)
```json
{
  "is_running": true,
  "status_message": "string",
  "progress": { "current": 0, "total": 0 },
  "log": "string",
  "job_type": "scoring|tagging|clustering|fix_db|null"
}
```

### HealthResponse
```json
{
  "status": "healthy",
  "scoring_available": true,
  "tagging_available": true,
  "clustering_available": true
}
```

---

## Clustering Endpoints (New)

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/api/clustering/start` | Start clustering job |
| POST | `/api/clustering/stop` | Stop clustering job |
| GET | `/api/clustering/status` | Get clustering status |

### ClusteringStartRequest
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| input_path | string | No | Folder path; null = all unprocessed |
| threshold | float | No | Distance threshold (lower = stricter) |
| time_gap | int | No | Time gap (seconds) for burst grouping |
| force_rescan | bool | No | Re-cluster even if processed (default: false) |

---

## Data Query Endpoints (New)

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/images` | Paginated image query with filters |
| GET | `/api/images/{image_id}` | Single image details |
| GET | `/api/images/{image_id}/exif` | Cached EXIF row (`image_exif`), including `af_metadata` JSONB when MakerNote autofocus data is present |
| GET | `/api/images/by-uuid/{image_uuid}` | Single image details by `images.image_uuid` |
| GET | `/api/images/by-hash/{image_hash}` | Single image details by `images.image_hash` (optional `hash_version`) |

**Image detail optional fields** (additive; raw DB columns remain):
- `embeddings_present` — same map as paginated `GET /api/images`: one boolean per registered space in `modules/embedding_spaces.SPACE_DIMS` (for example `mobilenet_v2_imagenet_gap`, `clip_vit_b32_image`, `bioclip_2_image`, `bioclip_2_crop`, `blip_vit_b16_image`).
- `indexing_metadata` — parsed `images.metadata` when valid JSON (indexing fingerprints).
- `technical_failure_detection` — when technical failure detection has run: `version`, `technical_failure_score` (0–100), `primary_reject_reason`, nested `technical_failures` metrics. Table: `image_technical_failures`.
| GET | `/api/folders` | Folder listing |
| GET | `/api/folders/{folder_id}` | Single folder by id (path, live image_count) |
| GET | `/api/stacks` | Stacks with cover images |
| GET | `/api/stacks/{stack_id}/images` | Images in a stack (includes `sub_stack_id` when two-level culling ran) |
| GET | `/api/stacks/{stack_id}/substacks` | Sub-stacks for a root stack (two-level culling) |
| GET | `/api/substacks/{sub_stack_id}/images` | Images in a sub-stack |
| GET | `/api/stats` | Database statistics |
| GET | `/api/keywords/cloud` | Keyword tag cloud with usage counts (`kind=species\|general`) |

### GET /api/keywords/cloud — Query Parameters
| Param | Type | Default | Description |
|-------|------|---------|-------------|
| kind | string | "general" | `species` → only `species:*` tags (Birds page); `general` → all non-species keywords |
| limit | int | 200 | Max keywords (1–1000) |
| folder_path | string | — | Scope to images under this folder |

Response: `{ "keywords": [{ "keyword_norm", "keyword_display", "count" }], "kind": "general" }` — ordered by `count` desc. Always HTTP 200 (empty list on failure); `kind` is validated to `species`/`general` (else HTTP 400).

### GET /api/images — Query Parameters
| Param | Type | Default | Description |
|-------|------|---------|-------------|
| page | int | 1 | Page number |
| page_size | int | 50 | Items per page (1–500) |
| sort_by | string | "score" | score, date, name, rating, score_general, score_aesthetic, score_technical |
| order | string | "desc" | asc, desc |
| rating | string | — | Comma-separated (e.g. "3,4,5") |
| label | string | — | Comma-separated (e.g. "Green,Blue") |
| keyword | string | — | Substring match (or exact when `keyword_exact=true`) |
| keyword_exact | bool | false | Match `keyword` exactly on `keyword_norm` instead of substring (tag-cloud clicks) |
| min_score_general | float | 0 | 0–1 |
| min_score_aesthetic | float | 0 | 0–1 |
| min_score_technical | float | 0 | 0–1 |
| folder_path | string | — | Filter by folder |
| stack_id | int | — | Filter by stack |

### GET /api/images — Response
```json
{
  "images": [...],
  "total": 1234,
  "page": 1,
  "page_size": 50,
  "total_pages": 25
}
```

### Per-model scores (`model_scores`, `{name}_score`)

Image objects in both `GET /api/images` items and `GET /api/images/{id}` are
augmented from the `image_model_scores` table:

- **`model_scores`** — structured map of every scored model for the image,
  including shadow engines:
  ```json
  "model_scores": {
    "topiq":  { "normalized": 0.72, "raw_score": 0.72, "status": "success", "is_shadow": false },
    "claude": { "normalized": 0.82, "raw_score": 82.0, "status": "success", "is_shadow": true }
  }
  ```
- **`{name}_score`** — flat convenience field (e.g. `topiq_score`) added for
  **production** (non-shadow) models that do not already have a legacy
  `score_{name}` column. Value is `normalized` (falls back to `raw_score`).
  Shadow engines (`cursor`, `claude`) appear **only** in `model_scores`, never as
  a flat `{name}_score`.

Both fields are omitted when the image has no `image_model_scores` rows (e.g.
Firebird, or before the model has run). Backed by
`db.get_image_model_scores` / `db.get_batch_image_model_scores`.

> **Auxiliary `clip_quality_v0`.** The CLIP B/32 prompt-quality signal
> (`modules/clip_quality.py`) is stored in `image_model_scores` like any other
> model, so it auto-surfaces as `model_scores.clip_quality_v0` and the flat
> `clip_quality_v0_score` (0–1) with **no endpoint change**. It is an auxiliary
> culling tie-breaker, not a primary IQA score — see
> [CULLING_ANALYTICS.md](CULLING_ANALYTICS.md#clip-prompt-quality-signal).

### Bird-box compatibility reads

Image list/detail responses, their `/public/api` equivalents and UUID/hash detail
lookups use the shared `localization.read_normalized_first` flag (default `false`).
When enabled, `bird_bbox` projects the active production selection, including a
selected noncurrent run or nonzero-rank region. Without a selection, an imported
legacy payload is used when available; unselected native shadow outcomes leave
the legacy value unchanged. Lookup failures retain the existing legacy value.

The evidence endpoint `/api/images/{id}/evidence` applies the same authority to
`region_bbox` before building its region mask. Paginated image reads use one
normalized lookup per 500 distinct IDs. Disabling the flag performs no normalized
lookups and preserves existing response values and absent fields.

This compatibility path does not activate the flag or complete Stage 8. Gallery
SQL consumer migration, historical disagreement review, rollback observation and
a delivered compatibility release remain separate rollout requirements.

### Image identity: `image_hash`, `hash_version`, and `image_uuid` (developer reference)

These fields serve different purposes. Do not substitute one for another when integrating.

| Mechanism | Purpose |
|-----------|---------|
| `image_hash` + `hash_version` | **Byte/payload identity** for deduplication, `GET .../by-hash/{hash}`, delete blocklists keyed by hash, clustering feature cache keys. Version distinguishes algorithms (see below). |
| `image_uuid` | **Logical identity** from EXIF / `ImageUniqueID` or a deterministic metadata fingerprint (`generate_image_uuid`); used for merge-on-import. May be absent or unstable until metadata exists — do not rely on it for indexing-time dedupe before metadata is populated. |

**`hash_version` (integer, column `images.hash_version`):**

| Value | Meaning |
|-------|---------|
| `1` | SHA-256 of the **entire file** (same semantics as legacy `compute_file_hash`). |
| `2` | SHA-256 of the **largest** embedded **preview JPEG** bytes found for TIFF-based RAW when `indexing.hash_mode` is `content_preview` and at least one candidate ≥ 64 bytes is found; see `modules/image_identity_hash.py`. |

**Version `2` discovery (Nikon-oriented, container-agnostic fallback):** candidates are merged from (in this logical order for non-`.nrw` files) **(A)** JPEG-compressed TIFF strips from every qualifying `tifffile` page, **(B)** Nikon NEF/NRW MakerNote tag `0x0011` → preview IFD → `0x0201` / `0x0202` (JPEG offset/length) with bounds checks, **(C)** the largest in-file `FFD8`…`FFD9` segment (mmap scan). The digest is **SHA-256 of the longest** JPEG blob among those candidates. For **`.nrw`**, **(C)** runs before **(A)** to avoid noisy `tifffile` failures on non-classic layouts; the **largest** blob is still chosen across **(A) ∪ (B) ∪ (C)**. HEIF-in-NEF and similar formats are out of scope for version `2` unless a new `hash_version` is introduced.

**Config:** `indexing.hash_mode` — `full_file` (always version `1`) or `content_preview` (prefer embedded JPEG for RAW; fallback to full-file `1` when no preview is found).

**Backward compatibility:** `GET /api/images/by-hash/{image_hash}` without query parameters matches on `image_hash` only (first matching row in edge cases). Clients that need a specific algorithm should pass **`hash_version`** as a query parameter (same on `/public/api/images/by-hash/...` and `/api/db/images/by-hash/...`).

**Uniqueness:** The application expects at most one `images` row per `(image_hash, hash_version)` when `image_hash` is not null. A partial unique index may enforce this in PostgreSQL (see migrations); if upgrading fails due to duplicate pairs, deduplicate rows before re-running migrations.

**Decisions (implementation):** `hash_version` is stored as a **small integer**, not a string enum. Default indexing behavior uses **`content_preview`** unless `indexing.hash_mode` is set to `full_file` (legacy byte-for-byte parity). Schema evolution uses Alembic (`hash_version` column) plus optional `scripts/python/backfill_hashes.py`; per-folder reindex is an operational choice.

### GET /api/folders — Response
```json
{
  "folders": [...],
  "count": 42
}
```

### GET /api/folders/{folder_id} — Response
```json
{
  "id": 12,
  "path": "/photos/2024/January",
  "parent_id": 3,
  "is_fully_scored": false,
  "image_count": 128,
  "created_at": "2024-01-15T10:00:00"
}
```
Returns **404** when the folder id does not exist. `image_count` is computed live from `images.folder_id`.

### GET /api/stacks — Query Parameters
| Param | Type | Default | Description |
|-------|------|---------|-------------|
| folder_path | string | — | Filter by folder |
| sort_by | string | "score_general" | Sort field |
| order | string | "desc" | asc, desc |

### GET /api/stacks — Response
```json
{
  "stacks": [...],
  "count": 15
}
```

### GET /api/stacks/{stack_id}/images — Response
```json
{
  "images": [...],
  "count": 8,
  "stack_id": 42
}
```

Each image object may include `sub_stack_id` (integer or null) when two-level culling has assigned leaf sub-stacks.

### GET /api/stacks/{stack_id}/substacks — Response
```json
{
  "substacks": [
    {
      "id": 101,
      "stack_id": 42,
      "name": "substack_42_1",
      "best_image_id": 1001,
      "level1_space": "mobilenet_v2_imagenet_gap",
      "level2_visual_space": "mobilenet_v2_imagenet_gap",
      "level2_semantic_space": "clip_vit_b32_image",
      "policy_version": "2.0",
      "image_count": 5
    }
  ],
  "count": 3,
  "stack_id": 42
}
```

### GET /api/substacks/{sub_stack_id}/images — Response
Same shape as stack images; `sub_stack_id` in the envelope instead of `stack_id`.

### GET /api/stats — Response (DatabaseStats)

| Field | Type | Description |
|-------|------|-------------|
| total_images | int | Total image count |
| by_rating | Record<string, number> | Counts by rating (1–5) |
| by_label | Record<string, number> | Counts by label (Red, Yellow, Green, etc.) |
| score_distribution | Record<string, number> | Buckets (e.g. "0.0-0.2", "0.2-0.4") |
| average_scores | object | general, technical, aesthetic, spaq, koniq, liqe |
| total_folders | int | Folder count |
| total_stacks | int | Stack count |
| jobs_by_status | Record<string, number> | Counts by job status |
| images_today | int | Images created today |
| error | string? | Present only when an exception occurred |

**Note:** Does not include `scored_images` or `tagged_images`.

### GET /api/analytics/culling — Culling analytics (library / folder)

PostgreSQL only. Optional query: `folder_path`, `folder_id`, `per_stack_limit`, `per_stack_offset`.

Response includes: `scope`, `generated_at`, `stack_size`, `flags` (`images.pick_status`), `scores`, `exposure`, `labels`, `gps`, `keywords`, `embeddings`, `composite`, `warnings`.

See [CULLING_ANALYTICS.md](CULLING_ANALYTICS.md).

### GET /api/analytics/culling/sessions/{session_id}

Session-scoped flags from `culling_picks` plus `session_counters` from `get_session_stats`.

### GET /api/analytics/stacks/{stack_id}

Per-stack drill-down: scores, exposure, labels, GPS, keywords, embeddings, `composite`, `warnings`.

### Score analytics endpoints

PostgreSQL only (501 otherwise; 422 for invalid parameters). Every endpoint except `keywords` accepts an optional `keyword` (exact `keywords_dim.keyword_norm`, case-insensitive) to restrict to that layer. All six accept `include_legacy` (default `false`): legacy `koniq` / `paq2piq` and research `refcull_*` dimensions are omitted unless it is `true`. Results are cached per DB fingerprint. Feature page: [11-score-analytics-and-model-suitability.md](../features/implemented/11-score-analytics-and-model-suitability.md).

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/analytics/scores/matrix` | Column-oriented image × dimension matrix (`image_ids`, `keys`, `meta`, `series`; `COALESCE(normalized, raw_score)` rounded to 3 dp). Gzip + `ETag`; `If-None-Match` → 304. |
| GET | `/api/analytics/scores/stats` | Per-dimension descriptives + 50-bin histogram; pairwise Pearson / Spearman with p and n. |
| GET | `/api/analytics/scores/regression` | OLS of `target` (default `general`) on comma-separated `predictors` (default: non-shadow models) with VIF, CV R², residuals, recommendations. |
| GET | `/api/analytics/scores/stacks` | Within-stack culling signals per dimension (`min_size`, default 2) and within-stack Spearman agreement. |
| GET | `/api/analytics/scores/keywords` | Top `limit` keywords (≥ `min_images`) with per-dimension shift vs the rest of the library (Cohen's d, rank shift). |
| GET | `/api/analytics/scores/suitability` | Global (Nₐ) vs intra-cluster (Nᵦ) suitability report with manifest, data dictionary and label provenance. Query: `culling_labels` (`auto`\|`manual`\|`unverified`\|`all`), `trust_xmp_ratings`, `min_size`, `bootstrap`. |

---


| Method | Path | Purpose |
|--------|------|---------|
| POST | `/api/import/register` | Register images from folder (no scoring) |

### ImportRegisterRequest
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| folder_path | string | Yes | Folder path (Windows or WSL) |

Used by Electron when the backend is available. Path conversion applies per backend platform (see Design Notes).

---

## Custom Metadata Entries

LLM output, experimental model output, vectors of any size, notes, descriptions and EXIF/XMP dumps of a photo.
Table and rules: [DB_SCHEMA.md](DB_SCHEMA.md#custom-metadata-entries-af-1bg5x-revision-0051). PostgreSQL only.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/images/{image_id}/metadata` | Entries of one image. Query: `kind`, `source`, `include_data` |
| PUT | `/api/images/{image_id}/metadata` | Create or replace the entry with this kind, source, name and version. A note without a name gets a unique one |
| GET | `/api/metadata` | Search all images, newest first. Query: `kind`, `source`, `name`, `version`, `text`, `contains` (a JSON object), `include_data`, `limit` (≤ 200), `offset` |
| GET | `/api/metadata/summary` | Which kinds, sources and versions exist, with counts |
| POST | `/api/metadata/batch` | Create or replace up to 500 entries, all or nothing. Refuses `source: user` |
| POST | `/api/metadata/similar` | Nearest vectors within one kind, source, name and version, by `entry_id` or `embedding` |
| GET | `/api/metadata/{entry_id}` | One entry with its JSON; `include_embedding` adds the vector |
| PATCH | `/api/metadata/{entry_id}` | Change `content`, `data` or `provenance`; JSON is replaced, not merged |
| DELETE | `/api/metadata/{entry_id}` | Delete one entry; optional `expected_updated_at` |

- **Edits don't overwrite each other.** Send the entry's last read `updated_at` as `expected_updated_at`. If it changed
  since, the answer is 409. Replacing or changing an entry with `source: user` without it is also 409.
- Lists leave out `data` and `provenance` unless `include_data` is set (`has_data` says whether there is any), and
  show a vector only as `embedding_dim`. A search shortens `content` to 1,000 characters.
- Limits: `content` 100,000 characters, `data` and `provenance` 1 MB and 64 levels of nesting each, 16,000 dimensions. Invalid input is 422, a
  search that takes over 30 seconds is 503.
- Not on `/public/api`: entries can hold private notes, positions and serial numbers. Show `content` as plain text.

---

## Pipeline Endpoint (New)

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/api/pipeline/submit` | Submit to folder/file pipeline execution |
| POST | `/api/pipeline/phase/skip` | Mark a folder phase as skipped |
| POST | `/api/pipeline/phase/retry` | Retry a supported skipped phase |
| POST | `/api/pipeline/phase/backfill-index-meta` | Repair missing indexing/metadata status |

### PipelineSubmitRequest
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| input_path | string | Yes | File or directory path |
| operations | string[] | No | `indexing`, `metadata`, `score`, `tag`, `cluster` in execution order |
| skip_existing | bool | No | Skip images with results (default: true) |
| custom_keywords | string[] | No | For tagging |
| generate_captions | bool | No | For tagging (default: false) |
| clustering_threshold | float | No | For clustering |
| clustering_time_gap | int | No | Burst grouping gap for clustering |
| clustering_force_rescan | bool | No | Force clustering rerun |

### Pipeline Submit Behavior
- Starts the **first** operation immediately.
- For folder requests, `indexing`, `metadata`, and `score` all enqueue the scoring runner with derived `target_phases`.
- Returns `remaining_operations` in `data` for the client to chain.
- Returns `queue_position` and persisted `phase_plan` rows for folder requests.
- Electron app chains by polling status and re-submitting with the next operation.
- Single files: only `score` and `tag` supported; `cluster` requires a folder.

### Pipeline Submit Response (success)
```json
{
  "success": true,
  "message": "Pipeline queued: indexing",
  "data": {
    "job_id": 123,
    "input_path": "D:/Photos/2024",
    "current_operation": "indexing",
    "queue_position": 1,
    "phase_plan": [
      { "phase_order": 0, "phase_code": "indexing", "state": "running" },
      { "phase_order": 1, "phase_code": "metadata", "state": "pending" }
    ],
    "remaining_operations": ["metadata", "score", "tag", "cluster"]
  }
}
```

### PipelinePhaseControlRequest
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| input_path | string | Yes | Folder path |
| phase_code | string | Yes | Supported retry phases: `scoring`, `keywords`, `culling` |
| reason | string | No | Skip reason |
| actor | string | No | Caller identifier |

### PipelineBackfillRequest
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| input_path | string | Yes | Folder path to repair |

---

## GET /api/status — Extended

Now includes `clustering` runner state:

```json
{
  "scoring": { "available": true, "is_running": false, ... },
  "tagging": { "available": true, "is_running": false, ... },
  "clustering": { "available": true, "is_running": false, ... }
}
```

---

## Error Codes

| Code | Meaning |
|------|---------|
| 200 | Success |
| 400 | Bad Request (invalid path, invalid operations, etc.) |
| 404 | Not Found (image, job, etc.) |
| 409 | Conflict (the entry was changed since it was read, or exists already) |
| 422 | Invalid field or value |
| 500 | Internal Server Error |
| 503 | Service Unavailable (runner not initialized) |

---

## Design Notes

- **Data query endpoints** delegate to existing `db.py` functions; no new DB code.
- **Stats endpoint** reuses `get_database_stats()` from the MCP server module.
- All endpoints follow existing patterns: Pydantic models, `ApiResponse` wrapper, rate limiting, path validation.
- **Path conversion:** When the backend runs on Linux (WSL), Windows paths are converted to WSL via `utils.convert_path_to_wsl`. When the backend runs natively on Windows, paths are kept as-is.
