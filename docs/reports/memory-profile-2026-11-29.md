---
type: Report
title: Memory profile of the WebUI model stacks (2026-11-29)
description: Measured host RAM and VRAM of each phase's models, step by step, plus a 4-hour live trace of the WebUI during a 1,303-image import. TensorFlow MUSIQ (SPAQ, AVA) holds most of the scoring stack's RAM, and unloading frees almost nothing.
resource: reports/memory-profile-2026-11-29.md
tags: [memory, scoring, tensorflow, torch, wsl, benchmark, report]
timestamp: 2026-11-29T23:30:00Z
okf_version: 0.2
---

# Memory profile of the WebUI model stacks (2026-11-29)

T-1 of the research epic [#904](https://github.com/synthet/synth-photo-engine/issues/904) (agent-flow `af-7qnf6`), [spec](../specs/single-cuda-stack/spec.md), AC-1. The harness is in [`scripts/research/memory_profile/`](../../scripts/research/memory_profile/README.md). Raw data is in [`memory-profile-2026-11-29/`](memory-profile-2026-11-29/).

## TL;DR

- **TensorFlow MUSIQ is most of the scoring stack's host RAM.** SPAQ and AVA alone take a fresh process to **7.5 GB RSS** (6.7 GB anonymous). The three torch scorers (LIQE, TOPIQ, ARNIQA) take one to **1.85 GB**. The production scoring host with all five models ends at **8.5 GB**.
- **The cost is heap, not libraries.** File-backed RSS stays at 0.5–0.9 GB in every profile. cuDNN and cuBLAS are mapped once and shared by both frameworks; the only duplicate is a second `libcudart` bundled with torchvision.
- **Host RAM is far larger than VRAM for MUSIQ.** SPAQ+AVA use about 1.6 GB of GPU memory but about 6.6 GB of host RAM for loading and first inference.
- **Unloading in-process gives back almost nothing.** After dropping every model, `gc.collect()`, `torch.cuda.empty_cache()` and `clear_session()`, RSS falls by 0–153 MB. torch returns its VRAM; neither framework returns host RAM.
- **The live WebUI never releases models between phases.** During the import it held 7.8–9.7 GB RSS in every phase, metadata included. It still held about 8 GB when idle: restarting it raised the VM's free memory from 2.2 GB to 10.0 GB.
- **Culling's L/14 tower keeps 3.2 GB of host RAM** after its weights move to the GPU.

## Setup

| Item | Value |
|---|---|
| Machine | RTX 4060 Laptop 8 GB; Docker Desktop WSL2 VM capped at 12 GB (`.wslconfig`, raised from 8 GB the same day after the scoring OOMs) |
| Software | Python 3.11.18, torch 2.10.0, TensorFlow 2.21.0, pyiqa 0.1.16, transformers 5.3.0, open_clip_torch 3.3.0, ultralytics 8.4.120 (from [`steps/summary.json`](memory-profile-2026-11-29/steps/summary.json)) |
| Config | Production `config.json`; `gpu_runner.enabled: false`, so every model ran locally |
| Step profile | `step_profile.py` in `image-scoring-gpu-shell`, 23:12–23:20 UTC. Each profile ran in a fresh process. Nothing was scoring, auto-drive was stopped, and the WebUI had just been restarted (VM free 10.0 GB, GPU 228 MB in use). |
| Input | Synthetic 1600x1067 noise JPEG. `scoring_production` preprocesses it to the production scoring input (512 px) as the pipeline does; the per-model steps pass the full image. |
| Live trace | A per-second sampler inside `image-scoring-webui`, 19:16–23:07 UTC, during the import of 1,303 images (jobs 7109–7129) |

Counters: VmRSS, VmHWM (peak RSS), RssAnon and RssFile from `/proc/<pid>/status`; PSS from `/proc/<pid>/smaps_rollup`; VM MemAvailable from `/proc/meminfo`; device GPU memory from `nvidia-smi` (device-wide, not per process).

## Step profile

| Profile | Steps | End RSS MB | Anon MB | File MB | PSS MB | Peak RSS (VmHWM) MB | RSS freed by release MB | GPU used MB | torch | TF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| baseline | 2 | 38 | 20 | 18 | 26 | 49 |  | 228 | False | False |
| scoring_torch_only | 11 | 1846 | 1279 | 487 | 1806 | 2212 | 0 | 373 | True | False |
| scoring_tf_only | 10 | 7499 | 6742 | 637 | 7461 | 7651 | 153 | 1861 | False | True |
| scoring_production | 6 | 8531 | 7654 | 782 | 8493 | 8531 | 0 | 2797 | True | True |
| scoring_torch_first | 18 | 8529 | 7839 | 562 | 8496 | 8665 | 135 | 1911 | True | True |
| scoring_tf_first | 18 | 8490 | 7704 | 658 | 8468 | 9339 | 48 | 1911 | True | True |
| keywords | 9 | 1799 | 1246 | 474 | 1779 | 2546 | 8 | 369 | True | False |
| localization | 9 | 1707 | 1146 | 481 | 1686 | 2383 | 0 | 369 | True | False |
| species | 6 | 1155 | 707 | 370 | 1135 | 4281 | 11 | 335 | True | False |
| culling | 11 | 5182 | 4208 | 892 | 5163 | 5439 | 0 | 631 | True | True |

"RSS freed by release" is RSS just before the release step minus RSS after it. In `scoring_tf_only`, torch stayed unloaded, so that profile measured TensorFlow alone.

### TensorFlow scoring (SPAQ, AVA)

**scoring_tf_only**

| Step | Status | s | RSS MB | dRSS MB | Anon MB | File MB | GPU MB | dGPU MB |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| python_start | ok | 0.0 | 16 |  | 10 | 6 | 228 |  |
| import_numpy_pil | ok | 0.278 | 37 | 22 | 19 | 18 | 228 | 0 |
| tf_import | ok | 6.426 | 704 | 667 | 286 | 418 | 228 | 0 |
| tf_gpu_init | ok | 0.478 | 1011 | 307 | 434 | 501 | 323 | 95 |
| musiq_init | ok | 0.185 | 1014 | 3 | 436 | 502 | 323 | 0 |
| spaq_load | ok | 10.576 | 2983 | 1969 | 2404 | 503 | 323 | 0 |
| spaq_infer | ok | 16.051 | 5121 | 2138 | 4363 | 637 | 1743 | 1420 |
| ava_load | ok | 12.575 | 6629 | 1508 | 5872 | 637 | 1743 | 0 |
| ava_infer | ok | 10.441 | 7651 | 1022 | 6894 | 637 | 1861 | 118 |
| release | ok | 0.819 | 7499 | -153 | 6742 | 637 | 1861 | 0 |

### Torch scoring (LIQE, TOPIQ, ARNIQA)

**scoring_torch_only**

| Step | Status | s | RSS MB | dRSS MB | Anon MB | File MB | GPU MB | dGPU MB |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| python_start | ok | 0.0 | 15 |  | 9 | 6 | 228 |  |
| import_numpy_pil | ok | 0.664 | 38 | 22 | 20 | 18 | 228 | 0 |
| torch_import | ok | 4.94 | 510 | 472 | 269 | 241 | 228 | 0 |
| torch_cuda_init | ok | 0.306 | 656 | 146 | 323 | 255 | 337 | 109 |
| liqe_load | ok | 6.938 | 1429 | 773 | 1021 | 330 | 969 | 632 |
| liqe_infer | ok | 0.443 | 1505 | 76 | 1027 | 398 | 1043 | 74 |
| topiq_load | ok | 5.674 | 1650 | 145 | 1100 | 470 | 1151 | 108 |
| topiq_infer | ok | 0.381 | 1707 | 57 | 1141 | 486 | 1603 | 452 |
| arniqa_load | ok | 0.678 | 1844 | 137 | 1278 | 486 | 1605 | 2 |
| arniqa_infer | ok | 0.122 | 1846 | 1 | 1279 | 487 | 1607 | 2 |
| release | ok | 0.409 | 1846 | 0 | 1279 | 487 | 373 | -1234 |

### Production scoring host (all five models, production order)

**scoring_production**

| Step | Status | s | RSS MB | dRSS MB | Anon MB | File MB | GPU MB | dGPU MB |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| python_start | ok | 0.0 | 16 |  | 10 | 6 | 228 |  |
| import_numpy_pil | ok | 0.394 | 38 | 22 | 20 | 18 | 228 | 0 |
| host_create | ok | 5.466 | 917 | 879 | 414 | 504 | 228 | 0 |
| host_load | ok | 26.77 | 6271 | 5353 | 5453 | 741 | 1219 | 991 |
| host_infer | ok | 23.35 | 8530 | 2260 | 7654 | 782 | 3013 | 1794 |
| release | ok | 1.341 | 8531 | 0 | 7654 | 782 | 2797 | -216 |

### Culling (MobileNetV2 on TensorFlow, then OpenCLIP L/14 on torch)

**culling**

| Step | Status | s | RSS MB | dRSS MB | Anon MB | File MB | GPU MB | dGPU MB |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| python_start | ok | 0.0 | 16 |  | 10 | 6 | 228 |  |
| import_numpy_pil | ok | 0.842 | 38 | 22 | 20 | 18 | 228 | 0 |
| tf_import | ok | 11.189 | 682 | 645 | 286 | 396 | 228 | 0 |
| tf_gpu_init | ok | 0.667 | 989 | 307 | 434 | 479 | 323 | 95 |
| mobilenet_load | ok | 3.301 | 1086 | 97 | 487 | 521 | 353 | 30 |
| mobilenet_infer | ok | 17.266 | 1655 | 569 | 933 | 642 | 583 | 230 |
| torch_import | ok | 1.971 | 1946 | 291 | 1068 | 798 | 583 | 0 |
| torch_cuda_init | ok | 0.045 | 1967 | 21 | 1081 | 804 | 597 | 14 |
| l14_load | ok | 9.073 | 5150 | 3183 | 4207 | 861 | 2357 | 1760 |
| l14_infer | ok | 0.263 | 5182 | 32 | 4208 | 892 | 2377 | 20 |
| release | ok | 0.854 | 5182 | 0 | 4208 | 892 | 631 | -1746 |

The remaining profiles (`scoring_torch_first`, `scoring_tf_first`, keywords, localization, species, baseline) regenerate with `step_profile.py --table`. Their end states are in the summary table above. Loading both scoring stacks in either order ends at the same 8.5 GB. The tf-first order reaches a higher transient peak, 9.3 GB VmHWM.

### Mapped CUDA libraries

The production scoring process maps one copy each of cuDNN (6 files) and cuBLAS (2 files), both from the `nvidia/*` pip packages, which TensorFlow and torch share. It maps two copies of `libcudart`: `nvidia/cuda_runtime/lib/libcudart.so.12` and torchvision's bundled `torchvision.libs/libcudart.*.so.12`. File-backed RSS is under 0.9 GB in every profile, so library sharing is not where the memory goes.

## Live trace during the import

Per pipeline phase, grouped over the phase windows read from `GET /api/runs/{id}/stages`. The two windows before 19:23 are left out: the sampler was then following another process.

| Phase | Windows | Samples | RSS MB | Anon MB | File MB | Min VM free MB | GPU MB |
|---|---:|---:|---|---|---|---:|---|
| metadata | 10 | 1089 | 7823–9405 | 7575–8959 | 154–373 | 1894 | 3411–3429 |
| scoring | 10 | 3593 | 8408–9552 | 8184–9229 | 154–370 | 1631 | 3627–4174 |
| culling | 10 | 1245 | 7834–9591 | 7597–9115 | 143–610 | 1787 | 3631–4180 |
| indexing | 1 | 2463 | 8819–8819 | 8582–8582 | 186–186 | 2245 | 4180–4180 |
| keywords | 21 | 10818 | 8005–8708 | 7755–8507 | 78–314 | 1115 | 4057–5233 |
| bird_species | 1 | 2 | 7882–7882 | 7647–7647 | 141–141 | 2884 | 4049–4049 |

- **No phase releases memory.** Metadata, which loads no models of its own, ran at the same 7.8–9.4 GB as scoring. That is the scoring host kept resident in `ScoringRunner.shared_scorer`, with the other phases' models on top.
- **Lowest headroom: 1.1 GB VM free** at 22:08:51 UTC, during keywords for 7118. The WebUI held steady at 8.2 GB then. Another process in the VM took about 1.3 GB and the WebUI's file-backed pages were evicted; I didn't identify which process.
- **Overall peak: 9.67 GB RSS and 6.7 GB GPU** at about 22:55, at the end of keywords for 7118 (773 images).
- **No WebUI restarts** during the trace. Earlier the same day, at the 8 GB VM cap, the kernel's `oom_kill` counter reached 32 and every scoring batch died.

## What this means for the other tracks

These follow from the measurements above. They are inputs to T-2 to T-6, not decisions.

- **T-2 (torch engine):** replacing TF Hub MUSIQ is the largest single lever measured. Torch-only scoring is 1.85 GB against 8.5 GB for production. pyiqa's `musiq-spaq`/`musiq-ava` still need their own memory and parity measurement.
- **T-3 (subprocess split):** freeing memory inside the process doesn't work (0–153 MB), so getting the memory back needs the process to exit. A TF child that ends after its batch would return its ~7 GB; compare total PSS across processes.
- **T-4 (ONNX):** MobileNetV2 itself is small (about 0.7 GB including TF's first inference), but loading it pulls in TensorFlow (about 1 GB for import and GPU init).
- **T-5 (design):** model residency is measured: about 8 GB stays held after a batch until the process restarts. The L/14 culling tower keeps 3.2 GB of host RAM.

## Limitations

- One run per profile, on one machine. Load-step timings include disk-cache effects.
- The per-model steps fed MUSIQ the full 1600 px image, while production feeds it 512 px. MUSIQ builds a multi-scale patch pyramid from its input, so the per-model first-inference figures for SPAQ and AVA may overstate production. The `scoring_production` profile uses the production 512 px input; its 8.5 GB matches the live trace.
- GPU figures are device-wide (`nvidia-smi`). During the step profile the idle WebUI used 228 MB.
- The live trace's RSS is the WebUI process only. The unidentified 1.3 GB at 22:08 was elsewhere in the VM.

## Reproduce

```bash
# step profile (gpu-shell; nothing scoring; WebUI freshly restarted)
MSYS_NO_PATHCONV=1 docker exec -i -w /app -e PYTHONPATH=/app image-scoring-gpu-shell \
    python scripts/research/memory_profile/step_profile.py --out /app/.agent/scratch/memprof/steps
python scripts/research/memory_profile/step_profile.py --table docs/reports/memory-profile-2026-11-29/steps
# live trace summary (Windows host)
python scripts/research/memory_profile/summarize_trace.py docs/reports/memory-profile-2026-11-29/live-webui-trace.tsv \
    --date 2026-11-29 --api http://127.0.0.1:7860 --jobs 7109-7129
```

The live trace is in the first sampler format (time only, no PSS column). The committed `sampler.sh` writes UTC ISO timestamps and PSS.

Related: [timing baseline](timing-baseline-2026-10-18.md) (GPU-allocator peaks), [scoring loop ordering](scoring-loop-ordering-2026-10-05.md), [ONNX feasibility](../planning/models/ONNX_CONVERSION_FEASIBILITY.md). Background on the framework allocators: the PyTorch CUDA memory-management notes and the TensorFlow GPU guide.
