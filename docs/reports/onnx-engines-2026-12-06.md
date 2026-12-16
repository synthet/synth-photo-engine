---
type: Report
title: ONNX, OpenVINO and native-Windows engines for the scoring models (2026-12-06)
description: Export, score parity, host RAM, VRAM and latency of TOPIQ, ARNIQA, LIQE and MobileNetV2 as ONNX on CPU, CUDA, DirectML and OpenVINO, measured against the production torch and TensorFlow models on 200 real photos; plus a time-boxed MUSIQ attempt.
resource: reports/onnx-engines-2026-12-06.md
tags: [onnx, openvino, directml, windows, inference, memory, scoring, benchmark, report]
timestamp: 2026-12-07T01:30:00Z
okf_version: 0.2
---

# ONNX, OpenVINO and native-Windows engines for the scoring models (2026-12-06)

T-4 of the research epic [#904](https://github.com/synthet/synth-photo-engine/issues/904) (agent-flow `af-cbrl3`), [spec](../specs/single-cuda-stack/spec.md) AC-4. Scripts: [`scripts/research/onnx_engines/`](../../scripts/research/onnx_engines/README.md). Raw data: [`onnx-engines-2026-12-06/`](onnx-engines-2026-12-06/). Builds on [#404](../planning/models/ONNX_CONVERSION_FEASIBILITY.md) and the [#875 spike](windows-native-onnx-runtime-spike-2026-11-15.md); baseline memory from [T-1](memory-profile-2026-11-29.md).

## TL;DR

- **TOPIQ, ARNIQA, LIQE and MobileNetV2 all export, and all four are equivalent to production** by the proposed gate (percentile-normalized Δ ≤ 0.005) on every FP32 route that loads them. The worst case is TOPIQ: 1.0e-3 raw, 3.1e-3 of its fusion anchor width (3.4e-3 on DirectML); ARNIQA 2.3e-3, LIQE below 1e-5. The `general` composite moves by at most 4.6e-4. Spearman ≥ 0.99994 on the 200-image runs (0.99990 in the 50-image all-six run). Torch on the CPU shows the same 1e-3: production torch runs cuDNN in TF32 inside pyiqa, and FP32 ONNX matches the FP32 result. MobileNetV2 reaches cosine ≥ 0.99998 against the production Keras model on every route.
- **Engine RAM is far below the current stack.** One ORT CUDA process holds all four models in **1.28 GB working set and 1.74 GB of VRAM** (above the idle baseline), and all six including pyiqa MUSIQ SPAQ/AVA in **1.27 GB and 2.30 GB**. For calibration across operating systems: torch with the three IQA models is 1.76 GB working set here and 1.85 GB RSS in T-1's Linux run. T-1 measured TF MUSIQ at 7.5 GB RSS, MobileNetV2 on TF at about 1.7 GB, and the production scoring host at 8.5 GB.
- **MUSIQ:** the production TF Hub SPAQ/AVA graphs are jax2tf exports that tf2onnx cannot convert (`XlaReduceWindow`). pyiqa's torch ports (`musiq-spaq`, `musiq-ava`) export and run, at 0.86 GB working set and +0.65 GB VRAM for both on ORT CUDA. Whether those ports match TF Hub MUSIQ is T-2's question (`af-ihsm8`).
- **Per-session arenas cost VRAM.** Each ORT CUDA session keeps its own arena: the three IQA sessions take 1.69 GB of VRAM (including the CUDA context) where torch's shared caching allocator takes 0.98 GB, or 1.08 GB counting its +99 MB `cuda_init` the same way. `arena_extend_strategy=kSameAsRequested` trims it to 1.58 GB. The CPU arena costs host RAM the same way: turning it off cut ORT CPU from 1.48 to 0.82 GB working set, for 4–10% more latency on the IQA models.
- **Latency:** ORT CUDA is within −0.4 to +4.0 ms of torch CUDA per image (TOPIQ 21.9 vs 17.9 ms, ARNIQA 15.3 vs 15.6, LIQE 26.1 vs 24.8). DirectML on the RTX was the fastest for TOPIQ and ARNIQA (15.0 / 15.5 ms) and lightest on host RAM, but **cannot run LIQE or pyiqa MUSIQ** (session init fails with `E_INVALIDARG`; a TorchScript LIQE export loads and returns NaN for every image).
- **DirectML's adapter 0 was the Intel iGPU** in this session, not the RTX 4060; pass `device_id=1`. The #875 spike's DirectML latencies were RTX-class, so the adapter order differs between sessions: record the adapter in every run.
- **Control arms.** The Windows research stack reproduces gpu-shell production torch bit for bit (TOPIQ, ARNIQA) or to 3e-6 (LIQE), and Windows TF matches gpu-shell TF. **Stored DB values do not all reproduce:** only `model_version 5.0.0` IQA rows mostly do, and 54 of 200 stored MobileNetV2 embeddings differ from a recompute from the current thumbnail (cosine < 0.999; 4 below 0.9). That is independent of the engine; filed as `af-x5yty`.

## Setup

| Item | Value |
|---|---|
| Machine | i7-13620H, RTX 4060 Laptop 8 GB, Intel UHD; Windows 11 26300; nothing else on the GPU (idle 228 MB) |
| Cohort | 200 images, seed 904, drawn by [`prepare_cohort.py`](../../scripts/research/onnx_engines/prepare_cohort.py) from images with stored LIQE, TOPIQ and ARNIQA scores and a default-space embedding. Ids and input hashes: [`cohort.json`](onnx-engines-2026-12-06/cohort.json) (manifest sha256 `eb60df3861d5e585…`) |
| IQA input | The production scoring input: the 512×512 padded JPEG from `MultiModelMUSIQ.preprocess_image` (as `pipeline._prepare_registry_inputs` makes it, `raw_conversion.max_resolution` 512), then `to_tensor`. All five fusion models get this input, so every graph is exported with a **static 1×3×512×512** input. |
| MobileNetV2 input | Thumbnail first (all 200 had one), `open_image_for_ml`, 224 LANCZOS, `preprocess_input`, as `ClusteringEngine.extract_features` does |
| References | gpu-shell production torch 2.10.0+cu128 / pyiqa 0.1.16 scores and TF 2.21.0 embeddings on the same inputs |
| Windows venvs | uv CPython 3.11 (export, TF) and 3.12 (ORT); pinned in [`envs/`](../../scripts/research/onnx_engines/envs/): torch 2.10.0+cu128, pyiqa 0.1.16, pillow 11.3.0, TF 2.21.0 / Keras 3.15.1, tf2onnx 1.17.0, onnx 1.23.2, ORT 1.32.0 (CPU; CUDA with pip CUDA 13.5 / cuDNN 9.28), ORT-DirectML 1.24.4, ORT-OpenVINO 1.24.1 + OpenVINO 2025.4.1 |
| Counters | psutil working set (`rss`), private bytes, peak working set; `nvidia-smi` device memory. Same counters for every arm; one fresh process per run; sessions loaded one at a time and kept alive. |

Working set is the Windows counterpart of Linux RSS; T-1's Linux figures are quoted for context, not as a like-for-like comparison. Private bytes include committed but non-resident memory (the CUDA runtime commits about 1 GB that is never touched), so compare working set across engines and private bytes within one.

## Outcome per model

Levels as defined in [ONNX_CONVERSION_FEASIBILITY.md](../planning/models/ONNX_CONVERSION_FEASIBILITY.md#what-can-be-converted-means). "Equivalent" uses that doc's proposed gate: Spearman ≥ 0.999 and percentile-normalized |Δ| ≤ 0.005, where the Δ of the 0–1 model score is divided by the fusion anchor width (p98 − p02 in `modules/score_normalization.py`; `config.json` has the same values: LIQE 0.687, TOPIQ 0.319, ARNIQA 0.279). Embeddings use min cosine ≥ 0.9999 against production. Both thresholds are proposals; setting them is the owner's call.

| Model | Exportable | Runnable | Equivalent | Replaceable |
|---|---|---|---|---|
| TOPIQ-NR | yes, TorchScript exporter, opset 17, 177 MB | CPU, CUDA, DirectML (both adapters), OpenVINO CPU and iGPU | yes on every FP32 route: 3.1e-3 of anchor width (3.4e-3 DirectML) | **candidate**: `general` moves ≤ 4.6e-4, so a star rating changes only for an image within that distance of a rating threshold; not counted |
| ARNIQA | yes, after replacing the TorchScript (sk2torch) regressor with a plain-parameter copy (bit-exact), TorchScript exporter, opset 17, 94 MB | every route except OpenVINO iGPU (`BasicBackend` init failure) | yes: 2.3e-3 of anchor width (6.7e-3 and not equivalent with ORT TF32) | **candidate**, as TOPIQ |
| LIQE | yes, dynamo exporter, opset 18, 353 MB (TorchScript works after detaching the cached prompt features) | CPU, CUDA, OpenVINO CPU and iGPU. **DirectML: no** on either adapter (dynamo graph: init `E_INVALIDARG`; TorchScript graph: NaN for 200/200) | yes on the routes that run: below 1e-5 of anchor width | **candidate** on CUDA / OpenVINO, not on DirectML |
| MobileNetV2 | yes, tf2onnx 1.17 `from_keras`, opset 17, 8.9 MB | every route | yes: min cosine 0.999987 everywhere, same as Windows TF CPU | **candidate for new vectors in the same space**: geometry matches production TF to 1e-5, so `mobilenet_v2_imagenet_gap` would need no new space or thresholds. Against the stored DB vectors ONNX gives the same picture as TF itself (min cosine 0.670; control arm). The gate is the owner's. |
| MUSIQ SPAQ/AVA (TF Hub) | **no**: jax2tf graph, tf2onnx fails on `XlaReduceWindow` | — | — | — |
| MUSIQ SPAQ/AVA (pyiqa torch port) | yes, dynamo exporter, 111 MB each | CPU, CUDA; DirectML init fails | ORT vs torch port on one input: 9e-5 (SPAQ), 3e-6 (AVA). Parity with TF Hub MUSIQ: T-2 | depends on T-2 |

Export details, errors and model hashes: [`export.json`](onnx-engines-2026-12-06/export.json).

## Score parity against production torch / TF (200 images)

Each IQA cell is max |Δ| of the raw score / the same Δ as a share of the fusion anchor width (the gate quantity; 0.005 passes). MobileNetV2 is the minimum cosine. The last column is the largest change of the `general` composite when TOPIQ, ARNIQA and LIQE all come from that route (fusion weights and `rescale_percentile` from `modules/score_normalization.py`; SPAQ and AVA held fixed).

| Route | TOPIQ (0–1) | ARNIQA (0–1) | LIQE (1–5) | MobileNetV2 | Max Δ general |
|---|---|---|---|---|---|
| torch, CPU | 1.0e-3 / 3.1e-3 | 6.4e-4 / 2.3e-3 | 6.4e-6 / 2.3e-6 | — | 4.6e-4 |
| TF 2.21, CPU (no native Windows GPU) | n/a | n/a | n/a | min cos 0.999987 | — |
| ORT 1.32 CPU EP | 1.0e-3 / 3.1e-3 | 6.4e-4 / 2.3e-3 | 5.5e-6 / 2.0e-6 | min cos 0.999987 | 4.6e-4 |
| ORT 1.32 CUDA EP, `use_tf32=0` | 1.0e-3 / 3.1e-3 | 6.4e-4 / 2.3e-3 | 3.3e-6 / 1.2e-6 | min cos 0.999987 | 4.5e-4 |
| ORT-DirectML 1.24.4, RTX 4060 (adapter 1) | 1.0e-3 / 3.1e-3 | 6.4e-4 / 2.3e-3 | fails to load | min cos 0.999987 | — |
| ORT-DirectML 1.24.4, Intel UHD (adapter 0) | 1.1e-3 / 3.4e-3 | 6.4e-4 / 2.3e-3 | fails to load | min cos 0.999987 | — |
| ORT-OpenVINO 1.24.1, CPU | 1.0e-3 / 3.1e-3 | 6.4e-4 / 2.3e-3 | 6.9e-6 / 2.5e-6 | min cos 0.999987 | 4.6e-4 |
| ORT-OpenVINO 1.24.1, Intel iGPU, FP32 | 1.0e-3 / 3.1e-3 | fails to load | 5.5e-6 / 2.0e-6 | min cos 0.999987 | — |
| ORT 1.32 CUDA EP, `use_tf32=1` | 1.3e-3 / 4.0e-3 | 1.9e-3 / 6.7e-3 | 3.0e-3 / 1.1e-3 | — | 8.3e-4 |

Why torch on the CPU and every FP32 ONNX route sit about 1e-3 from production on TOPIQ: pyiqa runs each forward under `torch.backends.cudnn.flags(...)`, whose `allow_tf32` defaults to True, so production torch on CUDA does its convolutions in TF32. ORT CUDA with `use_tf32=0` lands on the CPU result. Turning TF32 on in ORT does not get closer (TOPIQ 1.3e-3), because its TF32 kernels round differently, and ARNIQA then fails the gate (6.7e-3 of anchor width). Keep `use_tf32=0`.

OpenVINO iGPU ran with `precision=FP32`; the #875 spike found its FP16 default off by 1e-2 to 1e-1.

## Host RAM and VRAM

Working set / private bytes / device GPU MB. "After import" is the runtime alone (torch also has a separate `cuda_init` step of +140 MB working set and +99 MB VRAM; for ORT the CUDA context starts inside the first session, so the first model's column includes it); the per-model columns are the deltas of that model's session (or load), first run and 200-image run, with earlier sessions still alive; "End" is the total with every session alive. The MobileNetV2 working-set delta includes about 120 MB of the memory-mapped input file; its private-bytes delta is the model's.

| Run | After import | TOPIQ | ARNIQA | LIQE | MobileNetV2 | End | Peak WS |
|---|---|---|---|---|---|---|---|
| torch CUDA (topiq, arniqa, liqe) | 480/1343/228 | 1008/1888/366 | 137/134/12 | -1/540/606 | — | **1764/4182/1311** | 2980 |
| ORT CUDA (+ mnv2) | 58/521/228 | 869/1775/617 | 120/664/540 | 33/566/530 | 195/113/52 | **1275/3639/1967** | 1397 |
| ORT CUDA, `kSameAsRequested` (+ mnv2) | 56/519/228 | 866/1730/565 | 112/411/294 | 36/758/718 | 181/117/56 | **1251/3535/1861** | 1384 |
| ORT-DirectML RTX (no LIQE; + mnv2) | 54/517/228 | 488/871/424 | 65/275/236 | FAIL | 146/56/36 | **770/1739/924** | 967 |
| ORT CPU (+ mnv2) | 55/518/228 | 457/462/0 | 175/226/0 | 651/780/0 | 144/34/0 | **1482/2020/228** | 1482 |
| ORT CPU, CPU arena off (+ mnv2) | 55/518/228 | 194/190/0 | 95/95/0 | 340/340/0 | 132/18/0 | **816/1161/228** | 834 |
| ORT-DirectML Intel UHD, adapter 0 (no LIQE; + mnv2) | 58/521/228 | 835/786/0 | 272/285/0 | FAIL | 195/81/0 | **1361/1674/228** | 1509 |
| ORT-OpenVINO iGPU, FP32 (no ARNIQA; + mnv2) | 53/547/228 | 876/825/0 | FAIL | 238/227/0 | 230/120/0 | **1732/2069/228** | 2801 |
| ORT-OpenVINO CPU (+ mnv2) | 57/551/228 | 506/560/0 | 504/523/0 | 827/867/0 | 165/74/0 | **2059/2575/228** | 2115 |
| torch CPU (topiq, arniqa, liqe) | 480/1344/228 | 737/1439/0 | 37/17/0 | 707/832/0 | — | **1961/3632/228** | 2482 |
| TF CPU (mnv2 only) | 237/726/228 | — | — | — | 269/208/0 | **506/934/228** | 506 |

- **Per-session arenas (spec AC-4).** ORT CUDA's per-model VRAM deltas (617 / 540 / 530 MB) are larger than torch's (366 / 12 / 606 MB): each session reserves its own CUDA arena, while torch shares one caching allocator, so ARNIQA after TOPIQ costs torch almost nothing. `kSameAsRequested` cuts ARNIQA to 294 MB but raises LIQE to 718 MB; the total falls from 1.74 to 1.63 GB.
- **CPU arena.** With `enable_cpu_mem_arena=False` ORT CPU ends at 0.82 GB instead of 1.48 GB; warm latency rises 4–10% for the IQA models (TOPIQ 173 → 190 ms, LIQE 361 → 377 ms) and MobileNetV2 doubles (2.1 → 4.1 ms). The CPU arena setting had no effect on CUDA runs, whose host-side tensors are small.
- **All six in one process** ([bench](onnx-engines-2026-12-06/bench/ort-cuda-all6.json), 50 images): TOPIQ, ARNIQA, LIQE, MobileNetV2 and pyiqa MUSIQ SPAQ/AVA end at 1.27 GB working set, 4.30 GB private bytes and +2.30 GB VRAM. Another desktop app held 2.3 GB of the GPU during that run, so its absolute device figure is 4.8 GB; the delta is the run's.
- **Context.** T-1 (Linux, RSS): TF MUSIQ SPAQ+AVA 7.5 GB; three torch scorers 1.85 GB; production scoring host 8.5 GB; MobileNetV2 on TF ≈ 0.7 GB plus ≈ 1 GB for TF import and GPU init. ORT CUDA with pyiqa MUSIQ SPAQ+AVA: 0.86 GB working set, +0.65 GB VRAM ([bench](onnx-engines-2026-12-06/bench/ort-cuda-musiq.json), 50 images).

## Latency (warm p50 per image, batch 1, ms; decode excluded)

| Route | TOPIQ | ARNIQA | LIQE | MobileNetV2 |
|---|---|---|---|---|
| torch, CUDA (production engine) | 17.93 | 15.61 | 24.78 | — |
| torch, CPU | 303.06 | 221.24 | 392.4 | — |
| TF 2.21, CPU (no native Windows GPU) | — | — | — | 115.28 |
| ORT 1.32 CPU EP | 173.18 | 95.64 | 361.19 | 2.11 |
| ORT 1.32 CUDA EP, `use_tf32=0` | 21.94 | 15.26 | 26.06 | 1.84 |
| ORT-DirectML 1.24.4, RTX 4060 (adapter 1) | 15.03 | 15.46 | fail | 4.28 |
| ORT-DirectML 1.24.4, Intel UHD (adapter 0) | 153.1 | 133.78 | fail | 7.3 |
| ORT-OpenVINO 1.24.1, CPU | 208.94 | 139.04 | 322.39 | 4.09 |
| ORT-OpenVINO 1.24.1, Intel iGPU, FP32 | 167.42 | fail | 367.86 | 7.28 |

pyiqa MUSIQ on ORT: SPAQ 16.9 / AVA 16.3 ms on CUDA, 1.5 / 1.4 s on CPU.

## Control arms

| Comparison | Result |
|---|---|
| Windows torch vs gpu-shell torch, same inputs | TOPIQ, ARNIQA identical; LIQE max 2.9e-6 |
| Windows TF CPU vs gpu-shell TF (MobileNetV2) | min cosine 0.999987 |
| Stored scores, `model_version 5.0.0` rows, vs recompute | TOPIQ max Δ 0.0835 (n=43), ARNIQA 0.1116 (n=43), LIQE 0.5297 (n=53); medians 0.003 or less |
| Stored scores, other versions | `legacy-backfill` LIQE is on another scale (stored ≈ 0.75 against 3.6 recomputed); May backfills (`topiq-nr-1`, `arniqa-1`) median Δ ≈ 0.025; `5.2.0` rows (2026-10-09 to 11-29, n=15) median Δ 0.3 for LIQE and 0.01 for TOPIQ/ARNIQA |
| Stored MobileNetV2 embeddings vs recompute | median cosine 0.999999; 54/200 below 0.999, 4 below 0.9 |
| Stored MobileNetV2 embeddings vs ONNX (every route) | min cosine 0.670, the same as TF's own recompute: the ONNX output adds no further drift |

The engine comparison therefore uses the recomputed production outputs as its reference, not the stored values. Why recent stored scores and some stored embeddings do not reproduce from today's inputs (decode route, thumbnail regeneration, the remote runner?) is not part of this ticket. **Answered on 2026-12-16** (`af-x5yty`): these renditions called `preprocess_image` on the RAW, while the pipeline scores the embedded JPEG. On the pipeline route every sampled 5.x score reproduces. See [the follow-up](stored-score-reproducibility-2026-12-16.md).

## Gotchas found

1. **DirectML adapter order.** `device_id=0` was the Intel UHD on this laptop; `nvidia-smi` showed no allocation and latency was up to 10× the RTX figure. Record the adapter in every DirectML run.
2. **TF32.** pyiqa's forward re-enables cuDNN TF32 (`cudnn.flags(allow_tf32=True)` by default), so `torch.backends.cudnn.allow_tf32 = False` set outside has no effect on production-style scoring. For ORT CUDA pass `use_tf32=0`.
3. **ARNIQA's regressor** is a TorchScript (sk2torch) module holding plain tensors; neither exporter accepts it. A plain `nn.Parameter` copy reproduces it exactly (max Δ 0 on 64 random feature vectors).
4. **LIQE's cached prompt features** carry `requires_grad`; the TorchScript exporter refuses them until they are detached. The dynamo exporter emits opset 18 (its opset-17 down-conversion fails on this graph).
5. **OpenVINO EP pairing** from the spike still applies: `onnxruntime-openvino` 1.24.1 needs `openvino==2025.4.1` and `add_openvino_libs_to_path()`.
6. **TF Hub MUSIQ** has a string `image_bytes_tensor` input and jax2tf internals; tf2onnx stops at `XlaReduceWindow`. Porting its patch pyramid by hand was not attempted inside the time box, because pyiqa's port already exports.

## What this means for T-6

- A single ONNX Runtime CUDA process served TOPIQ, ARNIQA, LIQE, MobileNetV2 and pyiqa MUSIQ SPAQ/AVA with no TensorFlow and no torch, in 1.27 GB working set and 2.3 GB VRAM, at torch-level latency. If T-2 accepts the pyiqa MUSIQ port, that is the whole scoring and embedding stack in about 15% of today's 8.5 GB of host RAM.
- MobileNetV2 is the clean win: TensorFlow leaves culling and search without a new embedding space.
- DirectML is not a full replacement (no LIQE, no MUSIQ port); OpenVINO CPU runs everything but at 140–320 ms per image.
- Not measured here: star-rating flips (the `general` composite moves ≤ 4.6e-4; see the parity table), Windows ML / TensorRT-RTX for these graphs, batch > 1, and concurrent sessions across processes.

## Reproduce

See the [README](../../scripts/research/onnx_engines/README.md). `analyze.py` rebuilds [`summary.json`](onnx-engines-2026-12-06/summary.json) from the cohort and the bench runs; the committed [`bench/`](onnx-engines-2026-12-06/bench/) files are the runs without per-image outputs.
