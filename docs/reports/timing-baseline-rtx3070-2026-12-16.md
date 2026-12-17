---
type: Report
title: Timing baseline on an RTX 3070 (2026-12-16)
description: "#416 on an RTX 3070 (8 GB): 200 NEFs from four cameras, 3 runs. Getting the full-size JPEG out of a NEF takes 248 ms (p50), more than twice the 108 ms that the five production scorers take together. A subject crop costs the same as a full frame: 56 ms for LIQE, TOPIQ and ARNIQA. BLIP is the slowest model at 245 ms. Not measured: ImageMagick, RTMDet on the GPU, and models loaded together."
resource: reports/timing-baseline-rtx3070-2026-12-16.md
tags: [performance, latency, vram, scoring, decode, research, report]
timestamp: 2026-12-16T17:00:00Z
okf_version: 0.2
---

# Timing baseline on an RTX 3070 (2026-12-16)

For [#416](https://github.com/synthet/synth-photo-engine/issues/416), ticket `af-f196h`. Research only: photos were read, no database was used and no production code changed. It extends Exp 1C of [gpu-experiments-2026-12-14](gpu-experiments-2026-12-14.md), which timed 10 small photos once per model.

## Findings

- **Decoding costs more than scoring.** Extracting and decoding `JpgFromRaw` takes 248 ms per NEF. The five production scorers add up to 108 ms.
- **A subject crop costs the same as a full frame**, because both reach the model as a 512 px square: about 56 ms for LIQE, TOPIQ and ARNIQA together. That is the per-crop cost #409 needs, before decoding.
- **BLIP is the slowest model** at 245 ms, about eight times BioCLIP 2.
- **MUSIQ on TensorFlow takes over 10 s for its first photo**, on top of an 8 s load. Any step that restarts the process pays that again.

## Method

- **Cohort:** 200 NEFs, 50 each from a Nikon D300, D90, Z6 II and Z8, drawn with seed 416. The bird detector found a box on 74 of them; those give the subject crops (padded by 10%).
- **Inputs:** upright JPEGs prepared beforehand. Scorers read a 512 px padded square (frame or crop). The other models read a 1024 px JPEG.
- **Timing:** one process per model. Load, one first call, 5 warm-up photos, then 3 passes over every photo. Each time runs from opening the prepared JPEG to the finished result, with a CUDA sync before the clock stops (PyTorch models).
- **Load time** starts before the framework is imported, so it includes the library imports as well as the weights.
- **Run-to-run spread** is the difference between the highest and lowest of the three per-run medians, as a share of the lowest.
- **Setup:** `image-scoring-gpu-shell` with torch 2.10.0+cu128, TensorFlow 2.21.0, pyiqa 0.1.17 and transformers 5.3.0. The GPU also drove a display, and an idle GPU runner was up (about 0.8 GB in use before the run).

## Models

| Model | Input | n | p50 ms | p95 ms | Spread | Load s | First call ms | Peak VRAM MiB |
|---|---|---|---|---|---|---|---|---|
| Bird detector v1 (YOLO-640) | 1024 px | 600 | 11.9 | 21.9 | 1.9% | 1.5 | 1,391 | 58 |
| RTMDet-tiny, ONNX on CPU | 1024 px | 600 | 63.5 | 70.0 | 1.1% | 0.2 | 68 | – |
| LIQE | frame | 600 | 19.9 | 23.9 | 1.4% | 4.9 | 149 | 682 |
| LIQE | crop | 222 | 19.8 | 23.9 | 0.6% | | | |
| TOPIQ-NR | frame | 600 | 21.4 | 36.9 | 10.2% | 4.8 | 373 | 330 |
| TOPIQ-NR | crop | 222 | 21.3 | 39.4 | 4.9% | | | |
| ARNIQA | frame | 600 | 14.4 | 30.2 | 1.5% | 2.7 | 340 | 181 |
| ARNIQA | crop | 222 | 14.5 | 31.8 | 1.9% | | | |
| MUSIQ SPAQ (TensorFlow) | frame | 600 | 25.8 | 27.1 | 0.9% | 7.9 | 10,397 | 978 |
| MUSIQ AVA (TensorFlow) | frame | 600 | 26.0 | 27.3 | 0.3% | 8.1 | 10,868 | 978 |
| BioCLIP 2 (image tower) | 1024 px | 600 | 29.4 | 33.0 | 1.5% | 8.2 | 152 | 1,682 |
| CLIP ViT-B/32 (image tower) | 1024 px | 600 | 18.7 | 27.6 | 3.0% | 4.5 | 166 | 613 |
| BLIP base (caption, up to 30 new tokens) | 1024 px | 600 | 244.6 | 354.1 | 0.9% | 4.2 | 867 | 1,035 |

- **Peak VRAM** is what the framework allocated for tensors. It is one figure per process, covering the load and every pass, so frames and crops have no separate peaks. It leaves out the CUDA context and cached blocks, so a process takes more than this.
- **TOPIQ's 10.2% spread is unexplained.** Its first pass over the frames had a median of 23.1 ms and the next two 20.9 and 21.0 ms. No other model moved by more than 3%.
- **CLIP and BLIP are slower here than in Exp 1C:** 18.7 against 12.3 ms, and 245 against 161 ms. Exp 1C read 512 px JPEGs and timed 10 photos; this run read 1024 px JPEGs and timed 200. Which difference causes the gap was not tested.

## NEF decode, per route

| Route | Decoded | n | p50 ms | p95 ms | Spread |
|---|---|---|---|---|---|
| `raw_jpgfromraw` (ExifTool) | 200 of 200 | 600 | 248 | 423 | 0.9% |
| `raw_preview` (ExifTool) | 200 of 200 | 600 | 208 | 266 | 0.4% |
| `rawpy`, full size | 30 of 40 | 90 | 642 | 1,474 | 2.3% |

- `rawpy` was tried on 10 files per camera. It decoded none of the 10 Z8 files and all of the others. Its row therefore covers 30 files from three cameras, while the ExifTool rows cover 200 files from four, so the rows are not a like-for-like comparison.
- Only files that decode are timed. The first full run also timed the Z8 failures, so this part was repeated with the corrected script. In that first run the two ExifTool routes were 4–8% faster (227 and 200 ms), which shows how much decode times move between sessions.
- `raw_preview` is often a smaller image than `raw_jpgfromraw`, so the two are not interchangeable.

## Limits

- **Best case for disk:** every file was already in the memory cache, for models and photos alike. A first read from disk is slower, and so is a first model load.
- **Not measured:**
  - ImageMagick: not installed in this container.
  - RTMDet on the GPU: the container's ONNX Runtime has no CUDA provider. The CPU row uses a plain resize, not the production letterbox and box selection.
  - Which models fit on 8 GB together: each ran alone, so adding up the VRAM column is only a rough guide.
  - The RTX 4060 Laptop that holds the library. Earlier detector and student tests ran 2.4–4.0 times faster on the 3070.
- The models were called directly, without queues, database writes or XMP. These are model costs, not pipeline throughput.
- The detector found a subject in 74 of 200 frames, so the crop rows rest on fewer photos.

## Reproduce

In `image-scoring-gpu-shell`, with no other GPU job:

```bash
python docs/reports/timing-baseline-rtx3070-2026-12-16/timing_baseline.py --work /tmp/gpu416 --out results.json
```

Script and every per-run figure: [`timing-baseline-rtx3070-2026-12-16/`](timing-baseline-rtx3070-2026-12-16/).
