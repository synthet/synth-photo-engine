# tf_subprocess — TensorFlow models in a separate process (#904 T-3)

Research scripts for agent-flow ticket af-oytce. Report: `docs/reports/tf-subprocess-split-2026-12-07.md`.

| Script | Runs in | What it does |
|---|---|---|
| `split_bench.py` | `image-scoring-gpu-shell` | One arm per process. The parent holds LIQE / TOPIQ / ARNIQA on CUDA; MUSIQ SPAQ / AVA and the culling MobileNetV2 run in a child: `--arm http` (the GPU-runner app from `modules/remote_gpu` on 127.0.0.1:7891 with a TensorFlow-only provider), `--arm spawn` (a `multiprocessing` spawn worker over a Pipe), or `--arm inproc` (everything in one process, as production scoring runs today). `--kill` SIGKILLs the child between two images and mid-request, then respawns it and retries the image. |
| `summarize.py` | any Python 3.10+ | Reads the run files and `run.log` and writes `summary.json`: per-step RSS / PSS / swap of both processes, device VRAM, timing (round trip, child inference, IPC), start-up and its cost per batch size, score differences between runs, kill-test checks, and whether anything else was using the GPU or the VM. |

Inputs: T-2's 512 px production renditions (`.agent/scratch/torch_engine/cohort/renditions`, built by `scripts/research/torch_engine/parity.py`) and the 200 ids in the report folder's `ids.json`.

The runner binds loopback without a token and never reads `secrets.json`; the client has no retries and no fallback, so nothing reaches a configured remote runner. No real out-of-memory condition is provoked: the kill test sends SIGKILL, the signal the kernel OOM killer uses.

Run the arms one after another on an otherwise idle GPU and VM (the driver used for the report waited for 10 idle minutes first):

```bash
for a in "inproc --tag r1" "inproc --tag r2" spawn http "spawn --kill" "http --kill"; do
  python scripts/research/tf_subprocess/split_bench.py --arm $a --out .agent/scratch/tf_subprocess/runs
done
python scripts/research/tf_subprocess/summarize.py --runs .agent/scratch/tf_subprocess/runs --out docs/reports/tf-subprocess-split-2026-12-07/summary.json
```

`summarize.py` judges parent survival in the kill test from the run rows (the parent must write its last step). The committed driver log, `runs/run_log.txt`, has start, end and gate times only: its `rc=` values are the exit status of `date`, not of the runs. To rebuild the committed summary, pass `--runs docs/reports/tf-subprocess-split-2026-12-07/runs`.
