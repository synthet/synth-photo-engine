---
type: Technical Reference
title: Configuration (config.json)
description: Runtime settings authority for image-scoring-pipeline — config.json, environment.json, secrets, and config.example.json.
resource: technical/CONFIG.md
tags: [config, reference]
timestamp: 2026-12-16T00:00:00Z
okf_version: 0.2
---

# Configuration (`config.json`)

Authority for runtime settings in **image-scoring-pipeline**. Implementation: [`modules/config.py`](../../modules/config.py).

## Files

| File | Git | Role |
|------|-----|------|
| `config.json` | Usually local / not committed | Base settings; **writes** from API, Gradio, MCP `set_config_value` |
| `environment.json` | Gitignored (see `environment.example.json`) | Machine overrides; **deep-merged on read** over `config.json` |
| `secrets.json` | Gitignored | API credentials per service (`get_secret()`); never merge into `load_config()` |
| `config.example.json` | Committed | Template for new installs |

**Read path:** `load_config()` = `config.json` merged with `environment.json` (override wins).

**Write path:** `save_config_value` / `save_config_section` update **`config.json` only** (not `environment.json`).

## Access API

```python
from modules.config import load_config, get_config_value, get_config_section

get_config_value("scoring.force_rescore_default", default=False)
get_config_section("clustering")
```

Dot notation walks nested dicts. After config changes that affect scoring composites, call `modules.score_normalization.reload_config()` (separate in-process cache).

## REST endpoints

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/config` | **Public flags** for React (`ConfigResponse`: `enable_culling`, `embedding_map_enabled`, `db_explorer_enabled`, `scoring_models`) |
| GET | `/api/config/full` | Full merged config (Settings / integrations); sensitive fields should be redacted by callers |
| POST | `/api/config/{section}` | Replace one section in `config.json` (whitelist: `scoring`, `processing`, `culling`, `ui`, `tagging`) |

Gradio Settings tab saves via `save_config_section` with **merge** into existing sections (preserves `scoring.models`, `fusion`, etc.).

## Secrets vs config

| Secret | Location |
|--------|----------|
| REST `X-API-Key` | `API_KEY` env, or `api.key` in config (prefer env) |
| DB write SQL gate | `database.query_token` in config — prefer moving to env/secrets for production |
| Cursor / Claude / geocoding keys | `secrets.json` via `get_secret(service_name)` |
| GPU runner token | `secrets.json` `{"gpu_runner": {"token": "..."}}`; the runner container reads the same value from `GPU_RUNNER_TOKEN` |

Do not commit real passwords or tokens in `config.json`.

## Cross-repo (gallery)

**image-scoring-gallery** reads the same sibling `config.json` when co-located. Postgres connection:

- Backend: `database.postgres.dbname`
- Gallery normalizer: accepts `postgres.database` as alias → maps to `database` field internally

Use **`dbname`** in backend docs and `config.example.json`.

## Sections (primary readers)

### `scoring`

Quality analysis defaults, model membership, fusion weights, per-model options.

| Key | Reader | Default if omitted |
|-----|--------|-------------------|
| `force_rescore_default` | UI / runners | `false` |
| `default_sort_by`, `default_sort_order` | UI | `score_general`, `desc` |
| `fusion` | `score_normalization.get_composite_weights()` | See `DEFAULT_COMPOSITE_WEIGHTS` in code |
| `models` | `engines/registry.py`, `GET /api/config` | All models enabled in code paths |
| `profile` | `engines/registry.py` — named model-set profile applied on top of `models` (switches listed models off for both production and shadow runs). Built-in: `default` (no change), `high_throughput` (skips `arniqa`: ~16% less model inference time measured on an RTX 4060 Laptop, less end to end — #494; composites renormalize over the remaining models). Unknown name → warning, no change. `GET /api/config` still reports raw `models`. | unset (= `default`) |
| `profiles` | `engines/registry.py` — `{name: {"disable": [model, ...]}}`; merged over the built-ins | Built-ins only |
| `musiq_engine` | `MultiModelMUSIQ` (`scripts/python/run_all_musiq_models.py`): `"pyiqa"` (default, also when the key is missing) runs pyiqa `musiq-spaq` / `musiq-ava` on torch (`modules/engines/musiq_pyiqa.py`), picks the GPU through torch (LIQE included) and never imports TensorFlow. `"tensorflow"` runs SPAQ and AVA from TF Hub; it needs TensorFlow and `kagglehub`, which the app image and requirements don't install. Same score scales, but about 3% of star ratings move by one star ([parity report](../reports/torch-engine-parity-2026-12-07.md)), so scores written with `"pyiqa"` carry `model_version` `5.2.0-pyiqa` instead of `5.2.0`. Switching engines does not re-score images that already have scores, so a library can hold scores from both engines. Most general scores differ slightly between them (0.007 on average), which can reorder close photos even when stars and labels match. Read when the scoring host is built, so a change needs a restart. The remote GPU runner reads its own config: update it together with the host, because two sides that both leave the key out are not detected as different. | `"pyiqa"` |
| `arniqa`, `qpt_v2`, `cursor`, `claude` | Respective scorer modules | Module defaults |

### `percentile_anchors`

Per-model `p02` / `p98` for composite rescaling (`score_normalization`).

### `technical_failures` (top-level)

Blur/focus detection during scoring (`modules/pipeline.py`). Subkeys: `enabled`, `use_classical_metrics`, `use_clip_iqa`, `use_pyiqa`, `fail_on_detector_error`, `version`.

### `processing`

Queue sizes and job behavior.

| Key | Reader |
|-----|--------|
| `prep_queue_size`, `scoring_queue_size`, `result_queue_size` | `engine.py`, clustering |
| `clustering_batch_size` | `clustering.py` |
| `mobilenet_engine` | `clustering.py`: `"torch"` (default, also when the key is missing) runs the culling MobileNetV2 on torch with the Keras ImageNet weights (`modules/engines/mobilenet_v2_torch.py`), no TensorFlow import; `"tensorflow"` runs the same weights in Keras and needs TensorFlow, which the app image and requirements don't install. Both write the same `mobilenet_v2_imagenet_gap` space. Read when the model first loads, so a change needs a restart. The remote GPU runner reads its own config. |
| `strict_job_completion_verify` | `db_legacy.py` |
| `post_run_data_quality_audit`, `post_run_audit_fail_job_on_issues` | Post-run audit |
| `job_action_log_retention_days` | `scripts/maintenance/cleanup_stale_logs.py` |

### `clustering`

Similarity clustering (culling phase stacks). **`default_threshold`** and **`default_time_gap`** are the canonical tuning knobs for `ClusteringEngine.cluster_images()`.

| Key | Reader |
|-----|--------|
| `stack_representative_strategy` | `clustering.py` (`score` \| `centroid` \| `balanced`) |
| `best_image_strategy` | **Deprecated** alias for `stack_representative_strategy` |
| `best_image_alpha` | Balanced representative blend |
| `heal_folder_cohesion_candidates`, `heal_cohesion_*` | `workflow_healing.py` |
| `force_rescan_default` | Clustering runner |

### `culling`

Session-based culling UI and selection pipeline. Duplicates **`default_threshold`** / **`default_time_gap`** for the legacy culling session import path (`modules/culling.py`). Gradio Settings writes the same values to **both** `clustering` and `culling` when saving stack tuning.

| Key | Reader |
|-----|--------|
| `enabled` | `GET /api/config` → `enable_culling` (React feature flag) |
| `sub_cluster_distance_threshold` | Legacy path in `selection.py` when `two_level.enabled=false` (default **0.05** in `config.example.json`); in-memory sub-clusters then 33/33 bands per sub-group |
| `two_level` | `selection.py` when `enabled=true` — best-M/N-cap for multi-image root stacks; **implicit JIT** level-2 embed for stacked images via `modules/culling_embeddings.py` when `level2.embedding_space` is a culling tower; unstacked bucket and singletons still use legacy 33/33 / neutral. See [two-level-culling.md](../features/planned/embeddings/two-level-culling.md) |
| `clip_quality.enabled` | `selection.py` — **default false**. When true, the CLIP B/32 prompt-quality score (`clip_quality_v0`) is JIT-computed for stacked images (`modules/clip_quality.py`) and blended into the within-stack ranking. See [CULLING_ANALYTICS.md](CULLING_ANALYTICS.md#clip-prompt-quality-signal). |
| `clip_quality.weight` | Blend weight (default **0.15**, clamped 0–1): `(1-w)·score_general + w·clip_quality_v0` for within-stack ranking. |
| `clip_quality.reject_below` | Optional float (default `null` = off). Frames with `clip_quality_v0` below this are downgraded to `reject` — conservative (never strips a stack's last pick). |
| `dedicated_rank.enabled` | `selection.py` — **default false**. When true, within-stack ranking uses `culling_rank` (weighted mean of percentile-rescaled `image_model_scores`) instead of `score_general`; images with no usable model rows fall back to `score_general`. `clip_quality` blending, MMR diversity and two-level allocation apply on top. See [model-selection findings](../reports/model-selection-findings-2026-10-02.md). |
| `tie_tolerance` | `selection.py`, `two_level_culling.py`, `clustering.py` (stack best, `score` strategy) — **default 0.0** (exact ordering). Rank values within this gap of a tier's top frame count as tied and are ordered by ISO → exposure → earliest capture → image ID instead of the microscopic score difference; stack best compares raw scores (not per-stack min-max). Calibrate with `scripts/analysis/model_selection_study.py tie-tolerance` (#508). |
| `dedicated_rank.weights` | Model → weight map (default `{"liqe": 0.55, "spaq": 0.30, "topiq": 0.15}`); renormalized over the models present per image. Non-positive/non-numeric weights are dropped. |
| `agent_review.*` | Agent-assisted cull review (`modules/agent_cull/`). See [agent-assisted cull review summary](../specs/agent-assisted-cull-review/summary.md). |
| `agent_review.agent.include_all_model_scores` | Attach full `image_model_scores` map to review packets (default **true**). |
| `agent_review.agent.flatten_model_scores` | Model names copied into packet `scores` for the prompt (default `["clip_quality_v0"]`). |
| `agent_review.agent.required_score_names` | Scores that must be present; missing names emit `score_warnings` on the packet. |
| `agent_review.agent.jit_clip_quality` | When true, compute missing `clip_quality_v0` before review (default **true**). |
| `agent_review.agent.require_vision_evidence` | When true, block `remove` unless response includes `vision_used=true` and `viewed_image_ids` (default **false**). |
| `analytics.*` | `culling_analytics/composite.py` |

### `tagging`

Keywords / captions / CLIP model id.

### `ui`

Gallery page size, export format, `last_selected_folder` (runtime).

### `database`

| Key | Reader |
|-----|--------|
| `engine` | `get_database_engine()`: `postgres`, `firebird` (legacy), `api` |
| `postgres.*` | `db_postgres.py` (`host`, `port`, `dbname`, `user`, `password`) |
| `write_legacy_keywords_column`, `write_legacy_image_embedding_column` | Dual-write toggles |
| `enable_api_db_query`, `api_db_query_max_rows`, `query_token` | `api_db.py` |
| `db_explorer_enabled` | React DB explorer |
| `audit_log_enabled`, `audit_log_tables` | `modules/audit.py` |
| `strict_phase_transitions`, `stale_running_threshold_seconds` | Phase / job hygiene |

### `embeddings`

Persistence flags, `culling_spaces` for bulk backfill CLI defaults, `model_versions` map. JIT level-2 generation during culling reads `culling.two_level.level2.embedding_space` directly (not `culling_spaces`). **`reuse_clip_image_for_keywords`** (default true): when the culling phase already persisted a `clip_vit_b32_image` vector (e.g. via `culling.clip_quality`), the keywords phase (`tagging.py`) reuses it instead of re-running the CLIP image forward pass. This needs `persist_clip_image` (default true) and a vector stored with the current version: `model_versions.clip_vit_b32_image` if set, otherwise `tagging.clip_model`. Any other vector is ignored and the photo is encoded again. When you change `tagging.clip_model`, change or remove the `model_versions` entry too: it hides the model change, and vectors from the old model would still be reused.

### `embedding_map`

UMAP/projection UI (`projections.py`). Default `max_points`: **15000**.

### `system`

| Key | Reader |
|-----|--------|
| `allowed_paths` | `webui.py`, `security._validate_file_path` (with legacy top-level fallback) |
| `log_dir` | `utils.py`, log views |
| `log_max_bytes`, `log_backup_count` | Log rotation when configured |

### `raw_conversion`

RAW/NEF preview pipeline (`preprocess_image`).

### `paths`

WSL/Windows host project roots for thumbnail path rebasing.

### `indexing` (often in `environment.json`)

| Key | Reader |
|-----|--------|
| `hash_mode` | `image_identity_hash.py`, indexing runner |
| `nikon_nef_only`, `excluded_paths` | `indexing_policy.py` |
| `photos_prune_*` | `photos_top_segment_prune.py` |

### `geocoding` (optional)

`enabled`, `provider`, `nominatim_base_url`, `user_agent`, `min_interval_seconds`, `http_timeout_seconds`.

### `pipeline`

`auto_resume_interrupted` — orchestrator resume policy.

### `auto_drive`

| Key | Default | Notes |
|-----|---------|--------|
| `server_loop_enabled` | `true` | Runs the server-side drive loop (`drive_tick` on idle). |
| `prioritize_new_folders` | `true` | When true, folders with `folders.created_at` within `new_folder_days` sort before older backlog (even across pipeline phases). |
| `new_folder_days` | `7` | Window for “newly imported” folder boost; aligned with MCP `get_newly_imported_folders`. |
| `bulk_phase_status` | `true` | Run planner (`plan_scope`) phase-status lookups as one bulk fetch per scope instead of per-image (kills the "Scanning folders…" N+1). Set `false` to restore the per-image path if the bulk fetch ever diverges. |

### `scene_route`

Scene route ahead of localization ([spec 05](../specs/pipeline-streamlining/05-scene-route.md), #412). Read by `modules/scene_route.py` (`scene_route_settings`) and `modules/localization_runner.py` (`SceneRouter`).

| Key | Default | Notes |
|-----|---------|--------|
| `enabled` | `false` | When true, the `localization` runner classifies each decoded rendition, saves the class to `image_scene_labels`, and runs only the detectors its scene routes to. Routes that skip the bird detector record a `disabled` run with `error_code = scene_route`, which `bird_species` region mode treats as full frame. |
| `backend` | `hf_clip_b32` | Zero-shot classifier: `hf_clip_b32`, `openclip_b32_laion`, `openclip_l14` or `siglip2_base`. The backend is part of the stored `scene_version`. |
| `run_thresholds` | `{}` | Per-label probability at or above which the routed detector runs, e.g. `{"wildlife_bird": 0.05}`, frozen from the benchmark. A routed label without a threshold always runs its detector (fail open). |

### `localization`

Shadow localization phase ([rollout](../architecture/pipeline/localization-rollout.md), stage 4). Read by `modules/localization.py`; the flags below by `modules/job_dispatcher.py` and `modules/localization_policy.py` (#527).

| Key | Default | Notes |
|-----|---------|--------|
| `enabled` | `false` | Registers and schedules the `localization` phase. |
| `new_images_only` | `true` | Folder-scoped localization work keeps only images indexed at or after the `localization_enablement` boundary and images whose source changed since their current run. Unchanged legacy images need an explicit image selection (selector submit) or the legacy import. The boundary is written the first time the app starts with the phase enabled. |
| `repair.enabled` | `false` | Bounded retry and the auto repair lane. Jobs the lane submits (`localization_lane: "auto"` in the payload) are limited to 3 `retryable_error` attempts per artifact identity (detector config hash + source hash), waiting 1 min after the first and 5 min after the second; `detector_unavailable` and `source_unavailable` runs never count (a `source_unavailable` run still waits out the same backoff). Explicit submits are not limited. When on (and `enabled` is on), the job dispatcher's idle path (`modules/localization_lane.py`) admits at most one lane job of up to 500 images at a time, only while no pipeline job is queued or running: new images (indexed after the `localization_enablement` boundary, metadata done) with no run yet, then retryable failures that are not cooling down or exhausted. A detector outage holds the lane 1 min, then 5 min after each later outage, admitting one-image canary jobs; the first clean canary resumes full batches, so no restart is needed (#706). The backlog (`new`, `retryable`, `cooling_down`, `exhausted`, `pending`) is logged per tick and kept out of auto-drive's outstanding counts; localization is never an auto-drive folder bucket. |
| `max_regions_per_class` | `10` | Regions persisted per class, ranked deterministically. |
| `detectors.bird.enabled` | `true` | When false, every image records a `disabled` run. |

### `bird_species`

BioCLIP 2 species phase. Read by `modules/bird_species.py`.

| Key | Default | Notes |
|-----|---------|--------|
| `use_regions` | `false` | Classify the localization region crop instead of running the embedded detector (stage 5, #444). |
| `min_confidence` | `0.5` | Abstention floor (#422) for jobs that do not pass `threshold`. Below it no `species:*` keyword is written and the image is recorded as `skipped` / `no_species_match`. Calibration: [report](../reports/bird-species-abstention-2026-10-08.md). |

### `gpu_runner`

Offloads a phase's model inference to the GPU runner container on another machine ([runbook](../guides/REMOTE_GPU_RUNNER.md)). Off unless `enabled` is true; phases configured as local keep their existing behavior. Remote phases use an ordered fallback chain: configured runner, same-machine HTTP runner, then embedded inference when `fallback.embedded` is enabled. Availability failures can advance to the next backend; config, authentication, API contract, and ambiguous submitted-request failures remain errors.

| Key | Default | Meaning |
|-----|---------|---------|
| `enabled` | `false` | Master switch. |
| `url` | `""` | Runner base URL, e.g. `http://gpu-pc:7870` (`https://` when the runner has a certificate). |
| `phases.<phase_code>` | `local` | `local` or `remote` for `scoring`, `keywords`, `culling`, `localization`, `bird_species`. |
| `request_timeout_seconds` | `600` | Read timeout per inference call. A timed-out call is not retried. |
| `timeouts.connect_seconds`, `timeouts.health_seconds` | `5`, `5` | Connection establishment and health probe read timeouts. |
| `timeouts.write_seconds`, `timeouts.pool_seconds` | `60`, `5` | Upload I/O and connection pool waits. Pool timeout also bounds embedded admission waits. |
| `timeouts.max_connections` | `4` | Maximum HTTP connections and keepalive connections per backend. |
| `retry.max_retries` | `3` | Maximum safe retries per HTTP operation (0–10). Submitted inference with an ambiguous result is never replayed. |
| `retry.base_delay_seconds`, `retry.max_delay_seconds` | `1`, `8` | Exponential retry delay ceiling, with full jitter. |
| `retry.budget_seconds` | `30` | Scheduling budget for safe retries, including waits already spent. Does not cancel admitted inference. Admission refusals honor Retry-After. |
| `fallback.enabled` | `true` | Allow availability failover for phases configured as remote. `false` restores strict remote-only behavior. |
| `fallback.local_url` | `http://127.0.0.1:7870` | Same-machine runner base URL. Use `host.docker.internal` from a Docker host application when the service publishes its port on the host. Empty string skips this backend; it uses the same bearer token. |
| `fallback.embedded` | `false` | Allow lazy embedded model inference in the host process after HTTP backends are unavailable. Loads models into the WebUI; requires local inference dependencies and model weights. Prefer a local runner container (`fallback.local_url`). |
| `fallback.cooldown_seconds`, `fallback.max_cooldown_seconds` | `30`, `300` | Initial and maximum exponential circuit cooldown ceilings, with jitter. One caller probes recovery; Retry-After can extend the minimum wait. |

The runner must load the same values for the sections each remote phase depends on: `scoring` (scoring), `tagging` (keywords), `bird_detection` (localization, bird_species). Copy this host's `config.json` to the runner.

Embedded execution shares the worker's inference code and retains models across runner URL/token changes. Restart the host after changing model settings once embedded models have loaded. Localization failover verifies identical detector weights and version before using an existing context. See the runbook for exact retry/fallback boundaries.

### Top-level misc

| Key | Notes |
|-----|--------|
| `debug` | Diagnostics summary only |
| `webui_host`, `webui_port` | Often in `environment.json` |
| `export_templates` | Saved export presets (runtime) |
| `rating_thresholds`, `label_thresholds` | Optional; code defaults in `score_normalization` |

## Deprecated / legacy keys

| Key | Replacement / note |
|-----|-------------------|
| `scoring_input_path`, `tagging_input_path`, `stacks_input_path`, `culling_input_path`, `selection_input_path` | **Deprecated** — Gradio-era defaults; runs use API `scope_paths`. Still validated as path warnings only. |
| `composite_weights` (top-level) | Use `scoring.fusion` |
| `clustering.best_image_strategy` | Use `stack_representative_strategy` |
| Top-level `allowed_paths` | Use `system.allowed_paths` (legacy fallback in security helper) |

## Writable surfaces

| Surface | Sections |
|---------|----------|
| `POST /api/config/{section}` | `scoring`, `processing`, `culling`, `ui`, `tagging` only |
| Gradio Settings | Same sections + `clustering` (merged save) |
| MCP `set_config_value` | Any dot path → `config.json` |
| Manual edit | Any key |

For `clustering`, `database`, `embeddings`, `system`: edit `config.json` or use MCP unless API whitelist is extended.

## Validation

`modules.config.validate_config()` — structural checks (queues, postgres fields when `engine=postgres`, indexing types). Does not validate fusion weights or culling thresholds. MCP `validate_config` adds optional DB ping.

## Related docs

- [WEIGHTED_SCORING_STRATEGY.md](WEIGHTED_SCORING_STRATEGY.md) — `scoring.fusion` / `scoring.models`
- [EMBEDDINGS.md](EMBEDDINGS.md) — embedding spaces and persistence
- [features/implemented/04-clustering-culling-stacks.md](../features/implemented/04-clustering-culling-stacks.md) — clustering tuning
- [environment.example.json](../../environment.example.json) — per-machine paths and indexing
