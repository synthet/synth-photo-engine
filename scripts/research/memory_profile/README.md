# Memory profile harness (af-7qnf6)

Measures host RAM and VRAM of the WebUI's model stacks. Part of the research epic #904
([spec](../../../docs/specs/single-cuda-stack/spec.md)). Research only: nothing here is
imported by `modules/`.

| File | Runs where | What it does |
|---|---|---|
| `sampler.sh` | inside a container (`image-scoring-webui`) | One TSV line per second for one process: RSS, peak RSS, anonymous, file-backed and shared RSS, VM MemAvailable, mapped TF libraries, device GPU memory. Appends line by line, so a kill loses nothing written. |
| `summarize_trace.py` | Windows host (stdlib only) | Peak RSS / anonymous / file-backed, minimum VM free and peak GPU per pipeline phase window, read from `GET /api/runs/{id}/stages`. Lists real process restarts. |
| `step_profile.py` | `image-scoring-gpu-shell` | Loads each phase's models step by step in a fresh process per profile and records the same counters after every step (`--list` shows the steps). |
| `memlib.py` | anywhere | Parsing and summarising helpers; unit tests in `tests/test_memory_profile.py`. |

## Live trace during a batch

```bash
# start (Git Bash: keep the container paths unmangled)
MSYS_NO_PATHCONV=1 docker exec -d image-scoring-webui sh /app/scripts/research/memory_profile/sampler.sh /app/.agent/scratch/memprof/live.tsv
# summarise while the batch runs or afterwards (Windows host, REST only)
python scripts/research/memory_profile/summarize_trace.py .agent/scratch/memprof/live.tsv \
    --api http://127.0.0.1:7860 --jobs 7109-7119
```

## Step profile

Run only when **nothing is scoring** (no gpu-shell work during scoring), and when the WebUI is
not holding its models: the WebUI keeps them resident after a batch, about 8.5 GB in the VM,
so restart it first (with auto-drive off and the queue empty). A profile is skipped while VM
MemAvailable is below `--min-free-mb` (default 6000), and the child exits itself, with
status `aborted_low_memory`, below `--abort-free-mb` (default 800).

```bash
MSYS_NO_PATHCONV=1 docker exec -i -w /app -e PYTHONPATH=/app image-scoring-gpu-shell \
    python scripts/research/memory_profile/step_profile.py --out /app/.agent/scratch/memprof/steps
```

Each profile writes `<profile>.jsonl`, one line per step; `summary.json` holds the environment
and each profile's exit code. The default input is a synthetic 1600x1067 noise JPEG, since memory
use does not depend on content; pass `--image` to use a real file.
