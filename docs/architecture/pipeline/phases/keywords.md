---
type: Technical Reference
title: Phase — Keywords
description: Tagging phase internals — CLIP keyword scoring, BLIP captioning, accessibility text, the normalized keyword schema, and the confidence vs relevance_weight distinction.
resource: architecture/pipeline/phases/keywords.md
tags: [pipeline, phases, keywords, tagging, clip, blip]
timestamp: 2026-10-16T00:00:00Z
okf_version: 0.2
---

# Phase: `keywords`

**UI label:** Tagging · **Executor:** `TaggingRunner` (`modules/tagging.py:461`) ·
**Version:** `TAGGER_VERSION = "1.0.0"` · **Prerequisites:** `scoring` · **Optional:** yes

Generates search keywords with CLIP, optional captions and titles with BLIP, and optional
accessibility text — then persists them to the normalized keyword schema and back to the files.

Sibling of `culling` under `scoring`: neither depends on the other.

## Sub-steps

```mermaid
flowchart TD
    A["start_batch: resolve caption and accessibility flags"] --> B["Load CLIP keyword model"]
    B -->|failure| Z["Job failed: Error loading model"]
    B --> C["Load BLIP if captions enabled"]
    C -->|failure| Z
    C --> D["Resolve scope: selector IDs, all-DB, or folder"]
    D --> E["NEF policy filter, then policy filter"]
    E --> F["Per image"]
    F --> G["IPS running"]
    G --> H["RAW? use thumbnail as inference path"]
    H --> I["Reuse persisted CLIP embedding if available"]
    I --> J["CLIP predict: keywords with scores"]
    J --> K["BLIP caption and shortened title, if enabled"]
    K --> L["Accessibility alt text, if enabled"]
    L --> M["Persist embeddings, keywords, title, description"]
    M --> N["Write XMP and embedded metadata"]
    N --> O{"Outcome"}
    O -->|keywords produced| P["IPS done"]
    O -->|caption only| Q["IPS skipped: caption_only_no_keywords"]
    O -->|nothing| R["IPS skipped: no tags produced"]
```

### Model load

Skipped entirely when a `tagging_engine` is injected. Otherwise:

- **CLIP** — `KeywordScorer.load_model()` loads `tagging.clip_model` (default
  `openai/clip-vit-base-patch32`) as `CLIPModel` plus `CLIPProcessor`, moved to CUDA when
  available. Failure fails the job.
- **BLIP** — `CaptionGenerator` loads `Salesforce/blip-image-captioning-base`, only when
  `generate_captions`. Failure fails the job.

Flags default from `tagging.captions_default` and `tagging.accessibility_default`.

### Scope

Selector IDs, an empty path meaning the whole database, or a folder with a recursive
`list_folder_paths_under_scope` fallback. Then the NEF policy filter and
`explain_phase_run_decision` with `force_run=overwrite`. Filtered-out images get a
`ReportCollector` skip with the policy reason.

`report_collector.set_scope_counts` is called **after** filtering, so reported scope reflects
real targets.

### Inference path

For RAW extensions the **thumbnail** is used rather than the RAW file — CLIP and BLIP cannot read
NEF directly, and the thumbnail is already colour-managed and orientation-baked.

### CLIP embedding reuse

`_reuse_clip_embedding` fetches the persisted `clip_vit_b32_image` 512-d vector, gated by
`embeddings.reuse_clip_image_for_keywords` and `embeddings.persist_clip_image`. The vector must have
been stored with the current model version (`embedding_spaces.clip_image_model_version`, which culling
uses too) and is validated against `CLIP_IMAGE_DIM`.

When a reusable vector exists, `_score_prompts_from_embedding` takes a fast path: L2-normalise the
stored image vector, encode **text only**, cosine, scale by `logit_scale.exp()`, softmax. A
dimension mismatch raises so the caller falls back to a full image forward pass.

The slow path runs full CLIP and recovers the raw cosine as `logits / logit_scale` — needed for
relevance weighting below.

### Keyword selection

Prompts are `f"a photo of {k}"` over `DEFAULT_KEYWORDS` (26 entries) or a caller-supplied list.
Keep everything with `prob >= threshold` (default 0.2), sort descending, cap at `top_k`
(default 5).

Any exception returns an **empty keyword list** rather than raising — the runner then records a
skip, not a failure.

### BLIP captioning

`processor(image)` then `model.generate(max_new_tokens=tagging.max_new_tokens, default 50)` then
`processor.decode(skip_special_tokens=True)`, capitalised. The title is
`textwrap.shorten(caption, width=50, placeholder="...")`. An optional extra vision-tower pass
produces the 768-d BLIP embedding. Failure returns an empty string.

## The normalized keyword schema

```sql
CREATE TABLE keywords_dim (
    keyword_id      SERIAL PRIMARY KEY,
    keyword_norm    VARCHAR(200) NOT NULL,
    keyword_display VARCHAR(200),
    created_at      TIMESTAMP
);
CREATE UNIQUE INDEX uq_keywords_dim_norm ON keywords_dim(keyword_norm);

CREATE TABLE image_keywords (
    image_id         INTEGER NOT NULL REFERENCES images(id)       ON DELETE CASCADE,
    keyword_id       INTEGER NOT NULL REFERENCES keywords_dim(keyword_id) ON DELETE CASCADE,
    source           VARCHAR(128) DEFAULT 'auto',
    confidence       DOUBLE PRECISION,
    relevance_weight DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    created_at       TIMESTAMP,
    PRIMARY KEY (image_id, keyword_id)
);
```

**Normalisation rule:** `keyword_norm = keyword.strip().lower()`; `keyword_display` preserves the
original casing.

`_sync_image_keywords` (`modules/db_legacy.py`) runs in one transaction. What it replaces
depends on `scope` (#586):

- **`scope=None`, a full keyword edit:** deletes every `image_keywords` row for the image, then
  inserts the given set.
- **`scope="keywords"`, used by this phase:** deletes only the rows this phase owns: non-species
  rows whose `source` is `auto`, `repair_legacy_keywords_junction`, `legacy_backfill` or
  `phase4a_remediation`. All four hold the same CLIP vocabulary. A re-run with a narrower tag set
  still removes old CLIP tags. These rows stay:
  - `species:*` rows and the `birds:species-exhausted` marker;
  - hand-entered (`electron_ui`) and `localization_selection` rows;
  - any other source.

  A tag that matches a kept row leaves that row's source and confidence alone. While a species
  label survives, `birds` stays too, so the image remains in species scope.
- **`scope="species"`, used by `bird_species`:** replaces only `species:*` rows and the marker. Every
  other row keeps its source and confidence.

Each write upserts `keywords_dim` and stores per-keyword `source`, `confidence` and
`relevance_weight`.

The legacy `images.keywords` CSV column is written only when
`database.write_legacy_keywords_column` is on.

### `confidence` vs `relevance_weight`

These are **not** interchangeable, and using the wrong one skews search ranking.

| Column | Meaning |
|---|---|
| `confidence` | The model's raw softmax probability. **Candidate-set dependent** — adding a keyword to the prompt list changes every other keyword's value |
| `relevance_weight` | Set-size independent, derived from the raw cosine: `sigmoid(cos / 0.18)`, clamped strictly inside `(0,1)` with `1e-6` margins |

`RELEVANCE_SIGMOID_TEMPERATURE = 0.18` (`modules/keyword_relevance.py:30`). Use
`relevance_weight` for ranking across images; `confidence` is only meaningful within one image's
prediction. Gated by `tagging.write_keyword_relevance` (default true).

## Completeness

| Level | Test |
|---|---|
| Per image | `is_image_keywords_complete` — `image_keywords` rows exist |
| Set-based | No `image_keywords` rows, plus the legacy column check when that column is present |

## Writes

| Target | Columns |
|---|---|
| `keywords_dim` | `keyword_norm`, `keyword_display` |
| `image_keywords` | `source`, `confidence`, `relevance_weight` |
| `images` | `keywords` (legacy, gated), `title`, `description` |
| `image_xmp` | `alt_text`, `extended_description` |
| `image_embeddings_512` | CLIP image vectors |
| `image_embeddings_768` | BLIP image vectors |
| `image_phase_status` | phase `keywords` |
| Disk | `.xmp` and the photo file: `dc:subject`, `dc:title`, `dc:description`; in the file also IPTC `Keywords` |

### Keywords of other authors on disk

A run replaces only the keywords it generated itself, in the sidecar and inside the photo file
(`_merge_generated`, `_merge_in_file` and `_in_file_keyword_edits` in `modules/xmp.py`):

- A keyword found only inside the file is copied to the sidecar. In the file, single keywords are added and
  removed with exiftool; the list is not rewritten.
- The sidecar's `Generated` marker lists the generated keywords, the ones the user or a full write removed, and under
  `in_file` the keywords each file type held after the app's last write. A RAW and a JPEG with the same name share a
  sidecar.
- The sidecar decides: a keyword that was in both and is then deleted from the sidecar is also removed from the
  file on the next run. This needs the `in_file` record, so a user's keyword comes back from the file if the photo was
  last written by a version without it. It also doesn't apply to keywords that the app itself dropped from the sidecar
  when it replaced the whole list.
- If the in-file keywords can't be read, nothing is written into the file. Examples are damaged XMP and keywords
  with control characters.
  If the sidecar can't be saved, only the keywords inside the file stay as they are. Both count as a failed embedded
  write. Damage that exiftool doesn't report can't be noticed.
- If a run writes metadata but finds no keywords, the earlier generated ones are removed from both places. A run
  that produces nothing at all writes nothing.

A keyword of unknown origin counts as the user's and stays, also if it differs from a generated one only in
capitals. That includes keywords that a version before the marker generated, entries in which older versions joined
all their keywords with commas, and everything inside the file if the sidecar and its marker are gone.

A marker without `in_file` doesn't say which file its keywords went into. On the first run after that, they count as
generated in the file that is processed first, also if the user wrote the same word there with the same capitals. In
the other file of a RAW and JPEG pair, they count as the user's and stay.

IPTC can't hold every keyword: it cuts them at 64 bytes, and without a declared UTF-8 character set it turns non-Latin
characters into question marks. So the app writes a keyword into IPTC only if it fits unchanged, with at most 64 bytes
in UTF-8. Other keywords go only to XMP and the sidecar. The app removes an IPTC entry only if the marker lists exactly
that text for this file. The consequences:

- Long or non-Latin keywords may be missing from IPTC.
- An altered copy that is already in the file, such as `?????`, stays there. It isn't copied to the sidecar as a
  keyword if its original is known, and the marker remembers it under `iptc_copies`. The app recognises copies that
  are cut, have question marks, or hold undeclared UTF-8, Windows-1250, Windows-1251 or Mac Roman text. An entry of
  only question marks is never copied.
- Any other entry counts as the user's keyword, as exiftool shows it. That includes copies in other undeclared
  character sets, and altered copies whose original isn't known.
- If the file already holds an altered copy of a keyword, the app doesn't add the keyword to IPTC as well.

If only the capitals of a keyword change in the sidecar, the photo file keeps the old spelling.

"Fix image metadata" is not a keyword run. If the database has keywords, it replaces the whole list with them in the
sidecar and, for a `.nef` or `.nrw`, inside the file. It doesn't read the character set, so into IPTC it writes only
keywords with Western European (cp1252) characters and at most 64 bytes. It updates the marker. Keywords it writes that
the marker doesn't list as generated count as the user's from then on.

## Failure and skip

Three distinct outcomes, and the two skips are easy to confuse:

| Outcome | IPS | `skip_reason` |
|---|---|---|
| Keywords produced | `done` | — |
| Caption produced but no keywords | `skipped` | `caption_only_no_keywords` |
| Neither produced | `skipped` | `no tags produced` |
| Exception | `failed` | error truncated to 1024 chars |

Both skips are **terminal**. `skipped` only reopens on an executor-version change — otherwise
data validation would see no keywords, re-queue the image, produce no keywords again, and loop
forever.

Model load failure or an unresolvable path fails the whole job. Pause reconciles in-flight rows to
`not_started`.

## Config

`tagging.clip_model` · `tagging.captions_default` · `tagging.accessibility_default` ·
`tagging.max_new_tokens` · `tagging.overwrite_default` · `tagging.write_keyword_relevance` ·
`tagging.keyword_cosine_floor` and `tagging.keyword_cosine_floors` (experimental, unset by default; a numeric
floor changes the tagger version, so it makes existing keyword results stale) ·
`embeddings.persist_clip_image` · `embeddings.persist_blip_image` ·
`embeddings.reuse_clip_image_for_keywords` · `embeddings.model_versions.*` ·
`database.write_legacy_keywords_column`

## Related utilities

`propagate_tags` (`modules/tagging.py:20-209`) copies keywords across embedding-similar untagged
images. It is an out-of-phase utility exposed at `POST /api/tagging/propagate` — it does not
participate in phase status.

## Known gaps

- A new keyword writer that calls `update_image_keywords_for_image` without a `scope` replaces
  **every** row for the image, species and hand-entered rows included. Phase writers should pass
  their scope (#586).
- A `caption_only_no_keywords` skip leaves the image with a caption and no keywords, and because
  skips are terminal it will never be retried at the current executor version — even if the
  keyword list is later widened.
- `modules/tagging.py` carries large blocks of doubled blank lines from a bad reformat.

## Related

- [scoring.md](scoring.md) — the prerequisite phase
- [bird-species.md](bird-species.md) — the downstream phase
- [../../../technical/KEYWORD_EXTRACTION_GUIDE.md](../../../technical/KEYWORD_EXTRACTION_GUIDE.md)
- [../../../technical/CLIP_ACCESSIBILITY_METADATA.md](../../../technical/CLIP_ACCESSIBILITY_METADATA.md)
- [../../../planning/database/PHASE4_KEYWORDS_HUB.md](../../../planning/database/PHASE4_KEYWORDS_HUB.md)
