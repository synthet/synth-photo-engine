---
type: Report
title: Which models fit together on an 8 GB GPU (2026-12-16)
description: "#416 on an RTX 3070 (8 GB): every phase's models fit, and so do all nine measured models in one process. With PyTorch MUSIQ they peak at 5.6 GB of card memory including the desktop; with TensorFlow MUSIQ at 7.3 GB, which leaves about 0.7 GB. 3 runs, no out-of-memory failure. The timings were disturbed, so the cost in speed is not settled."
resource: reports/models-together-8gb-2026-12-16.md
tags: [performance, vram, latency, scoring, research, report]
timestamp: 2026-12-17T01:00:00Z
okf_version: 0.2
---

# Which models fit together on an 8 GB GPU (2026-12-16)

For [#416](https://github.com/synthet/synth-photo-engine/issues/416), ticket `af-g0fhh`. It follows the [RTX 3070 timing baseline](timing-baseline-rtx3070-2026-12-16.md), which ran each model alone, and the [memory profile](memory-profile-2026-11-29.md) of 2026-11-29, which measured host RAM and card memory phase by phase on the RTX 4060 Laptop. Research only: no database was used and no production code changed.

## Findings

- **All nine measured models fit in one process.** With PyTorch MUSIQ the whole card peaks at 5.6 GB of 8, desktop included.
- **TensorFlow MUSIQ makes it tight.** The same set peaks at 7.3 GB and leaves about 0.7 GB, because TensorFlow keeps its own memory pool beside PyTorch's.
- **Each phase on its own needs 2.4–3.7 GB.** Switching scoring to PyTorch MUSIQ lowers its peak from 3.7 to 2.4 GB.
- **No out-of-memory failure** in 51 runs.
- **The cost in speed is not settled.** Times moved too much between rounds. No model showed a large slowdown that repeated, so there is no sign of the card spilling into system memory.

## Method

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

**These timings are too disturbed to give a cost for sharing a process.** Times moved a lot between rounds, probably because other programs were using the PC (their load was not recorded). No round was clean for every set:

- **Rounds 1 and 2** disturbed the single models most. ARNIQA alone took 51, 39 and 16 ms.
- **Round 3** disturbed some combinations. In the set of nine with PyTorch MUSIQ, every model was slower than in round 2, and BLIP took 330 ms against 236.

Median ms per photo in each round, with the change against the same model alone, worked out in two ways:

| Model | Loaded with | Round 1 | Round 2 | Round 3 | Change, fastest round of each | Change, round 3 only |
|---|---|---:|---:|---:|---:|---:|
| Bird detector v1 (YOLO-640) | alone | 34.4 | 18.3 | 14.9 | | |
| | localization + species | 15.9 | 14.9 | 14.5 | -3% | -3% |
| | all nine, PyTorch MUSIQ | 14.3 | 13.5 | 16.2 | -9% | +9% |
| | all nine, TensorFlow MUSIQ | 152.3 | 13.6 | 14.7 | -9% | -1% |
| BioCLIP 2 | alone | 31.8 | 32.0 | 30.1 | | |
| | localization + species | 32.6 | 33.7 | 30.9 | +3% | +3% |
| | all nine, PyTorch MUSIQ | 30.2 | 29.5 | 34.0 | -2% | +13% |
| | all nine, TensorFlow MUSIQ | 36.7 | 29.2 | 32.2 | -3% | +7% |
| LIQE | alone | 27.4 | 22.6 | 20.0 | | |
| | scoring, PyTorch MUSIQ | 20.4 | 19.4 | 21.6 | -3% | +8% |
| | scoring, TensorFlow MUSIQ | 20.0 | 19.5 | 21.2 | -2% | +6% |
| | all nine, PyTorch MUSIQ | 20.2 | 20.0 | 23.9 | 0% | +20% |
| | all nine, TensorFlow MUSIQ | 24.9 | 20.0 | 22.0 | 0% | +10% |
| TOPIQ-NR | alone | 39.4 | 26.7 | 20.0 | | |
| | scoring, PyTorch MUSIQ | 27.5 | 25.8 | 25.4 | +27% | +27% |
| | scoring, TensorFlow MUSIQ | 22.7 | 21.3 | 25.8 | +7% | +29% |
| | all nine, PyTorch MUSIQ | 26.9 | 24.4 | 33.0 | +22% | +65% |
| | all nine, TensorFlow MUSIQ | 34.8 | 25.2 | 28.8 | +26% | +44% |
| ARNIQA | alone | 50.6 | 38.8 | 15.9 | | |
| | scoring, PyTorch MUSIQ | 20.9 | 19.2 | 20.8 | +21% | +31% |
| | scoring, TensorFlow MUSIQ | 17.5 | 17.0 | 18.8 | +7% | +18% |
| | all nine, PyTorch MUSIQ | 18.6 | 16.6 | 21.6 | +5% | +36% |
| | all nine, TensorFlow MUSIQ | 21.8 | 17.2 | 18.1 | +8% | +14% |
| MUSIQ SPAQ (PyTorch) | alone | 27.6 | 25.8 | 19.5 | | |
| | scoring, PyTorch MUSIQ | 24.8 | 23.3 | 24.7 | +19% | +27% |
| | all nine, PyTorch MUSIQ | 28.9 | 26.2 | 34.8 | +35% | +78% |
| MUSIQ AVA (PyTorch) | alone | 39.6 | 24.6 | 19.6 | | |
| | scoring, PyTorch MUSIQ | 23.9 | 23.4 | 24.1 | +19% | +23% |
| | all nine, PyTorch MUSIQ | 28.6 | 26.1 | 34.8 | +33% | +78% |
| MUSIQ SPAQ (TensorFlow) | alone | 28.4 | 27.6 | 26.4 | | |
| | scoring, TensorFlow MUSIQ | 25.9 | 25.3 | 27.1 | -4% | +3% |
| | all nine, TensorFlow MUSIQ | 28.8 | 26.3 | 28.2 | 0% | +7% |
| MUSIQ AVA (TensorFlow) | alone | 29.9 | 29.2 | 26.2 | | |
| | scoring, TensorFlow MUSIQ | 26.4 | 25.7 | 27.2 | -2% | +4% |
| | all nine, TensorFlow MUSIQ | 28.5 | 26.3 | 27.9 | 0% | +7% |
| CLIP ViT-B/32 | alone | 23.3 | 18.9 | 17.4 | | |
| | keywords | 16.1 | 15.0 | 23.0 | -14% | +32% |
| | all nine, PyTorch MUSIQ | 21.5 | 19.9 | 25.8 | +15% | +49% |
| | all nine, TensorFlow MUSIQ | 28.0 | 19.9 | 22.4 | +15% | +29% |
| BLIP base | alone | 233.5 | 222.3 | 221.6 | | |
| | keywords | 212.1 | 213.1 | 305.3 | -4% | +38% |
| | all nine, PyTorch MUSIQ | 253.7 | 236.0 | 330.4 | +7% | +49% |
| | all nine, TensorFlow MUSIQ | 312.0 | 242.6 | 242.2 | +9% | +9% |

- **The two ways disagree.** For PyTorch MUSIQ in the set of nine, the change is about +35% one way and +78% the other. Comparing the fastest rounds was chosen after seeing the timings, and it mixes rounds: the fastest time alone is always from round 3, and the fastest time in a combination is mostly from round 2.
- **What does hold:** no model became many times slower in a way that repeated. That would be the sign of the card spilling into system memory. The one large jump, the bird detector at 152 ms in round 1 of the set with TensorFlow MUSIQ, did not come back (14 and 15 ms).
- **Open:** how much slower models run when they alternate, and why. That needs a rerun on a quiet PC.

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

Script and every per-run figure: [`models-together-8gb-2026-12-16/`](models-together-8gb-2026-12-16/).
