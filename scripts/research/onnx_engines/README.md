# ONNX / OpenVINO / native-Windows engines (af-cbrl3)

T-4 of the research epic #904 ([spec](../../../docs/specs/single-cuda-stack/spec.md)); report:
[onnx-engines-2026-12-06](../../../docs/reports/onnx-engines-2026-12-06.md). Research only:
nothing here is imported by `modules/`. Outputs go to `.agent/scratch/onnx_engines/` (git-ignored).

| File | Runs where | What it does |
|---|---|---|
| `prepare_cohort.py` | `image-scoring-gpu-shell`, nothing scoring | Seeded cohort draw (read-only SQL), the production 512 px scoring inputs and MobileNetV2 inputs, stored scores and embeddings, and the production torch / TF outputs (stages `renditions`, `torch`, `tf`, one process each) |
| `export_torch.py` | Windows, `venvs/export` | Exports TOPIQ, ARNIQA, LIQE (pyiqa `metric.net`, static 1x3x512x512) and scores the cohort with Windows torch |
| `export_mobilenet.py` | Windows, `venvs/tfexport` | Exports the Keras MobileNetV2 (ImageNet, GAP) with tf2onnx |
| `export_musiq.py` | `venvs/tfexport` (`--route tf`) or `venvs/export` (`--route torch`) | Time-boxed MUSIQ attempts: TF Hub SavedModels via tf2onnx, and pyiqa's torch ports via torch.onnx |
| `engine_bench.py` | the venv of the engine under test | One fresh process per engine/EP: working set, private bytes, peak, GPU memory per step, warm latency and per-image outputs |
| `analyze.py` | any venv with numpy | Parity against the production references, control arms, memory and latency tables -> `summary.json` |
| `envs/*.txt` | | `uv pip freeze` of each venv |

## Setup (Windows, uv)

```bash
V=.agent/scratch/onnx_engines/venvs
uv venv --managed-python --python 3.11 $V/export   # also tfexport (3.11); cpu, cuda, dml, ov (3.12)
uv pip install --python $V/export/Scripts/python.exe -r scripts/research/onnx_engines/envs/export.txt \
    --index-url https://download.pytorch.org/whl/cu128 --extra-index-url https://pypi.org/simple
# the ORT venvs: one distribution each, never co-installed
uv pip install --python $V/cuda/Scripts/python.exe -r scripts/research/onnx_engines/envs/cuda.txt
```

## Run order

```bash
# 1. cohort and references (gpu-shell; only while nothing is scoring)
MSYS_NO_PATHCONV=1 docker exec -w /app -e PYTHONPATH=/app image-scoring-gpu-shell bash -lc \
  'python scripts/research/onnx_engines/prepare_cohort.py --stage renditions \
     --ids-from docs/reports/onnx-engines-2026-12-06/cohort.json &&
   for s in torch tf; do python scripts/research/onnx_engines/prepare_cohort.py --stage $s; done'
# 2. exports (Windows; PYTHONIOENCODING=utf-8 avoids a cp1252 crash in the exporter's log)
export PYTHONIOENCODING=utf-8
$V/export/Scripts/python scripts/research/onnx_engines/export_torch.py \
  --cohort .agent/scratch/onnx_engines/cohort --out .agent/scratch/onnx_engines/models
$V/tfexport/Scripts/python scripts/research/onnx_engines/export_mobilenet.py \
  --cohort .agent/scratch/onnx_engines/cohort --out .agent/scratch/onnx_engines/models
# 3. one bench run per engine / EP; every run in the report (bench/<tag>.json):
$V/export/Scripts/python scripts/research/onnx_engines/engine_bench.py --engine torch --device cuda --models topiq arniqa liqe --tag torch-cuda
$V/cuda/Scripts/python scripts/research/onnx_engines/engine_bench.py --engine ort --ep cuda --tag ort-cuda
$V/dml/Scripts/python scripts/research/onnx_engines/engine_bench.py --engine ort --ep dml --dml-device 1 --tag ort-dml-dev1
$V/ov/Scripts/python scripts/research/onnx_engines/engine_bench.py --engine ort --ep ov-cpu --tag ort-ov-cpu
#   torch-cpu       export   --engine torch --device cpu --models topiq arniqa liqe
#   tf-cpu          tfexport --engine tf --models mnv2
#   ort-cpu         cpu      --engine ort --ep cpu            (ort-cpu-noarena: add --no-arena)
#   ort-cuda-noarena / ort-cuda-samearena / ort-cuda-tf32: cuda --ep cuda plus --no-arena /
#                   --cuda-arena same / --cuda-tf32 --models topiq arniqa liqe
#   ort-dml         dml      --engine ort --ep dml            (adapter 0 = Intel iGPU here)
#   ort-ov-igpu     ov       --engine ort --ep ov-igpu
#   LIQE TorchScript graph: export_torch.py --exporter torchscript --models liqe --skip-score
#                   --out .agent/scratch/onnx_engines/models_liqe_ts, then ort-cuda-liqe-ts and
#                   ort-dml-dev1-liqe-ts with --models liqe --models-dir that folder
#   pyiqa MUSIQ:    export_musiq.py --route torch --out .agent/scratch/onnx_engines/models_musiq_torch,
#                   then ort-cuda-musiq / ort-dml-dev1-musiq / ort-cpu-musiq with
#                   --models musiq-spaq-pyiqa musiq-ava-pyiqa --models-dir that folder --limit 50
#   ort-cuda-all6:  copy models/*.onnx and models_musiq_torch/*.onnx into models_all, then
#                   --ep cuda --models topiq arniqa liqe mnv2 musiq-spaq-pyiqa musiq-ava-pyiqa
#                   --models-dir .agent/scratch/onnx_engines/models_all --limit 50
# 4. tables
$V/cpu/Scripts/python scripts/research/onnx_engines/analyze.py --cohort .agent/scratch/onnx_engines/cohort \
  --bench .agent/scratch/onnx_engines/bench --json docs/reports/onnx-engines-2026-12-06/summary.json
```

Notes: DirectML adapter 0 is the Intel iGPU on the laptop, so pass `--dml-device 1` for the
RTX. Keep GPU work serial; run nothing else on the GPU during a bench.
