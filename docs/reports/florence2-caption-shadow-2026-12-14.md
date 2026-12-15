---
type: Report
title: Florence-2-base caption shadow trial against BLIP-base on field_eye_v1 (2026-12-14)
description: "E7 (#421): on 147 field_eye_v1 renditions (63 with a bird), Florence-2-base <CAPTION> mentions a bird on 61 of 63 bird images against BLIP-base's 60, and on 3 of 84 non-bird images against BLIP's 8; it names a bird type on 7 bird images, <DETAILED_CAPTION> on 40 (word list fixed before the run). On the RTX 3070, <CAPTION> takes 198 ms per image against BLIP's 186; <DETAILED_CAPTION> takes 377. Promotion waits on the owner's spot-check of the 42 named types."
resource: reports/florence2-caption-shadow-2026-12-14.md
tags: [captions, florence-2, blip, birds, gpu, research, report]
timestamp: 2026-12-14T21:30:00Z
okf_version: 0.2
---

# Florence-2-base caption shadow trial against BLIP-base (2026-12-14)

Research only, for [#421](https://github.com/synthet/synth-photo-engine/issues/421). Nothing under `modules/`, config, `images.description` or XMP changes. Ticket `af-mfw3y`.

## Setup

- **Sample:** the `field_eye_v1` set (the Exp 3 input of [gpu-experiments-2026-12-14](gpu-experiments-2026-12-14.md)): 147 non-excluded JPEG renditions. An image counts as a bird image when its `subjects.jsonl` tags include `bird` (63); the other 84 are 27 verified negatives, 50 frames whose boxed subjects are other animals or objects, and 7 bird-kind frames with no boxed subject.
- **Captioners**, all fp32 on the RTX 3070 in `image-scoring-gpu-shell` (transformers 5.3.0):
  - `Salesforce/blip-image-captioning-base` with the production settings from `modules/tagging.py` (`num_beams=3`, `repetition_penalty=1.5`, `no_repeat_ngram_size=2`, `max_new_tokens=50`);
  - `florence-community/Florence-2-base` (MIT; the native transformers port, no remote code) with `<CAPTION>` and with `<DETAILED_CAPTION>`, `num_beams=3`.
- **Measures:** a caption *mentions a bird* when it contains `bird`/`birds` or a name from a fixed list of 120 bird types; it *names a type* when it contains one of those names. The list is in the script and its SHA-256 (`f7c55e17b4e5…`) is stored in the result, so it could not be tuned after the run. GPU time is per image, synchronised, after two warm-up images.
- **Run:** exit code 0; 147 of 147 images captioned by all three arms. Load time 12.8 s (BLIP) and 22.8 s (Florence-2); peak allocated VRAM 2,067 MiB with both models resident.

Script, result and table printer: [`florence2-caption-shadow-2026-12-14/`](florence2-caption-shadow-2026-12-14/) (`e7_caption_shadow.py`, `e7_results.json` with every caption, `e7_tables.py`). `python e7_tables.py e7_results.json` prints every table below.

## Results

| Captioner | Bird images mentioning a bird | Non-bird images mentioning a bird | Bird images naming a type | Mean words | GPU ms median / p95 |
|---|---|---|---|---|---|
| BLIP-base (production) | 60/63 | 8/84 | 2/63 | 8.95 | 185.93 / 229.53 |
| Florence-2-base `<CAPTION>` | 61/63 | 3/84 | 7/63 | 10.13 | 197.69 / 233.25 |
| Florence-2-base `<DETAILED_CAPTION>` | 61/63 | 3/84 | 40/63 | 27.42 | 376.76 / 606.54 |

The two bird images Florence-2 misses (`b0029`, `b0048`) are captioned "seagull", which the fixed list does not match (`gull` is matched only as a whole word). Counting it post hoc, both Florence-2 arms mention a bird on 63 of 63 bird images, and the type counts become 9 (`<CAPTION>`) and 42 (`<DETAILED_CAPTION>`). BLIP's three misses describe water, bare branches and wires.

**Non-bird mentions (post-hoc reading of the captions).** All three Florence-2 non-bird mentions are lexical: two captions describe a bird feeder (`b0105` a squirrel at it, `n0001`), and one describes construction cranes over a city (`n0016`). Of BLIP's eight, two are the same feeders and six call another animal a bird: a bumblebee, turtles (twice), a snake, a dragonfly, and an object on wood that Florence-2 describes as bamboo sticks.

**Cost.** On this host, `<CAPTION>` is 6% slower than BLIP at the median and `<DETAILED_CAPTION>` is 2.0× BLIP. The 2026-09 comparison measured Florence-2 `<CAPTION>` slightly faster than BLIP (136 against 148 ms) on a different host and sample, so "the same cost" holds within about 10%, not as a saving.

**Against 2026-09.** The September cohort (238 owner-labelled bird frames, [keywords-captions-species-comparison-2026-09-24](keywords-captions-species-comparison-2026-09-24.md) §2) gave type naming of 7% (BLIP), 28% (`<CAPTION>`) and 72% (`<DETAILED_CAPTION>`). Here it is 3%, 11% and 63% (14% and 67% with seagull). The ranking holds; the two samples differ, so the rates are not comparable one to one.

## Spot-check (for the owner)

The 42 bird images whose `<DETAILED_CAPTION>` names a type. Type names are unverified: generative captions can name the wrong species. Mark each as correct, wrong or vague (a correct family but not the species, such as "hawk" for a falcon).

| Image | Type named in the detailed caption | Owner: correct / wrong / vague |
|---|---|---|
| b0003 | dove | |
| b0005 | hawk | |
| b0006 | woodpecker | |
| b0009 | titmouse | |
| b0011 | waxwing | |
| b0014 | kestrel | |
| b0018 | cardinal | |
| b0019 | robin | |
| b0021 | wren | |
| b0024 | hummingbird | |
| b0025 | killdeer | |
| b0026 | woodpecker | |
| b0028 | wren | |
| b0029 | seagull (post-hoc) | |
| b0038 | heron | |
| b0043 | wren | |
| b0044 | swan | |
| b0046 | chickadee | |
| b0048 | seagull (post-hoc) | |
| b0051 | hawk | |
| b0056 | warbler | |
| b0057 | pigeon | |
| b0059 | chickadee | |
| b0060 | hawk | |
| b0062 | owl | |
| b0069 | duck | |
| b0071 | dove | |
| b0073 | duck, heron | |
| b0076 | hawk | |
| b0079 | cardinal | |
| b0080 | pigeon | |
| b0081 | dove | |
| b0083 | swan | |
| b0084 | thrush | |
| b0085 | woodpecker | |
| b0087 | spoonbill | |
| b0089 | pigeon | |
| b0094 | vulture | |
| b0095 | heron | |
| b0101 | hummingbird | |
| b0107 | cuckoo | |
| b0117 | owl | |

Image ids map to photos through the set's `manifest.jsonl`, which stays with the owner and is not in this repository.

## Recommendation

**Pending the owner's spot-check.** On presence, Florence-2-base `<CAPTION>` is at least as good as BLIP-base on this set, with fewer non-bird mentions (3 against 8, and its 3 are words like "bird feeder" rather than a misnamed animal), at about the same cost. Proposed, for the owner to accept or change:

- If the spot-check finds few wrong names, add Florence-2-base `<CAPTION>` as a config-selectable caption backend (#152), BLIP staying the default, and run it in shadow on a larger library sample before any switch.
- Keep `<DETAILED_CAPTION>` out of the pipeline for now: it costs 2× and its value is the species names, which stay BioCLIP's job until the spot-check says otherwise.
- If many names are wrong, keep BLIP and use Florence-2 only as a presence signal.

## Limits

- **Labels:** bird and non-bird come from `subjects.jsonl`, tagged by an assistant's visual triage of the labelled boxes (2026-11-03), not by the owner. The 7 bird-kind frames with no boxed subject count as non-bird; their Florence-2 captions describe berries, a street, framed pictures, people, a flower, two men and mushrooms.
- **Word list:** fixed before the run. It misses compound names such as "seagull" (reported post hoc above), and "crane" also matches machinery. Three ambiguous names (rail, swift, martin) were removed before the run.
- **Sample:** one small set of field renditions (long edge 1,620–2,048 px, median 2,048), not a library sample; 63 bird images give wide intervals.
- **Timing:** one host (RTX 3070, which also drives the desktop display), one pass per image, batch size 1, fp32.
