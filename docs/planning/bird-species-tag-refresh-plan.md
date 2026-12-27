---
type: Plan
title: Bird species tag refresh plan
description: Finished plan that refreshed outdated bird species tags. 26,775 images were classified again and 5,915 got a new tag, after a dry run and a verified backup, with an exact undo.
resource: planning/bird-species-tag-refresh-plan.md
tags: [planning, species, bioclip, maintenance]
timestamp: 2026-12-27T00:00:00Z
okf_version: 0.2
status: done
---

# Bird species tag refresh plan

**Status: done on 2026-12-27.** 5,915 images have a new species tag. Ticket `af-6cpk3`, related to #422. The sections after
"Result" are the plan as written before the run.

## Result

The dry run classified all 26,775 images without a failure:

| Outcome | Images |
|---|---:|
| Tag would change | 6,008 |
| Tag stays the same | 16,436 |
| Classifier abstained, old tags kept | 2,552 |
| No bird box found, old tags kept | 1,779 |

**Judging.** The rules were fixed before any result was read. Two AI models judged 180 random bursts without seeing which tag was
new. They are not owner labels, and both models are from one family, so they can share mistakes. All three groups passed.
Counts are settled bursts:

| Group | Settled of 60 | New tag right | An old tag right | New tag wrong | An old tag wrong |
|---|---:|---:|---:|---:|---:|
| Classifier tags, selected region | 52 | 39 | 24 | 13 | 45 |
| No recorded author, selected region | 51 | 40 | 31 | 11 | 41 |
| Only a stored box | 44 | 37 | 29 | 7 | 36 |

**Applied.** The owner approved all three groups without hairy woodpecker (57 images) and mountain chickadee (36), because the judges
found these new tags wrong in every settled case. A full dump was restored into a separate test database, without the contents of
the three image vector tables. Apply and undo ran there on all 5,915 images. The live database followed: 500 images first, then
5,415 after the owner had looked at a sample. `verify` found 5,915 new and 93 old tags, and nothing in between. Checksums of all
other tags and all other image data did not change.

**Known limits**

- Some new tags are wrong. Without the two species left out, 141 settled random bursts remain. The new tag was wrong in 25 of them,
  and 12 images lost their only right tag.
- A changed image has one species tag, even when two species are visible.
- 4,331 images keep old tags that nobody has reviewed, because the classifier gave no answer.

## Why

Most stored `species:*` tags predate the bird crop, the 379-name list or the 0.5 confidence floor. In a random sample, 108 bird
images with a bird box had a species settled by two AI judges (not owner labels):

| | Stored tags | Current setup |
|---|---:|---:|
| Right species present | 85 (9 with a wrong one too) | 97 |
| Only wrong species | 19 | 5 |
| No species tag | 4 | 6 |

The sample leaves out images the judges could not settle, so expect smaller gains across the library.

## Scope

Counted read-only on 2026-12-23. 42,226 images have a species tag.

| Group | Images | Action |
|---|---:|---|
| `birds` keyword and a usable box or selection, tag not current | **26,775** (6,288 with several species) | refresh |
| Same, with a stored crop vector: the tag already equals the current result on all of them | 1,526 | skip |
| `bioclip_region` tags, all equal to the current result | 4,028 | skip |
| Detector found no bird | 6,575 | leave; the engine would remove these tags, and in the sample 12 such images had a right one |
| No `birds` keyword, with a box or selection | 3,083 | leave; the runner does not select them |
| Selected box below 0.005 of the frame, with the `birds` keyword | 239 | leave (#593) |

- All stored names are on the 379-name list. One tag was set in the gallery (`electron_ui`), and it is outside the refresh group.
- **Hand-made choices may be hidden.** 9,151 of the 26,775 have tags the classifier wrote (`bioclip`). The other 17,624 (`auto` 12,487,
  keyword repair 5,128, remediation 9) are stored with confidence 1.0 and no record of who chose them. Across all such tags, only 47
  images were written in a minute with five or fewer, so nearly all came from bulk jobs, but a bulk job can also copy an earlier
  hand-made choice. The results are therefore split by source, and `apply --source bioclip` can limit the refresh to classifier tags.
- No image in the group is managed by the localization authority, and all selections are fresh and allowed for species.

## What changes on an image

| Current result | Action |
|---|---|
| Names a species (over 0.5) | Replace all old species tags with that one |
| Abstains | **Keep the old tags** and list the image for review |
| Fails, or the file is missing | Change nothing and list the image |

Keeping tags on an abstention differs from the runner, which removes them on `overwrite`. In the sample, abstaining images had a
right tag as often as an only-wrong one (2 and 2), so removal has no shown benefit. Other keywords, ratings, picks, captions,
boxes, scores, stored vectors and phase status do not change: an image that already has a species counts as complete.

## Do not use the start endpoint

`POST /api/bird-species/start` also queues the earlier stages and passes `overwrite` in the shared job payload. Whether that would
redo keywords is **not confirmed**. It also removes tags on abstention. Use a dedicated script modelled on
`scripts/maintenance/refresh_region_species.py`, which itself accepts only its frozen Stage 5 images.

## Steps

1. **Build the script,** `scripts/maintenance/refresh_old_species_tags.py`, with tests. No production access.
2. **Check the host:** the live values of `bird_species.use_regions`, `embedded_detector` and `min_confidence` (not readable through the
   API), the 379-name list hash, the photo drive mounted, and dispatch stopped (the dry run creates no job, so the dispatcher
   cannot see that the GPU is busy). Then dry-run 200 images that are already current (`freeze --kind current --sample 200`):
   `report` must list nothing under `different`. The one tolerated case, fixed now: a stored tag at 0.52 or below that turns into an
   abstention. No tag may change to another species. This check covers selected regions only, not images with just a stored box.
3. **Dry run.** Freeze the image ids with their tags, box and selection. Classify them and save predictions and crop vectors to files.
   The database session is read-only. A missing original is listed, never replaced by its thumbnail.
4. **Judge a sample.** Before looking at any photo, write the pass rules and pick random changed images by burst. Two blind judges.
   Minimum rules, weighted by burst: more right and fewer wrong than the stored tags, and no species that is mostly wrong where it
   gains several bursts. A species that fails is left out with `apply --exclude-species`. Judge the 2,162 images that have a stored
   box but no selection as their own group: they take a different path, which may run the older detector again.
5. **Owner decision** on the dry-run table: counts, biggest species changes, sample result and the abstention list.
6. **Backup.** A full `Backup-Postgres.ps1` dump, restored into the test database to prove it. Copy it outside the rotating folder,
   which keeps only three dumps. Rehearse `apply` and `undo` there.
7. **Apply 500 images,** verify, and let the owner look. Then the rest in batches, with a log line per image.
   - It writes from the frozen predictions, so it needs no GPU. It requires the predictions file's SHA-256 from the approved report,
     because a dry run repeated later can add names nobody has reviewed.
   - It skips any image whose tags, box or selection changed since the dry run.
   - It stops at the first unexpected difference in anything but species tags.
8. **Verify and report:** counts before and after, skipped images, and the review list. Restart the web app, which caches folder lists.

Existing culling decisions do not change (9,846 images in the group are rejects), but the agent cull protects a species' only
image, so a later cull run can decide differently with new tags.

Do not bump `BIRD_SPECIES_RUNNER_VERSION`: it feeds the re-run decision and could queue other images.

## Undo

`undo` puts back each image's earlier species rows (name, source, confidence, weight and date) and the exact text of
`images.keywords` from the frozen list. It skips and lists images edited after the refresh. The localization change journal keeps
its extra entries. The full dump is the fallback, but restoring it would also discard
all other later work.

## Time

Three recent jobs stored crops at 1.1 to 6.4 seconds each, so the dry run may take roughly **8 to 48 hours** of GPU host time. It can
stop and resume. The 200-image check gives a real rate. `apply` should be much shorter; it has not been measured.

## Needs the owner's approval

- running the dry run on the GPU host;
- the backup and the first 500 writes;
- the remaining writes.
