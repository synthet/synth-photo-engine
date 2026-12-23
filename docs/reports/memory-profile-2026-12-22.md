---
type: Report
title: Memory profile of an import with models released between phases (2026-12-22)
description: A 1,009-image import on the torch-only stack with models released when each phase ends. Peak WebUI RSS 6.9 GB against 9.7 GB on 2026-11-29, at least 4.7 GB of VM memory free against 1.1 GB, and no OOM kill. The run found 577 MB of CLIP left behind by culling, since fixed.
resource: reports/memory-profile-2026-12-22.md
tags: [memory, scoring, culling, torch, wsl, benchmark, report]
timestamp: 2026-12-23T00:30:00Z
okf_version: 0.3
---

# Memory profile of an import with models released between phases (2026-12-22)

T-5 of the [single CUDA stack plan](../specs/single-cuda-stack-impl/tasks.md) (agent-flow `af-vgjkd`), AC-5. It repeats the live trace of the [2026-11-29 profile](memory-profile-2026-11-29.md) with the same [harness](../../scripts/research/memory_profile/README.md). Raw data is in [`memory-profile-2026-12-22/`](memory-profile-2026-12-22/).

## TL;DR

| Whole import | 2026-11-29 | 2026-12-22 | Change |
|---|---:|---:|---:|
| Images | 1,303 | 1,009 | |
| Peak WebUI RSS | 9,672 MB | 6,887 MB | -2,785 MB |
| Lowest VM free memory | 1,115 MB | 4,711 MB | +3,596 MB |
| Peak GPU memory (whole device), see the note | 6,697 MB | 3,913 MB | -2,784 MB |
| WebUI RSS at the end of the trace | 8,835 MB | 4,033 MB | -4,802 MB |
| Processes killed for lack of memory | no WebUI restart in the trace | 0 | |

- **No process was OOM-killed.** The kernel's `oom_kill` counter was 0 before and after, the container's `OOMKilled` flag was false, and the WebUI never restarted.
- **The gain has two causes that this run can't separate:** TensorFlow is gone, and each phase now releases its models.
- **The run found a leak.** Culling left 577 MB of CLIP weights in GPU memory for the rest of the import. The import figures include it; the fix was checked separately.
- **Host RAM is only partly returned** when models are dropped. RSS fell from 2.9 GB to 2.6 GB when the first scoring batch released its models, and it was still 4.0 GB after the import.

The 2026-12-22 column is the second of two runs, which did all scoring, culling, keywords and species. See [Setup](#setup).

**Note on peaks:** the figures are samples taken about once a second, for both dates. The kernel's own peak RSS counter (`VmHWM`) reached 7,017 MB in run 2. In run 1, device-wide GPU memory rose higher, to 7,838 MB, for a reason I couldn't confirm; see [Live trace per phase](#live-trace-per-phase).

## Setup

| Item | Value |
|---|---|
| Machine | Same as 2026-11-29: RTX 4060 Laptop 8 GB, Docker Desktop WSL2 VM capped at 12 GB |
| Code | `d7477a0f` in an [isolated WebUI](../guides/ISOLATED_WEBUI.md) with its own test database, on copies of the photos |
| Software | torch 2.10.0, transformers 5.3.0, no TensorFlow |
| GPU runner | Off, so every model ran on this GPU |
| Images | Two folders of Nikon NEF files, 773 and 236 images |
| Live trace | `sampler.sh`, about one sample every 1.1 s; phase windows from `GET /api/runs/{id}/stages` ([`phase-windows.json`](memory-profile-2026-12-22/phase-windows.json)) |

The import took two runs on the same data:

- **Run 1** (04:07-05:45 UTC): indexing and metadata of the 773-image folder. At 05:01 its jobs failed, because another test run on the machine used the same test database. No memory limit was involved. Localization of the same images then ran in its own automatic jobs, and the data was copied to a separate database.
- **Run 2** (20:06-22:58 UTC): scoring, culling, keywords and species for the 773 images, then every phase for the 236. This run loaded every model in one process.

At the end, all 1,009 images had finished indexing, metadata, scoring and culling.

- **Keywords:** 1,008 done and 1 skipped, because it got a caption but no keyword.
- **Localization:** 996 done and 13 skipped as `disabled`.
- **Species:** 603 done and 190 skipped, 109 for no species match and 81 for no bird box. The other 216 images have no `birds` keyword, so the phase doesn't apply to them.

## Live trace per phase

Ranges are the peaks of the individual windows.

| Phase | Run | Windows | Peak RSS MB | Min VM free MB | Peak GPU MB | 2026-11-29 RSS MB | 2026-11-29 min VM free MB |
|---|---:|---:|---|---:|---|---|---:|
| indexing | 1 | 1 | 380 | 10,190 | 658 | 8,819 | 2,245 |
| indexing | 2 | 1 | 3,287 | 7,282 | 777 | | |
| metadata | 1 | 1 | 504 | 9,986 | 658 | 7,823-9,405 | 1,894 |
| metadata | 2 | 1 | 3,221 | 7,306 | 777 | | |
| localization | 1 | 2 | 2,851-3,107 | 7,400 | 2,734-7,838 | not traced | |
| localization | 2 | 2 | 4,752-4,923 | 5,130 | 2,423 | | |
| scoring | 2 | 2 | 3,473-4,210 | 6,278 | 1,475-2,071 | 8,408-9,552 | 1,631 |
| culling | 2 | 2 | 3,430-4,080 | 6,410 | 1,441-1,475 | 7,834-9,591 | 1,787 |
| keywords | 2 | 2 | 4,863-4,875 | 5,695 | 2,583 | 8,005-8,708 | 1,115 |
| bird_species | 2 | 6 | 5,125-6,887 | 4,711 | 3,913 | 7,882 | 2,884 |

- **Species sets the peak.** Loading BioCLIP 2 raised RSS to 6.9 GB for a short time, then it settled at about 5.1 GB. November's trace has only two samples of this phase.
- **RSS rose over the run.** It was 2.6 GB after the first scoring batch, 3.8 GB after the second and 4.0 GB after the import. In the step profile below, six repeated scoring cycles added nothing, so reloading the same models doesn't explain the rise.
- **Two GPU peaks in run 1 are unexplained.** Device-wide GPU memory rose to 6,117 MB at 05:18-05:21 UTC and to 7,838 MB at 05:27-05:31 UTC, both during localization, while the WebUI's RSS stayed below 2.9 GB. The same phase peaked at 2,423 MB in run 2. The counter covers the whole device, so another program may have caused it. I couldn't confirm that.

## GPU memory after each phase

From the WebUI's own log in run 2 (torch counters for its process only):

| Phase that ended | Reserved before | Reserved after | Still allocated |
|---|---:|---:|---:|
| scoring (773 images) | 1,356 MB | 18 MB | 9 MB |
| culling (773 images) | 652 MB | 650 MB | **586 MB** |
| scoring (236 images) | 1,944 MB | 650 MB | 586 MB |
| keywords | 2,454 MB | 650 MB | 586 MB |
| localization | 2,292 MB | 650 MB | 586 MB |
| bird_species | 3,782 MB | 650 MB | 586 MB |

Each phase released its own models. The 586 MB is the usual 9 MB plus 577 MB of CLIP ViT-B/32. Culling's `clip_quality` score encodes its prompts through the text search's model cache, and nothing cleared that cache.

**Fix (`d1ad367b`):** culling clears the cache when it ends, and the next text search loads CLIP again. The `phase_release` profile now runs that step too:

| Step | Allocated before the release | Allocated after |
|---|---:|---:|
| scoring | 1,068 MB | 9 MB |
| culling (with CLIP) | 595 MB | 9 MB |
| keywords | 1,532 MB | 9 MB |
| bird_species | 1,642 MB | 9 MB |
| scoring, 6 more cycles | 1,069 MB | 9 MB |

The import wasn't repeated on the fix. It should lower GPU use by up to 577 MB from the first culling batch on, but that isn't measured in an import.

## Limitations

- One import, split over two processes. No single process indexed all 1,009 images.
- Fewer images than November (1,009 against 1,303), and different photos. The peaks come from loading models, not from the number of images, but this wasn't tested.
- An idle second WebUI (about 0.7 GB) and two databases ran in the same VM, so the VM free figures are on the cautious side.
- The measured image has transformers 5.3.0. The project has since moved to 5.27.1, which wasn't measured.
- GPU figures in the live trace are device-wide.
- During the import, no two samples were more than 5 seconds apart.
- In `phase-windows.json`, the end of run 1's metadata phase was set by hand to 05:01:37, the time the job failed. The API returned it in local time, before the phase's start.

## Reproduce

```bash
# GPU check of the release path (gpu-shell, nothing scoring)
MSYS_NO_PATHCONV=1 docker exec -i -w /app -e PYTHONPATH=/app image-scoring-gpu-shell \
    python scripts/research/memory_profile/step_profile.py --profiles phase_release --out /app/.agent/scratch/memprof/steps
# whole-trace figures
python scripts/research/memory_profile/summarize_trace.py docs/reports/memory-profile-2026-12-22/live-webui-trace-run2.tsv
```
