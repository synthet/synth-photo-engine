---
type: Report
title: Which models fit together on an 8 GB GPU (2026-12-16)
description: "#416 on an RTX 3070 (8 GB): every phase's models fit, and so do all nine measured models in one process. With PyTorch MUSIQ they peak at 5.6 GB of card memory including the desktop; with TensorFlow MUSIQ at 7.3 GB, which leaves about 0.7 GB. 3 runs, no out-of-memory failure. Within a phase, sharing a process costs no measurable speed; alternating between all nine makes a photo about 16% slower."
resource: reports/models-together-8gb-2026-12-16.md
tags: [performance, vram, latency, scoring, research, report]
timestamp: 2026-12-17T02:00:00Z
okf_version: 0.2
---

# Which models fit together on an 8 GB GPU (2026-12-16)

For [#416](https://github.com/synthet/synth-photo-engine/issues/416), ticket `af-g0fhh`. It follows the [RTX 3070 timing baseline](timing-baseline-rtx3070-2026-12-16.md), which ran each model alone, and the [memory profile](memory-profile-2026-11-29.md) of 2026-11-29, which measured host RAM and card memory phase by phase on the RTX 4060 Laptop. Research only: no database was used and no production code changed.

## Findings

- **All nine measured models fit in one process.** With PyTorch MUSIQ the whole card peaks at 5.6 GB of 8, desktop included.
- **TensorFlow MUSIQ makes it tight.** The same set peaks at 7.3 GB and leaves about 0.7 GB, because TensorFlow keeps its own memory pool beside PyTorch's.
- **Each phase on its own needs 2.4–3.7 GB.** Switching scoring to PyTorch MUSIQ lowers its peak from 3.7 to 2.4 GB.
- **No out-of-memory failure** in the 51 runs of the memory test, or in the 65 of the later speed test.
- **Sharing a process has no measurable cost within a phase.** Alternating between all nine PyTorch models makes one photo about 16% slower overall, and MUSIQ and CLIP about 30% slower.

## Method

This describes the first run, which gave the memory and loading figures. The speed test was repeated later with five rounds; see [Speed](#speed).

- **Photos:** 50 of the timing baseline's 200 prepared JPEGs (every fourth one, so each of the four cameras gives 12 or 13). Scorers read the 512 px squares, the other models the 1024 px JPEGs.
- **Runs:** 17 model sets: 11 single models and 6 combinations. Each ran 3 times, in 3 full rounds, each time in a new process.
- **Order inside a run:** load the models one by one, warm up with 5 photos, then send each photo through every model in turn, with a CUDA sync before the clock stops.
- **Units:** 1 GB is 1,024 MiB, so the card has 8 GB or 8,192 MiB.
- **Whole-card memory** comes from the CUDA driver. It includes about 840 MiB for the desktop and idle containers, and about 250 MiB for this process's CUDA context. It was read after each photo, so a short spike inside one call can be missed.
- **Setup:** RTX 3070, `image-scoring-gpu-shell`, the same library versions as the timing baseline. PyTorch's cached blocks were not released between photos.

## Memory

MiB, for each combination. "Free" is what is left of 8,192 at the peak.

| Models loaded | Loaded: PyTorch allocated / reserved | Loaded: whole card | Peak: PyTorch allocated / reserved | Peak: TensorFlow | Peak: whole card | Free |
|---|---:|---:|---:|---:|---:|---:|
| Localization + species | 1,642 / 1,698 | 2,792 | 1,703 / 1,746 | – | **2,904** | 5,288 |
| Scoring, PyTorch MUSIQ | 1,056 / 1,082 | 2,176 | 1,186 / 1,318 | – | **2,452** | 5,740 |
| Scoring, TensorFlow MUSIQ | 842 / 898 | 1,992 | 972 / 1,108 | 977 | **3,772** | 4,420 |
| Keywords | 1,522 / 1,650 | 2,744 | 1,588 / 1,706 | – | **2,838** | 5,354 |
| All nine, PyTorch MUSIQ | 4,227 / 4,366 | 5,460 | 4,391 / 4,570 | – | **5,730** | 2,462 |
| All nine, TensorFlow MUSIQ | 4,008 / 4,206 | 5,300 | 4,172 / 4,400 | 977 | **7,467** | 725 |

Every figure was the same in all three runs, except the last row's whole-card peak, which ranged from 7,443 to 7,467 (the highest is shown). TensorFlow puts its weights on the card only at the first photo, so they are missing from the "Loaded" columns.

Each model alone, at its peak:

| Model | PyTorch allocated | PyTorch reserved | TensorFlow | Whole card |
|---|---:|---:|---:|---:|
| Bird detector v1 (YOLO-640) | 68 | 96 | – | 1,254 |
| BioCLIP 2 | 1,657 | 1,712 | – | 2,844 |
| LIQE | 658 | 770 | – | 1,902 |
| TOPIQ-NR | 304 | 338 | – | 1,472 |
| ARNIQA | 156 | 170 | – | 1,302 |
| MUSIQ SPAQ (PyTorch) | 220 | 272 | – | 1,404 |
| MUSIQ AVA (PyTorch) | 220 | 272 | – | 1,406 |
| MUSIQ SPAQ (TensorFlow) | – | – | 977 | 2,504 |
| MUSIQ AVA (TensorFlow) | – | – | 977 | 2,504 |
| CLIP ViT-B/32 | 589 | 634 | – | 1,766 |
| BLIP base | 1,011 | 1,078 | – | 2,210 |

## Speed

Measured again on 2026-12-17 (ticket `af-l8vev`), because the timings of the first run were too disturbed to use. PyTorch models only, 5 rounds, the same photos and script. The rules were written down before the run:

- **The figure:** the median of the five rounds, against the same median for the model alone.
- **When it counts as settled:** at least 4 of the 5 rounds lie within 10% of that median, both alone and in the combination. No round is dropped.

All 18 comparisons (nine models, each with its phase and with all nine) are settled by this rule. Median ms per photo:

| Model | Loaded with | Rounds 1 to 5 | Median | Change |
|---|---|---|---:|---:|
| Bird detector v1 (YOLO-640) | alone | 46.6 / 12.8 / 12.9 / 13.3 / 12.9 | 12.9 | |
| | localization + species | 12.8 / 13.9 / 12.7 / 16.1 / 13.6 | 13.6 | +6% |
| | all nine | 13.3 / 13.3 / 13.3 / 13.1 / 16.3 | 13.3 | +3% |
| BioCLIP 2 | alone | 30.0 / 30.1 / 29.6 / 29.9 / 29.8 | 29.9 | |
| | localization + species | 28.9 / 29.6 / 29.1 / 30.6 / 30.1 | 29.6 | -1% |
| | all nine | 28.9 / 29.0 / 29.0 / 29.0 / 34.3 | 29.0 | -3% |
| LIQE | alone | 20.7 / 20.1 / 20.1 / 20.3 / 19.9 | 20.1 | |
| | scoring | 19.1 / 19.1 / 19.1 / 19.1 / 19.2 | 19.1 | -5% |
| | all nine | 19.6 / 19.7 / 19.9 / 19.5 / 23.4 | 19.7 | -2% |
| TOPIQ-NR | alone | 19.2 / 25.6 / 20.0 / 20.6 / 22.1 | 20.6 | |
| | scoring | 21.5 / 21.3 / 21.2 / 20.9 / 20.7 | 21.2 | +3% |
| | all nine | 25.5 / 24.4 / 25.1 / 24.0 / 33.6 | 25.1 | +22% |
| ARNIQA | alone | 16.4 / 16.7 / 15.9 / 15.9 / 15.3 | 15.9 | |
| | scoring | 16.5 / 17.0 / 16.5 / 16.5 / 16.5 | 16.5 | +4% |
| | all nine | 16.2 / 16.6 / 16.6 / 16.6 / 23.2 | 16.6 | +4% |
| MUSIQ SPAQ (PyTorch) | alone | 19.6 / 19.9 / 19.4 / 20.2 / 19.9 | 19.9 | |
| | scoring | 20.2 / 20.1 / 19.8 / 20.0 / 20.1 | 20.1 | +1% |
| | all nine | 28.2 / 26.0 / 25.9 / 26.3 / 34.8 | 26.3 | +32% |
| MUSIQ AVA (PyTorch) | alone | 20.5 / 19.8 / 20.6 / 19.3 / 20.7 | 20.5 | |
| | scoring | 20.1 / 20.2 / 19.7 / 20.2 / 19.9 | 20.1 | -2% |
| | all nine | 27.6 / 25.9 / 26.2 / 26.4 / 35.3 | 26.4 | +28% |
| CLIP ViT-B/32 | alone | 15.3 / 16.7 / 16.4 / 16.4 / 16.8 | 16.4 | |
| | keywords | 16.1 / 16.1 / 16.0 / 15.6 / 18.3 | 16.1 | -2% |
| | all nine | 23.3 / 20.9 / 21.2 / 20.8 / 28.6 | 21.2 | +30% |
| BLIP base | alone | 194.3 / 191.1 / 223.3 / 207.7 / 211.5 | 207.7 | |
| | keywords | 199.1 / 194.0 / 205.4 / 225.1 / 222.8 | 205.4 | -1% |
| | all nine | 247.3 / 243.3 / 239.3 / 235.3 / 295.4 | 243.3 | +17% |

- **Within one phase, sharing a process costs nothing measurable.** Every model stays within 6% of its speed alone.
- **Alternating between all nine costs some models time:** 28–32% for PyTorch MUSIQ, 30% for CLIP, 22% for TOPIQ and 17% for BLIP. The others change by 4% or less. Added up, one photo through all nine takes 421 ms instead of 364, or 16% more.
- **The cause was not tested.** The run sends each photo through every model in turn, so it can't separate "many models are loaded" from "the models alternate". Memory is not the likely cause, with about 2.4 GB free.
- **The PC was not idle.** Its CPU load, this test included, had a median of 41% and reached 99%. The fifth round of the set of nine was 18–39% slower than that set's median for every model, and the rule allows one such round.

The first run's timings are in [`results.json`](models-together-8gb-2026-12-16/results.json) and are not used here. They include the TensorFlow MUSIQ sets, whose speed was not measured again.

## Loading

- **All nine with PyTorch MUSIQ:** 11–14 s. Scoring alone: 6–8 s.
- **Sets with TensorFlow MUSIQ:** 25–316 s. One TensorFlow model took between 8 and 224 s to load. Its files are read from a folder on the Windows drive, while the PyTorch weights are in a Docker volume. That may be the reason, but it was not tested.

## What this means

- Keeping several phases' models loaded is possible on 8 GB once MUSIQ runs on PyTorch. It would avoid reloading models between phases, which took 4–8 s per phase here in a new process, library imports included. Only single phases and all nine were measured, so any set of two phases is inferred to fit.
- With TensorFlow MUSIQ, don't keep every phase's models loaded. The live WebUI did not release models between phases when the [memory profile](memory-profile-2026-11-29.md) traced it, so this is a real risk there until MUSIQ runs on PyTorch.
- **Host RAM can be the tighter limit, and it was not measured here.** The memory profile found 7.5 GB of host RAM for TensorFlow MUSIQ alone, and that unloading models returns almost none of it.
- This report does not change the sequencing rule.

## Limits

- **Not included:** culling's MobileNetV2 and OpenCLIP L/14, the scene classifier, the keypoint model and batches larger than one photo. All of them need more memory.
- **One process only.** The WebUI and a GPU runner in separate processes each need their own CUDA context and cache.
- **An RTX 3070 with a light desktop.** A PC with more on its screen has less free memory. These combinations were not measured on the RTX 4060 Laptop.

## Reproduce

In `image-scoring-gpu-shell`, with no other GPU job. Run the timing baseline script first, because it prepares the photos:

```bash
python docs/reports/models-together-8gb-2026-12-16/models_together.py --work /tmp/gpu416 --out results.json
```

For the speed run, add `--repeats 5 --only yolo,bioclip,liqe,topiq_nr,arniqa,musiq-spaq,musiq-ava,clip,blip,localization+species,scoring_torch,keywords,all_torch`.

Script and every per-run figure: [`models-together-8gb-2026-12-16/`](models-together-8gb-2026-12-16/).
