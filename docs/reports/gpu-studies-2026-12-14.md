---
type: Report
title: GPU studies on the RTX 3070 host — batch size and half precision for the torch scoring stack (2026-12-14)
description: "Study A: batching the 5-model torch scoring stack at 8 photos makes it 1.47x faster in fp32 with scores equal to batch 1 within 0.00035; fp16 autocast plus batch 8 makes it 2.34x faster. Study B: fp16 autocast alone gives no speed-up except on LIQE (1.6x) and keeps Spearman >= 0.9998 against fp32; bf16 is slower and drifts more."
resource: reports/gpu-studies-2026-12-14.md
tags: [scoring, torch, vram, performance, gpu, batching, precision, research, report]
timestamp: 2026-12-14T21:30:00Z
okf_version: 0.2
---

# GPU studies on the RTX 3070 host: batch size and half precision (2026-12-14)

Research only: nothing under `modules/`, config or the database changes. Ticket `af-fdat7`.

The runs used the `image-scoring-gpu-shell` container on an RTX 3070 (8 GB), torch 2.10.0+cu128 and pyiqa 0.1.16, with the GPU runner container idle beside it. They follow [gpu-experiments-2026-12-14](gpu-experiments-2026-12-14.md), whose Exp 1C batch-1 latencies (15–20 ms per model) these runs reproduce (13.5–18.1 ms).

Today the pipeline scores one photo at a time in fp32 (`modules/liqe.py`, `modules/topiq.py`, `modules/arniqa.py`, `modules/engines/musiq_pyiqa.py` call the pyiqa metric once per image). These studies measure what batching and half precision would change.

Result files and the script are in [gpu-studies-2026-12-14/](gpu-studies-2026-12-14/).

## TL;DR

- **Batching is the safe win.** The 5-model stack (LIQE, TOPIQ-NR, ARNIQA, MUSIQ-SPAQ, MUSIQ-AVA) takes 83.4 ms per photo at batch 1 and 56.9 ms at batch 8 in fp32: **1.47x faster**. Batched scores equal batch-1 scores within 0.00035 on every model. Most of the gain is reached by batch 4; batch 32 adds 6% over batch 8 for up to 3.2x the VRAM.
- **fp16 autocast alone does nothing, except on LIQE.** At batch 1 the stack takes 82.7 ms (fp32 85.7 ms in the same repeats). LIQE drops from 18.0 to 11.3 ms; TOPIQ-NR and both MUSIQ get 0.5–2 ms slower.
- **fp16 autocast plus batching compounds: 35.7 ms per photo at batch 8, 2.34x faster than today.** The cost is small score drift: Spearman against fp32 at batch 1 is at least 0.99985 on every model. The largest absolute shift is MUSIQ-SPAQ (up to 0.053 at batch 1, plus up to 0.063 from batching, on a 49–78 scale).
- **bf16 is not worth it:** no faster than fp32 on the stack (86.9 ms) and about 9–20x the fp16 drift (MUSIQ-SPAQ up to 0.47).
- **VRAM is not the limit at batch 8:** the largest single-model peak is 1,480 MiB (LIQE, fp16); in fp32 it is 1,427 MiB (TOPIQ-NR). At batch 32, TOPIQ-NR peaks at 4,605 MiB.

## Sample and method

- **Photos:** 60 JPEGs from the local library: 40 camera photos (32 landscape, 6 portrait, 2 square) and 20 drone photos (8 landscape, 12 portrait). They were picked at even steps through the sorted file list. Per-photo metadata is in `meta.json`.
- **Input:** each photo was converted to the pipeline's current scoring input: inside-fit to a 512 px long edge, padded to a black 512 px square, JPEG q85. The 60 squares were decoded once and moved to the GPU as one tensor, so the timings measure GPU work only: no file decoding and no host-to-device copy.
- **Precision:** `torch.autocast` with fp16 or bf16 around the metric call. The model weights stay fp32. This is not `model.half()`.
- **Study B:** batch 1. Each precision scored all 60 photos three times after one warm-up photo; the table gives the median of the three per-photo means. Agreement is against the fp32 scores.
- **Study A:** batch sizes 1, 2, 4, 8, 16 and 32, in fp32 and fp16 autocast. One warm-up batch at each size, then one timed pass over all 60 photos. Peak VRAM is `torch.cuda.max_memory_allocated()` during that pass. Agreement is against batch 1 at the same precision.
- Each model ran in its own process. Every run exited 0, and no run produced a NaN or ran out of memory.

## Study A: batch size

Throughput in photos per second (peak VRAM in MiB):

| Model | fp32 b1 | fp32 b4 | fp32 b8 | fp32 b32 | fp16 b1 | fp16 b4 | fp16 b8 | fp16 b32 |
|---|---|---|---|---|---|---|---|---|
| LIQE | 55.7 (836) | 61.8 (1033) | 62.3 (1298) | 64.7 (2882) | 108.0 (1022) | 136.7 (1214) | 140.6 (1480) | 150.0 (2882) |
| TOPIQ-NR | 57.3 (481) | 85.2 (895) | 89.0 (1427) | 95.4 (4605) | 47.2 (530) | 136.4 (761) | 159.6 (1074) | 174.1 (2922) |
| ARNIQA | 74.0 (334) | 112.6 (501) | 116.2 (724) | 127.7 (2062) | 69.7 (358) | 202.8 (447) | 208.6 (564) | 236.9 (1230) |
| MUSIQ-SPAQ | 59.2 (397) | 91.1 (711) | 95.5 (1129) | 100.5 (3636) | 50.1 (464) | 104.1 (818) | 117.1 (1292) | 120.9 (4086) |
| MUSIQ-AVA | 56.8 (397) | 90.6 (711) | 95.3 (1129) | 100.0 (3636) | 49.0 (464) | 105.9 (818) | 111.7 (1292) | 121.8 (4086) |

The 5-model stack, summing per-photo time over the models:

| Batch | fp32 ms/photo | fp32 speed-up | fp16 ms/photo | fp16 speed-up vs fp32 b1 |
|---|---|---|---|---|
| 1 | 83.4 | 1.00x | 85.1 | 0.98x |
| 2 | 65.2 | 1.28x | 52.1 | 1.60x |
| 4 | 58.8 | 1.42x | 38.6 | 2.16x |
| 8 | 56.9 | 1.47x | 35.7 | 2.34x |
| 16 | 55.1 | 1.51x | 34.4 | 2.42x |
| 32 | 53.7 | 1.55x | 33.1 | 2.52x |

Largest absolute score difference between batched and batch-1 scores, at any batch size:

| Model | fp32 | fp16 | Score range (fp32) |
|---|---|---|---|
| LIQE | 0.000003 | 0.0106 | 1.34–5.00 |
| TOPIQ-NR | 0.00034 | 0.00049 | 0.44–0.74 |
| ARNIQA | 0.00033 | 0.00032 | 0.55–0.76 |
| MUSIQ-SPAQ | 0.00005 | 0.0625 | 49.3–78.2 |
| MUSIQ-AVA | 0.000002 | 0.0015 | 4.32–5.92 |

## Study B: precision at batch 1

| Model | fp32 ms | fp16 ms | bf16 ms | fp16 Spearman | fp16 max abs | bf16 Spearman | bf16 max abs |
|---|---|---|---|---|---|---|---|
| LIQE | 17.98 | 11.25 | 10.21 | 0.99989 | 0.0058 | 0.99799 | 0.0523 |
| TOPIQ-NR | 17.82 | 18.36 | 20.04 | 0.99993 | 0.00085 | 0.99716 | 0.0083 |
| ARNIQA | 14.60 | 13.87 | 17.13 | 0.99985 | 0.00061 | 0.99673 | 0.0062 |
| MUSIQ-SPAQ | 18.07 | 20.01 | 18.75 | 0.99990 | 0.0528 | 0.99886 | 0.4680 |
| MUSIQ-AVA | 17.27 | 19.20 | 20.81 | 1.00000 | 0.0011 | 0.99961 | 0.0221 |

Each precision gave identical scores across its three repeats (max difference 0.0). Under autocast, peak VRAM at batch 1 rose by 24–186 MiB, because fp16 copies of the weights are cached next to the fp32 ones.

## Limits

- **GPU time only.** Photos were decoded once ahead of time, and the tensors already sat on the GPU. In the pipeline, decoding and the per-photo path-to-tensor step add time that batching does not remove. So the end-to-end speed-up will be smaller than these ratios.
- **Batching needs equal-size inputs.** The square 512 px input allows it today. The inside-fit input that #570 compared would need padding or grouping by size.
- **fp16 batched against fp32 batch 1 was not measured directly.** Its drift is at most the sum of the two measured drifts, for example at most 0.115 for MUSIQ-SPAQ.
- **Agreement is measured on scores, not decisions.** Spearman and absolute differences were measured; whether any keep/cull or rating threshold flips was not checked, because this host's database is empty.
- **One GPU, 60 photos, one pass per batch size.** The RTX 3070 has fp16 tensor cores; other GPUs will give other ratios. Study A timings come from a single pass; Study B's median of three shows the repeat spread is small (A's batch-1 numbers are within 1.2 ms of B's).

## Open questions for the owner

- Whether to batch the torch scorers (fp32, batch 4–8): same scores, about 1.4x faster GPU time. This is a code change in the scoring engines and needs a ticket.
- Whether the fp16 drift is acceptable for a further 1.6x on top. If not, LIQE alone could use fp16: it is the one model where autocast pays off at batch 1.

## Related

- [gpu-experiments-2026-12-14](gpu-experiments-2026-12-14.md): empty_cache cost, VRAM release, per-model profiles, #570 input variants.
