# Scoring loop-order benchmark (#904 T-5)

Research harness for [docs/reports/scoring-design-2026-12-08.md](../../../docs/reports/scoring-design-2026-12-08.md). It changes nothing under `modules/`, config or the database. Scores go to a JSONL ledger.

- `design_bench.py`: one run per process, inside `image-scoring-gpu-shell`. The designs are `--design image|micro --k K|model|model-unload`; `--kill-after N` and `--resume --ledger <name>` run the kill test; `--phases [--release]` and `--overlap` cover the rest. It imports `Recorder` and the memory probes from `../tf_subprocess/split_bench.py`. By default it reads T-2's 512 px renditions and T-3's 200 ids.
- `run_all.sh`: the driver used for the report. Three interleaved repeats of each design, then the kill tests, phases and overlap, each run gated on an idle GPU (under 700 MB) and VM (over 9.5 GB free). It writes to `.agent/scratch/scoring_design/`, and `run.log` records each run's real exit code.
- `summarize.py`: plain Python on the host. It turns the runs and the log into `summary.json`.

Run it from the repository root:

```bash
docker exec -d image-scoring-gpu-shell bash /app/scripts/research/scoring_design/run_all.sh
python scripts/research/scoring_design/summarize.py --runs .agent/scratch/scoring_design/runs \
  --log .agent/scratch/scoring_design/run.log --out summary.json
```

From Git Bash on Windows, prefix `docker exec` with `MSYS_NO_PATHCONV=1`.
