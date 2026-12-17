---
type: Report
title: Which models fit together on an 8 GB GPU (2026-12-16)
description: "#416 on an RTX 3070 (8 GB): every phase's models fit, and so do all nine measured models in one process. With PyTorch MUSIQ they peak at 5.6 GB of card memory including the desktop; with TensorFlow MUSIQ at 7.3 GB, which leaves about 0.7 GB. Sharing a process costs up to about a third more time per photo for the small scorers and little for the others. 3 runs, no out-of-memory failure."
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
- **The models keep most of their speed.** The small scorers take up to about a third longer per photo when models alternate. BioCLIP 2, BLIP and TensorFlow MUSIQ change by less than 10%.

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

Median ms per photo, from the fastest of the three rounds, with the change against the model alone:

| Model | Alone | With its phase | With all nine |
|---|---:|---:|---:|
| Bird detector v1 (YOLO-640) | 14.9 | 14.5 (-3%) | 13.5 (-9%) |
| BioCLIP 2 | 30.1 | 30.9 (+3%) | 29.5 (-2%) |
| LIQE | 20.0 | 19.4 (-3%) | 20.0 (0%) |
| TOPIQ-NR | 20.0 | 25.4 (+27%) | 24.4 (+22%) |
| ARNIQA | 15.9 | 19.2 (+21%) | 16.6 (+5%) |
| MUSIQ SPAQ (PyTorch) | 19.5 | 23.3 (+19%) | 26.2 (+35%) |
| MUSIQ AVA (PyTorch) | 19.6 | 23.4 (+19%) | 26.1 (+33%) |
| MUSIQ SPAQ (TensorFlow) | 26.4 | 25.3 (-4%) | 26.3 (0%) |
| MUSIQ AVA (TensorFlow) | 26.2 | 25.7 (-2%) | 26.3 (0%) |
| CLIP ViT-B/32 | 17.4 | 15.0 (-14%) | 19.9 (+15%) |
| BLIP base | 221.6 | 212.1 (-4%) | 236.0 (+7%) |

- **Why the fastest round:** other programs were using the PC during rounds 1 and 2. ARNIQA alone took 51, 39 and 16 ms. I chose this after seeing the timings, not before. Every round is in the JSON.
- **The slowdown is probably not a shortage of memory:** the small scorers also slow down in their own phase, with more than 5 GB free. The cause was not tested.
- **One slow outlier:** in the first round of the set with TensorFlow MUSIQ, the bird detector took 152 ms. In the next two rounds it took 14 and 15 ms, so this looks like outside load.

## Loading

- **All nine with PyTorch MUSIQ:** 11–14 s. Scoring alone: 6–8 s.
- **Sets with TensorFlow MUSIQ:** 25–316 s. One TensorFlow model took between 8 and 224 s to load. Its files are read from a folder on the Windows drive, while the PyTorch weights are in a Docker volume. That may be the reason, but it was not tested.

## What this means

- Keeping several phases' models loaded is possible on 8 GB once MUSIQ runs on PyTorch. It would avoid reloading models between phases, which took 4–8 s per phase here.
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
