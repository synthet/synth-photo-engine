# torch_engine: pyiqa MUSIQ vs TF Hub MUSIQ (#904 T-2)

Research scripts for agent-flow `af-ihsm8`. Not wired into production. Report: [docs/reports/torch-engine-parity-2026-12-07.md](../../../docs/reports/torch-engine-parity-2026-12-07.md).

| File | Runs in | What it does |
|---|---|---|
| `parity.py` | gpu-shell | Stages `draw` (cohort: the 170 timing-baseline ids plus N random, or `--ids-from` a committed cohort.json), `renditions` (production 512 px scoring inputs: the embedded JPEG of a RAW, then the pad), `verify` (compares them with the input hashes the pipeline recorded), `tf` (TF Hub SPAQ/AVA), `torch` (pyiqa SPAQ/AVA plus LIQE/TOPIQ/ARNIQA). Each stage runs in its own process and resumes. |
| `analyze.py` | `collect`: gpu-shell (reads stored scores); `report`: anywhere `modules` imports | Builds the committable `scores.json` (no paths), then per-model Spearman / MAE, composite and rating deltas through `modules.score_normalization.compute_all`, re-anchoring on a held-out half, noise floor and the stored-value control. |
| `mem_profile.py` | gpu-shell | T-1's step profiler plus a `scoring_torch_musiq` profile; reruns `scoring_torch_only` as the control. |
| `mnv2_port.py` | any torch + onnx2torch env | Converts T-4's MobileNetV2 ONNX export to torch and compares embeddings with production TF on T-4's cohort. Its inputs (`mnv2.onnx`, `mnv2_input.npy`, `gpushell_tf_mnv2.npy`) come from `scripts/research/onnx_engines/` in PR #916. |

Run order (gpu-shell, nothing scoring; outputs in `.agent/scratch/torch_engine/`, git-ignored):

```bash
python scripts/research/torch_engine/parity.py --stage draw --ids-from docs/reports/torch-engine-parity-2026-12-07/cohort.json
for s in renditions verify tf torch; do python scripts/research/torch_engine/parity.py --stage $s || break; done
python scripts/research/torch_engine/analyze.py collect --scores <dir>/scores.json
python scripts/research/torch_engine/analyze.py report --scores <dir>/scores.json --json <dir>/summary.json
python scripts/research/torch_engine/mem_profile.py --out .agent/scratch/torch_engine/memory
```

For 1,170 photos on the laptop, renditions take about 11 minutes with `--workers 4`, and TF and torch scoring about 3 and 5 minutes.
