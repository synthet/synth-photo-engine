---
type: Report
title: TensorFlow models in a separate process (2026-12-07)
description: "#904 T-3: MUSIQ SPAQ / AVA and the culling MobileNetV2 moved into a child process (the GPU-runner app on loopback, or a spawn worker) while LIQE / TOPIQ / ARNIQA stay on CUDA in the parent. Per-process memory, two CUDA contexts, IPC and start-up cost, and a SIGKILL test of parent survival and resume, against today's single process."
resource: reports/tf-subprocess-split-2026-12-07.md
tags: [scoring, musiq, tensorflow, torch, memory, gpu-runner, research, report]
timestamp: 2026-12-08T02:40:00Z
okf_version: 0.2
---

# TensorFlow models in a separate process (2026-12-07)

Epic [#904](https://github.com/synthet/image-scoring-pipeline/issues/904), task T-3 (agent-flow `af-oytce`), criterion AC-3 of the [research spec](../specs/single-cuda-stack/spec.md). Research only: nothing under `modules/`, config or the database changes.

## TL;DR

- **Splitting does not save memory; it makes the TensorFlow part disposable.** With both processes alive the total is **9.25–9.30 GB PSS**, about **0.45 GB more** than one process holding everything (8.74–8.85 GB). The parent stays at **1.6–1.7 GB**. The child holds 7.5–7.7 GB, and when it exits the VM gets **6.2–6.3 GB back** (MemAvailable 3.4–3.5 GB → 9.7–9.8 GB). A single process cannot do that ([T-1](memory-profile-2026-11-29.md): unloading frees almost nothing).
- **Two CUDA contexts fit easily on the 8 GB card**: 3,095 MB device memory with both processes, against 3,003 MB for one process, so the second context costs **about 90 MB**. The child's 1,622 MB goes back to the device when it exits.
- **The parent survives a killed child and resumes.** In both arms, SIGKILL between two images and in the middle of a request left the parent running. It started a new child (32–41 s), retried the one interrupted image, scored every image exactly once and ran on to its last step.
- **IPC is cheap for a pipe and noticeable for HTTP.** A spawn worker adds **0.28 ms** per image. The GPU-runner app adds **about 47 ms** per image on top of the model time it reports, and the 18.4 MB culling batch takes **161–173 ms** against 85–102 ms in-process.
- **Per image, the split arms were not slower.** In the split runs, the TF models and the torch scorers were each faster than in the single process: the sum of medians was **159 ms (spawn)** and **189 ms (HTTP)** against **198–206 ms**. This was measured, but why it happens was not; see Limits.
- **Start-up is the real cost: 37–43 s per child** (load plus first request). Spread over a batch, that is about 0.2 s per image for 200 images and about 0.04 s for 1,000. A new child per small batch does not pay; one child per phase or per run does.
- **Scores barely move.** TF Hub SPAQ is not bit-stable across processes: two in-process runs differ by up to 0.030 points of 100 (median 0.005). The spawn child differs from in-process by up to 0.034–0.035 (median 0.005), the same order; AVA by under 0.001 in every arm. Torch scores are identical.

## Setup

| Item | Value |
|---|---|
| Photos | 200 photos: the first 200 of the random stratum of T-2's cohort ([ids.json](tf-subprocess-split-2026-12-07/ids.json)). Input is T-2's production 512 px scoring rendition per photo. |
| Parent | LIQE, TOPIQ and ARNIQA (`modules.liqe` / `topiq` / `arniqa`) on CUDA, warmed with one image before the child starts, so the second CUDA context is real. |
| Child | MUSIQ SPAQ and AVA (TF Hub, through `MultiModelMUSIQ`) and the culling MobileNetV2 (`ClusteringEngine`), all TensorFlow; `torch` is never imported in the child (checked with `sys.modules` and the mapped libraries). TF memory growth is on. |
| Arm `http` | The GPU-runner app (`modules.remote_gpu.server.create_app`) on 127.0.0.1, with a provider whose scoring host loads only SPAQ and AVA. The parent calls it with `GpuRunnerClient` (no retries, no fallback chain). The shipped runner moves every scorer, not only the TensorFlow ones. Its scores come back rounded to 2 places. |
| Arm `spawn` | A `multiprocessing` spawn worker that gets image paths and batches over a Pipe. |
| Control `inproc` | Every model in one process, TF loaded first as production scoring does. Run twice to measure the spread between processes. |
| Kill test | Same arms with `--kill`: SIGKILL to the child between image 20 and 21, and 10 ms after sending image 40. SIGKILL is the signal the kernel OOM killer sends; no real out-of-memory condition was provoked. |
| Work per run | 200 images (TF then torch, one at a time), then 6 MobileNetV2 calls on a 32×224×224×3 float32 batch (18.4 MB). |
| Memory | Per process, from `/proc/<pid>/smaps_rollup` and `status`, at each step and once a second. Device VRAM from `nvidia-smi`, with the GPU used by these processes only. |
| Machine | 8 GB laptop GPU, Docker Desktop VM with 11.7 GB RAM, `image-scoring-gpu-shell` (TF 2.21, torch 2.10). |
| Isolation | Each run waited until the GPU and the VM had been idle for 2–10 minutes in a row. Every run started at 228 MB device memory and 10.9–11.1 GB available. An earlier set of runs overlapped another GPU job and was discarded. |

## Memory per process

PSS splits shared pages between the processes that map them, so the PSS total is the fair comparison. Values in MB after 200 images, both processes alive.

| Run | Parent RSS | Parent PSS | Child RSS | Child PSS | **Total PSS** | Peak total PSS | Lowest MemAvailable |
|---|---|---|---|---|---|---|---|
| inproc r1 | 8866 | 8854 | – | – | **8854** | 8854 | 2752 |
| inproc r2 | 8753 | 8741 | – | – | **8741** | 8742 | 2872 |
| spawn | 1796 | 1705 | 7633 | 7544 | **9249** | 9249 | 2594 |
| http | 1738 | 1640 | 7757 | 7660 | **9300** | 9456 | 2502 |
| spawn, kill test | 1722 | 1619 | 7814 | 7711 | **9330** | 9425 | 2548 |
| http, kill test | 1613 | 1519 | 7844 | 7751 | **9270** | 9395 | 2622 |

- **The split costs about 0.45 GB** of total PSS: the child carries its own Python, CUDA runtime and cuDNN, about 0.5 GB that the single process shares.
- **The parent is the torch-only process of [T-2](torch-engine-parity-2026-12-07.md)** (1.6–1.8 GB), and stays there. Building `MultiModelMUSIQ(skip_gpu=True)` in the parent, as the remote scoring host does, did not import TensorFlow (no `libtensorflow` mapped afterwards).
- **When the child exits, the memory comes back**: MemAvailable rose by 6274 MB (spawn) and 6234 MB (http) within 5 s. The single process ends its run still holding 7811 MB.
- **Swap:** none in five of the six runs, and none in any child. In the HTTP kill test, 118–175 MB of the parent was swapped out while the first child loaded (lowest MemAvailable 2.6 GB). Its memory rows read slightly low for that reason; the plain HTTP run had no swap.
- **Headroom:** every run, including the single process, drops to 2.5–2.9 GB available in an 11.7 GB VM. Splitting does not change the peak; it changes what can be given back between phases.

## VRAM with two CUDA contexts

Device memory used (MB), with nothing else on the GPU.

| Step | inproc (r1) | spawn | http |
|---|---|---|---|
| Idle | 228 | 228 | 228 |
| TF loaded / torch loaded in the parent | 353 (TF) | 1413 | 1413 |
| Everything loaded, first image done | 2941 | 3033 | 3033 |
| After 200 images and the culling batches | 3003 | 3095 | 3095 |
| Child exited | – | 1473 | 1473 |

Two contexts use 92 MB more than one. The child's share (1622 MB) is released when it exits. With TF memory growth on, both processes together stay under 3.1 GB of the 8 GB card.

## Time per image

Medians over images 4–200 (the first three are warm-up), in ms. *TF model time* is the time the child reports for the two MUSIQ calls; *IPC* is round trip minus that. For HTTP the runner reports its model time itself, so its IPC also covers the multipart upload, writing the file and the runner's request handling.

| Run | TF round trip | TF model time | IPC (p50 / p90) | Torch scorers | Sum | 18.4 MB culling batch (warm p50) |
|---|---|---|---|---|---|---|
| inproc r1 | 98.96 | 98.96 | 0 / 0 | 106.74 | 206 | 84.78 |
| inproc r2 | 93.98 | 93.98 | 0 / 0 | 104.06 | 198 | 101.53 |
| spawn | 78.83 | 78.57 | 0.28 / 0.36 | 80.18 | 159 | 97.14 |
| http | 111.99 | 62 | 47.45 / 54.26 | 76.56 | 189 | 172.74 |
| spawn, kill test | 71.02 | 70.75 | 0.28 / 0.37 | 75.46 | 146 | 242.77 |
| http, kill test | 107.31 | 60 | 45.93 / 52.45 | 73.25 | 181 | 160.78 |

- **Pipe IPC is negligible** (0.28 ms per image). **HTTP IPC is about 47 ms** per image, plus about 70 ms for an 18.4 MB culling batch.
- **Both frameworks ran faster in the split runs**: the spawn child's TF round trip was 71–79 ms against 94–99 ms in-process (the HTTP runner reports 60–62 ms of model time), and torch 73–80 ms against 104–107 ms. This was measured and repeated across four split runs and two single-process runs, but not explained. The likely cause is TF and torch competing for CPU threads and GPU streams inside one process, but nothing here tested that.
- The culling batch has 5 warm repeats per run, so its medians are rough; the 243 ms in the spawn kill test is one slow run.

## Start-up

| Run | Child ready | First request | Total | Respawn after kill |
|---|---|---|---|---|
| spawn | 26.152 s (models load) | 16.663 s (warm-up) | 42.81 s | 40.7 s, 39.1 s |
| http | 1.543 s (`/healthz`) | 35.25 s (lazy model load and warm-up) | 36.79 s | 32.2 s, 32.8 s |
| inproc | TF load 41.007 s / 24.218 s | | | – |

The runner answers `/healthz` in 1.5 s but loads its models on the first scoring request, so "ready" is not "warm". The first MobileNetV2 call takes another 14–22 s in every arm (in-process too).

Start-up spread over a batch, in seconds per image (start-up ÷ batch size, `startup_s_per_image` in the summary). The HTTP arm also adds about 13 ms per image to the round trip; the spawn arm's round trip was faster than in-process.

| Batch size | 1 | 10 | 50 | 200 | 1,000 |
|---|---|---|---|---|---|
| spawn | 42.815 | 4.281 | 0.856 | 0.214 | 0.043 |
| http | 36.793 | 3.679 | 0.736 | 0.184 | 0.037 |

A child per batch only pays for batches of several thousand images. A child that lives for a whole phase (or a whole run) pays the 37–43 s once.

## Kill test: parent survival and resume

| Check | spawn | http |
|---|---|---|
| Parent ran on to its last step after both kills | yes | yes |
| Error the parent saw, kill between images | `BrokenPipeError` | `RemoteGpuUnavailable` ("unreachable") |
| Error the parent saw, kill mid-request | `EOFError` | `RemoteGpuAmbiguous` (connection reset) |
| Children started (first + respawns) | 3 | 3 |
| Images retried | 2 (one per kill) | 2 (one per kill) |
| Every image scored exactly once | yes (200 rows) | yes (200 rows) |
| Max SPAQ / AVA difference from inproc r1 (between two in-process runs: 0.030418 / 0.001007) | 0.035069 / 0.000845 | 0.04 / 0.01 (rounded to 2 places) |
| **Pass** | **yes** | **yes** |

The parent kept its torch models and its place in the list. It started a new child, retried only the image that was in flight, and carried on. One design point: the shipped client treats a connection reset mid-request as `RemoteGpuAmbiguous` ("may still be running; never replay"), which is right for a runner on another machine. For a local child that is known to be dead, replaying the image is safe, because scoring writes nothing in the child (`write_metadata=False`). A local-child design needs that rule of its own.

## Scores

| Comparison | SPAQ max / median | AVA max / median | LIQE, TOPIQ, ARNIQA |
|---|---|---|---|
| inproc r1 vs inproc r2 (spread between processes) | 0.030418 / 0.005478 | 0.001007 / 0.000188 | 0 |
| spawn vs inproc r1 | 0.034019 / 0.005157 | 0.000845 / 0.000184 | 0 |
| spawn kill test vs inproc r1 | 0.035069 / 0.004898 | 0.000845 / 0.000186 | 0 |
| http vs inproc r1 rounded to 2 places | 0.04 / 0.01 | 0.01 / 0 | 0 |

TF Hub SPAQ differs by up to 0.03 points (of 100) between two processes on the same inputs; AVA by 0.001. The spawn arms differ from inproc r1 by slightly more at the maximum (0.034–0.035) and the same at the median (0.005), which is the same order of variation, not a shift. The HTTP figures add the runner's rounding to 2 places (steps of 0.01). T-2's run of the same photos differs from inproc r1 by up to 0.039 (SPAQ), the same order. T-2's finding that both engines are deterministic holds within one process; across processes TF Hub has this small spread, which is two orders of magnitude below the 1.02-point TF/torch difference T-2 measured.

## Limits

- 200 photos, one image at a time, one machine (8 GB laptop GPU, 11.7 GB VM). Batching or a busier pipeline could shift the per-image numbers.
- The SIGKILL is a stand-in for the OOM killer. A real OOM also puts the VM under memory pressure first, which can slow the parent before the kill.
- Why both frameworks run faster in separate processes was not investigated.
- The culling numbers come from 5 warm repeats per run.
- The HTTP arm ran a TF-only provider; the shipped GPU runner loads every scorer, which would make its child larger and the parent smaller still.
- **The driver did not record exit codes.** Its log line read `$?` after `$(date …)`, so every `rc=0` in `runs/run_log.txt` is the exit status of `date`. Parent survival is judged from the run rows instead: in both kill tests the parent wrote image rows after each kill and then its last step (after the culling batches and the child's exit).
- Another session's container was alive but idle on the GPU (228 MB) during the two in-process controls. Their traces show no contention, so the controls stand.

## What this means for T-5 / T-6

- **For memory, a split is worth having only if the child is shut down between phases.** It never lowers the peak, so it does not replace moving MUSIQ to torch ([T-2](torch-engine-parity-2026-12-07.md)), which drops the whole TensorFlow share.
- **If TensorFlow stays**, the cheaper design is a spawn worker held for a whole phase: 0.3 ms IPC, 40 s start-up once, and crash isolation. The loopback GPU runner already exists and passes the same kill test, at about 47 ms extra per image.
- **A local-child resume rule is needed** (replay the in-flight image when the child is known dead), rather than the remote "ambiguous, do not replay" rule.

## Reproduce

Scripts: [`scripts/research/tf_subprocess/`](../../scripts/research/tf_subprocess/README.md). Data: [summary.json](tf-subprocess-split-2026-12-07/summary.json) and the raw step, image and per-second rows in [runs/](tf-subprocess-split-2026-12-07/runs/) (ids and numbers only), with the driver's log as `runs/run_log.txt` (start, end and idle-gate times; its `rc=` values are not exit codes, see Limits). Rebuild the summary with `python scripts/research/tf_subprocess/summarize.py --runs docs/reports/tf-subprocess-split-2026-12-07/runs --out <file>`.
