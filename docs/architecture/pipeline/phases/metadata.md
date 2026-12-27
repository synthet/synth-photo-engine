---
type: Technical Reference
title: Phase — Metadata
description: Inspection phase internals — UUID synchronisation, EXIF and XMP extraction, thumbnail generation, and the two divergent completeness definitions.
resource: architecture/pipeline/phases/metadata.md
tags: [pipeline, phases, metadata, exif, xmp, thumbnails]
timestamp: 2026-12-27T00:00:00Z
okf_version: 0.2
---

# Phase: `metadata`

**UI label:** Inspection · **Executor:** `MetadataRunner` (`modules/metadata_runner.py:17`) ·
**Version:** `METADATA_VERSION = "1.0.0"` · **Prerequisites:** `indexing` · **Optional:** no

Establishes a durable image identity in the file itself, pulls EXIF and XMP into the database,
and generates the thumbnails every later phase depends on.

## Sub-steps

```mermaid
flowchart TD
    A["start_batch"] --> B["Resolve scope: selector IDs, all-DB, folder, or single file"]
    B --> C["NEF policy filter"]
    C --> D["Empty scope but folder has images?"]
    D -->|yes| Z["fail_terminal: Error Empty Scope"]
    D -->|no| E["Per image"]
    E --> F["IPS done AND no asset gap?"]
    F -->|yes| G["record_skip: metadata_already_done"]
    F -->|no| H["IPS running"]
    H --> I["Local path exists?"]
    I -->|no| Y["IPS failed"]
    I --> J["Step 1: resolve or generate image UUID"]
    J --> K["Step 2: write UUID to embedded EXIF and XMP sidecar"]
    K --> L["Step 3: DB sync, XMP first then EXIF, then update_image_uuid"]
    L --> M["Step 4: thumbnail present or generate"]
    M -->|not written| X["IPS failed: thumbnail_generation_failed"]
    M --> N["Step 5: IPS done"]
```

### Scope resolution

Four modes (`modules/metadata_runner.py:466-518`): explicit selector IDs; empty path meaning the
whole database; a directory via `db.get_images_by_folder`, with a **recursive subfolder fallback**
through `db.list_folder_paths_under_scope`; or a single file lookup.

### The empty-scope guard

If the scope resolves to zero images but `db.get_image_count(folder_path)` is greater than zero,
the phase **hard-fails** with `"Error Empty Scope"` (`:529-552`) rather than quietly completing.

This is deliberate. Silently completing would mark the folder metadata-done while touching
nothing, and the rollup would then hide the gap permanently.

### Skip check

Skipped as `metadata_already_done` only when the IPS row says `done` **and**
`db.get_image_metadata_asset_gap_reason(image_id)` is falsy. If an asset gap exists — a missing
thumbnail, missing EXIF capture date — the image re-runs even though its status says done, and
the gap reason is logged.

### Step 1 — Image identity

Read `row.uuid`; if absent, extract EXIF and derive one via `db.generate_image_uuid()`.

### Step 2 — Physical metadata sync

Write the UUID **into the files**: `exif_extractor.ensure_image_unique_id` sets EXIF
`ImageUniqueID` through exiftool, and `xmp.write_image_unique_id` writes it to the sidecar. This
is what makes identity survive the database being rebuilt.

### Step 3 — Database sync, XMP first

Order matters and is explicit (`:262-268`):

1. `xmp.extract_and_upsert_xmp()`
2. `exif_extractor.extract_and_upsert_exif()`
3. `full_metadata.try_store_full_metadata()`, see [Complete EXIF and XMP](#complete-exif-and-xmp)
4. `db.update_image_uuid()`

XMP goes first because it carries user edits (rating, label, pick flag) that should win over
camera-written EXIF.

### Step 4 — Thumbnails

`thumbnails.get_thumb_path()`, generating via `generate_thumbnail()` when absent, then
`db.update_image_thumbnail_paths()`. Thumbnails are 512x512 maximum, stored under
`<root>/thumbnails`, with a WSL/Windows dual-path pair persisted.

**A thumbnail that cannot be written is a hard failure** — IPS `failed` with error
`thumbnail_generation_failed`. Scoring, culling and keywords all prefer thumbnails for inference,
so a missing one is not a cosmetic problem.

### Step 5 — Completion

IPS `done` plus a `record_after(action="processed")` snapshot. Progress broadcasts every 50 images.

## EXIF extraction

`modules/exif_extractor.py`. The exiftool binary is resolved once via `shutil.which`; if absent,
extraction returns `None` and the phase degrades rather than failing.

- Command shape: `exiftool -j -s -n -ee -<Tag>... <path>`. The `-n` flag forces numeric GPS.
- 24 tags mapped by `_EXIF_TAG_MAP` (`:53-78`).
- Lens fallback order: `LensModel`, `Lens`, `LensID`, `LensType`.
- `gps_position_source` is set to `"exif"` whenever any GPS field is present.
- Timeouts: `exif.exiftool_read_timeout_seconds` (default 30) and
  `exif.exiftool_write_timeout_seconds` (default 120), each clamped to 5-3600.
- Upserts **merge** with the existing row (`_merge_exif_for_upsert`), so a partial extraction
  never NULLs previously-populated columns.

## XMP handling

`modules/xmp.py`. Sidecar path from `get_xmp_path`. `read_xmp_full` (`:438-556`) reads
`xmp:Rating`, `xmp:Label`, `xmpDM:pick`, `xmp:BurstUUID`, `MicrosoftPhoto:StackId`,
`xmp:Title`/`Description`, `xmp:CreateDate` (falling back to `photoshop:DateCreated`),
`xmp:ModifyDate`, the `dc:subject` bag, `dc:title`/`dc:description` alt arrays, and the IPTC
accessibility fields.

`extract_and_upsert_xmp` returns `False` when no sidecar exists — non-fatal and expected for
untouched files.

Writers used by *later* phases live here too: `write_rating`, `write_label`,
`write_pick_reject_flag`, `write_burst_uuid`, `write_metadata_unified`.

## Complete EXIF and XMP

`modules/full_metadata.py` stores all tags of the photo and its sidecar as entries of `image_metadata_entries`
([DB_SCHEMA.md](../../../technical/DB_SCHEMA.md#custom-metadata-entries-af-1bg5x-revision-0051)) with source
`exiftool`: kind `exif` (everything in the file except XMP), and kind `xmp` with the name `embedded` or `sidecar`.

- One read-only call per photo: `exiftool -j -G1 -n -struct <photo> <sidecar>`. Tag names keep their group, such as
  `Nikon:ShutterCount`. Embedded images, other binary data, paths and file times are left out.
- A new read replaces the entries. The exiftool version and the time of the read are in `provenance`. When the sidecar
  is gone, its entry is deleted. When it is damaged, or the XMP inside the photo is, the last good entry stays and a
  warning is logged.
- The entries are a snapshot. `image_exif` and `image_xmp` stay the source for scoring, culling and the UIs.
- A failure is logged as a warning and never fails the photo.

Photos from before this step get their entries from a script that the operator starts. It only reads the photo files,
skips photos that are done, and waits while a pipeline job is queued or running:

```bash
scripts\batch\docker_gpu_run.bat scripts/backfill_full_metadata.py --dry-run
scripts\batch\docker_gpu_run.bat scripts/backfill_full_metadata.py --limit 200   # prints speed and size
scripts\batch\docker_gpu_run.bat scripts/backfill_full_metadata.py               # all; Ctrl+C stops it, a new start continues
```

`--folder` limits it to a folder and `--force` reads photos again. Photos that can't be read are logged, don't count
towards `--limit`, and are tried again in the next run. The script stops when 25 photos in a row fail and none of 30
random photos of the library can be read either, because then the drive or exiftool is missing.

## Completeness — two divergent definitions

> **This is a known trap.** The per-image and set-based predicates test different things on
> purpose, and the code carries an explicit warning not to merge them
> (`modules/db_legacy.py:10197-10199`).

| Level | Test |
|---|---|
| Per image (`is_image_metadata_complete`) | `rating` present and within 0-5, `label` non-NULL. Rating 0 and an empty label are valid — that is a fresh-from-camera file |
| Set-based (`get_phase_incomplete_sql`) | No thumbnails **and** no `image_exif` row **and** no `image_xmp` row |
| Asset gap (`get_image_metadata_asset_gap_reason`) | `missing_metadata_assets`, `missing_thumbnail`, `missing_exif_capture_date` |

The asset-gap check is what bridges them: it can re-open a `done` image whose thumbnail
subsequently vanished.

## Writes

| Target | Columns |
|---|---|
| `image_exif` | All 24 mapped EXIF columns |
| `image_xmp` | Rating, label, pick, burst UUID, stack id, dates, subjects, accessibility |
| `images` | `image_uuid`, `thumbnail_path`, `thumbnail_path_win` |
| `image_metadata_entries` | Complete EXIF and XMP, source `exiftool` |
| `image_phase_status` | phase `metadata` |
| Disk | Embedded EXIF `ImageUniqueID`, `.xmp` sidecar, thumbnail file |

## Failure and skip

| Situation | Outcome |
|---|---|
| Scope empty but folder non-empty | `fail_terminal("Error Empty Scope")` |
| Local path missing | IPS `failed`, error embeds both original and local path |
| Complete EXIF/XMP not stored | Warning in the log only |
| Thumbnail not written | IPS `failed`, error `thumbnail_generation_failed` |
| Any exception | `record_failure` plus IPS `failed` |
| Already done, no asset gap | `record_skip("metadata_already_done")` |
| User pause | In-flight rows to `not_started`, job `paused` |

## Config

| Key | Effect |
|---|---|
| `exif.exiftool_read_timeout_seconds` | Read timeout, clamped 5-3600 |
| `exif.exiftool_write_timeout_seconds` | Write timeout, clamped 5-3600 |
| `raw_conversion.exiftool_timeout_s` | RAW-specific exiftool timeout |

## Known gaps

- The two completeness definitions can disagree: an image with EXIF rows but a NULL rating is
  complete by the set-based predicate and incomplete by the per-image one. Which one applies
  depends on whether the caller is a scan or a single-row check.
- Without exiftool on `PATH` the phase silently produces no EXIF rather than failing, so a
  misconfigured container yields metadata-complete images with no EXIF at all.
- `_process_metadata_image_row` spans roughly 360 lines for about 120 lines of logic
  (`:70-432`) — an artefact of a bad reformat, harmless but hard to read.

## Rendition boundary

This phase does **not** own the pixels downstream inference sees, and the difference matters for
localization. `generate_thumbnail` resizes and, for RAW, merely *copies* the EXIF Orientation tag
(`modules/thumbnails.py:736-739`) rather than calling `bake_orientation` (`:400-417`) — so stored
thumbnail pixels are **not** display-oriented. Anything cropping from a thumbnail is cropping from
an unknown orientation.

Separately, `open_image_for_ml` (`:489-527`) decodes RAW through embedded preview → `rawpy` →
ImageMagick and returns a bare `Image`, with no report of which route ran. The routes differ in
size, colour and sometimes crop.

`modules/rendition.py` (rollout stage 3, #375) is where that identity lives: `DecodeRoute`,
`RenditionDescriptor` and `COORD_SPACE_DISPLAY`. Treat a rendition as a property of the *inference
run*, not of this phase's thumbnail output.

## Related

- [indexing.md](indexing.md) — the prerequisite phase
- [scoring.md](scoring.md) — the next phase
- [../../../technical/RAW_PROCESSING_GUIDE.md](../../../technical/RAW_PROCESSING_GUIDE.md) — RAW handling
- [../../../technical/NEF_IMPLEMENTATION_REVIEW.md](../../../technical/NEF_IMPLEMENTATION_REVIEW.md) — NEF pitfalls
