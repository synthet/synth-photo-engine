---
type: Report
title: Bird species prompt gate (classification plus common name)
description: Agent-judged gate of a taxonomy-plus-common-name BioCLIP 2 prompt on 5,764 stored bird crops. It failed two of five pre-written rules, so the common-name prompt stays.
resource: reports/bird-species-prompt-gate-2026-12-23.md
tags: [species, bioclip, prompts, validation]
timestamp: 2026-12-23T00:00:00Z
okf_version: 0.2
---

# Bird species prompt gate (classification plus common name)

**Result: failed. `bird_species` keeps the prompt `a photo of {name}, a bird species`.** No code, config, keyword or
embedding changed. Ticket `af-q9qu4`; related: #422, #413.

The candidate was `a photo of {classification} with common name {name}.`, for example `a photo of Animalia Chordata Aves
Passeriformes Cardinalidae Cardinalis cardinalis with common name Northern Cardinal.` A small pilot had favoured it
(114 against 111 of 123 birds). This larger test does not support a general switch.

## Method

- **Population:** all 5,764 stored `bioclip_2_crop` embeddings, rescored with softmax(100·cos) under each prompt: same model,
  same 379 names, strict floor > 0.5. Database access was read-only.
- **Parity:** the current prompt reproduced the species name on all 4,028 images whose only species tags are `bioclip_region`.
- **Classifications:** 378 of 379 names, from the TreeOfLife-200M name file (CC0 compilation). "American Thrush" has none and
  kept the current prompt.
- **Judged:** all 214 images whose outcome differs, from 101 bursts. Crops were re-cut from the stored region; their
  embeddings matched the stored ones (minimum cosine 0.986).
- **Judges:** two Claude models (Fable and Opus), blind to which prompt gave which name, each naming the bird first and then
  choosing A, B, NEITHER or UNSURE. Their logs show they opened only the judging sheets. An image is settled when both give
  the same answer other than UNSURE. These are **agent labels, not owner labels**.
- **Rules:** written before any image was fetched or judged. Each burst weighs 1, split over its settled images.

| Outcome change | Images |
|---|---:|
| Same label | 5,446 |
| Both abstain | 104 |
| Newly labelled | 106 (90 of them Yellow-rumped Warbler) |
| Newly abstaining | 67 |
| Changed species | 41 |

**Two cohorts.** Cohort V (the Stage 5 rule, 4,006 crops) holds no image that abstained under the current prompt, so it can show
lost and changed labels but no gained ones. Cohort P is the rest, where both directions can appear.

## Gate

Burst weight, with images in brackets.

| Rule | Current | Candidate | Verdict |
|---|---:|---:|---|
| G1 (P): right is no lower | 5.00 (5) | 13.33 (98) | pass |
| G2 (P): wrong is no higher | 11.06 (19) | 7.17 (9) | pass |
| G3 (P): G1 and G2 hold without Yellow-rumped Warbler | right 5.00 (5), wrong 10.83 (15) | right 4.33 (5), wrong 7.17 (9) | **fail** |
| G4: each name newly given in two or more bursts is mostly right | — | see below | **fail** |
| G5 (V, changed species): right is no lower | 2.50 (3) | 7.50 (8) | pass |

G4 fails on Chihuahuan Raven (right in 0 of 2 settled bursts), Snow Goose (0 of 2) and American Crow (0 of 1). Yellow-rumped
Warbler was right in 10 of 10. California Gull had no settled burst.

## What it shows

- **The gain is one species.** 93 of the candidate's 98 right images in cohort P are Yellow-rumped Warbler. The current prompt
  gives that name once in 5,764 images. The name file calls the same species "Myrtle warbler", which may be why the common name
  alone scores poorly; that is an inference, not a tested cause.
- **Elsewhere it trades errors.** In cohort V it dropped 18 wrong labels and corrected 8, but lost 10 right ones.
- **It favours unlikely look-alikes.** American Crow became Chihuahuan Raven, and Carolina Chickadee became Mountain Chickadee.
  A range-aware list (#422) targets this error; a prompt does not.

## Limits

- 55 of 214 images are unsettled. If all of them counted against the candidate, G2 and G5 would fail too.
- Both judges are Claude models and may share mistakes. G3 fails on judge 1's answers alone and passes on judge 2's.
- The warbler images come from 11 bursts with nearby image ids, so they may be only a few outings.
- An independent recomputation by a separate agent gave the same five verdicts.

## Follow-up

Any fix aimed at Yellow-rumped Warbler, such as an extra name for it, needs its own rules and images that were not used here.
Evidence (rules, key, verdicts, scores) is in the ignored `.agent/scratch/species-prompt-gate/`.
