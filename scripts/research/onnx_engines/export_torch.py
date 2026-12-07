"""Export the pyiqa scoring networks to ONNX and score the cohort with Windows torch (af-cbrl3).

Run in the export venv (torch 2.10.0+cu128, pyiqa 0.1.16, pinned in envs/export.txt):

    venvs/export/Scripts/python scripts/research/onnx_engines/export_torch.py \
        --cohort .agent/scratch/onnx_engines/cohort --out .agent/scratch/onnx_engines/models

Production scoring hands every model the same 512x512 padded JPEG (pipeline
_prepare_registry_inputs -> MultiModelMUSIQ.preprocess_image), and the wrappers in
modules/{liqe,topiq,arniqa}.py only call TF.to_tensor on it (no resize below their max
dimension). So each graph is exported with a static 1x3x512x512 input in [0, 1], wrapping
metric.net exactly as pyiqa's InferenceModel.forward calls it. Pre-processing (decode,
to_tensor) stays outside the graph and is shared by every arm.

Writes <out>/<model>.onnx, <out>/export.json (exporter, opset, outcome per model) and
<cohort>/windows_torch_scores.json (the torch reference for the ONNX arms).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import platform
import sys
import time
import traceback
from pathlib import Path

import torch
from PIL import Image

MODELS = {"topiq": "topiq_nr", "arniqa": "arniqa", "liqe": "liqe"}
SIZE = 512


class NetOnly(torch.nn.Module):
    """metric.net as InferenceModel.forward calls it, returning a (1,) score tensor."""

    def __init__(self, net: torch.nn.Module) -> None:
        super().__init__()
        self.net = net

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x).reshape(-1)


def load_tensor(path: Path) -> torch.Tensor:
    from torchvision.transforms import functional as TF

    return TF.to_tensor(Image.open(path).convert("RGB")).unsqueeze(0)


def create_metric(name: str, device: str):
    import pyiqa

    with contextlib.redirect_stdout(io.StringIO()):
        return pyiqa.create_metric(MODELS[name], device=device)


class ScriptedLinear(torch.nn.Module):
    """Plain-parameter copy of ARNIQA's TorchScript (sk2torch) linear regressor.

    The scripted regressor is not a traceable submodule and holds its weights as plain tensors,
    so neither ONNX exporter accepts it. Its maths is one affine map; prepare_for_export checks
    the copy against the original before export.
    """

    def __init__(self, scripted: torch.nn.Module) -> None:
        super().__init__()
        state = dict(scripted.state_dict())
        self.weight = torch.nn.Parameter(state["weights"].detach().clone(), requires_grad=False)
        self.bias = torch.nn.Parameter(state["biases"].detach().clone(), requires_grad=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return x @ self.weight.t() + self.bias


def prepare_for_export(name: str, net: torch.nn.Module) -> dict:
    """Make the network traceable without changing its maths; return what was changed."""
    for p in net.parameters():
        p.requires_grad_(False)
    if name == "liqe":
        # Cached prompt features are a plain attribute computed with grad on; detaching keeps
        # the values and lets the TorchScript exporter fold them as constants.
        net.text_features = net.text_features.detach()
        return {"text_features_detached": True}
    if name != "arniqa":
        return {}
    scripted = net.regressor
    copy = ScriptedLinear(scripted)
    feats = torch.randn(64, net.feat_dim * 2, generator=torch.Generator().manual_seed(0))
    with torch.no_grad():
        diff = float((scripted(feats).reshape(-1) - copy(feats).reshape(-1)).abs().max())
    if diff > 1e-5:
        raise RuntimeError(f"regressor copy differs from the scripted original by {diff}")
    net.regressor = copy
    return {"regressor_replaced": "sk2torch TorchLinearRegression -> ScriptedLinear",
            "regressor_copy_max_abs_diff": diff}


def export_order(name: str, exporter: str) -> tuple[bool, ...]:
    """Exporters to try, as dynamo flags. 'auto' reproduces the report: LIQE via dynamo (the
    graph benchmarked), the others TorchScript first."""
    if exporter == "dynamo" or (exporter == "auto" and name == "liqe"):
        return (True,)
    if exporter == "torchscript":
        return (False,)
    return (False, True)


def export_one(name: str, out: Path, opset: int, sample: torch.Tensor, exporter: str = "auto") -> dict:
    order = export_order(name, exporter)
    metric = create_metric(name, "cpu")
    changes = prepare_for_export(name, metric.net)
    wrapper = NetOnly(metric.net).eval()
    path = out / f"{name}.onnx"
    info = {"model": name, "pyiqa_metric": MODELS[name], "opset_requested": opset,
            "input": [1, 3, SIZE, SIZE], **changes}
    for dynamo in order:
        try:
            t0 = time.perf_counter()
            with torch.no_grad():
                torch.onnx.export(wrapper, (sample,), str(path), input_names=["image"],
                                  output_names=["score"], opset_version=opset, dynamo=dynamo,
                                  external_data=False)
            import onnx

            proto = onnx.load(str(path), load_external_data=False)
            info.update(exportable=True, exporter="dynamo" if dynamo else "torchscript",
                        export_s=round(time.perf_counter() - t0, 1),
                        bytes=sum(f.stat().st_size for f in out.glob(f"{name}.onnx*")),
                        opset=max(o.version for o in proto.opset_import if o.domain in ("", "ai.onnx")),
                        nodes=len(proto.graph.node))
            with torch.no_grad():
                info["torch_cpu_sample_score"] = float(wrapper(sample).item())
            return info
        except Exception as exc:  # noqa: BLE001 — record why each exporter failed
            info[f"error_{'dynamo' if dynamo else 'torchscript'}"] = (
                f"{type(exc).__name__}: {str(exc)[:400]}")
            traceback.print_exc(limit=2)
    info["exportable"] = False
    return info


def score_cohort(cohort: Path, device: str) -> dict:
    manifest = json.loads((cohort / "manifest.json").read_text())
    result: dict = {}
    for name in MODELS:
        metric = create_metric(name, device)
        for row in manifest["images"]:
            x = load_tensor(cohort / "renditions" / row["rendition"]).to(device)
            with torch.no_grad():
                result.setdefault(str(row["id"]), {})[name] = float(metric(x).item())
        del metric
        if device == "cuda":
            torch.cuda.empty_cache()
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cohort", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--opset", type=int, default=17)
    ap.add_argument("--models", nargs="*", default=list(MODELS))
    ap.add_argument("--exporter", choices=("auto", "torchscript", "dynamo"), default="auto",
                    help="auto: LIQE via dynamo, others TorchScript then dynamo (as in the report)")
    ap.add_argument("--skip-export", action="store_true")
    ap.add_argument("--skip-score", action="store_true")
    args = ap.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    import pyiqa
    import torchvision

    env = {"python": platform.python_version(), "torch": torch.__version__,
           "torchvision": torchvision.__version__, "pyiqa": pyiqa.__version__,
           "pillow": Image.__version__, "cuda": torch.cuda.is_available()}
    if not args.skip_export:
        sample = load_tensor(sorted((args.cohort / "renditions").glob("*.jpg"))[0])
        results = [export_one(m, args.out, args.opset, sample, args.exporter) for m in args.models]
        export_json = args.out / "export.json"
        previous = json.loads(export_json.read_text())["models"] if export_json.exists() else []
        merged = {r["model"]: r for r in previous} | {r["model"]: r for r in results}
        export_json.write_text(json.dumps({"env": env, "models": list(merged.values())}, indent=1))
        print(json.dumps(results, indent=1))
    if not args.skip_score:
        device = "cuda" if torch.cuda.is_available() else "cpu"
        scores = score_cohort(args.cohort, device)
        # pyiqa's InferenceModel.forward runs under torch.backends.cudnn.flags(...), whose
        # allow_tf32 defaults to True, so cuDNN convolutions use TF32 on CUDA as in production.
        (args.cohort / "windows_torch_scores.json").write_text(json.dumps(
            {"env": {**env, "device": device, "cudnn_tf32": "on (pyiqa cudnn.flags default)"},
             "scores": scores}, indent=1))
        print("windows torch scores", len(scores))
    return 0


if __name__ == "__main__":
    sys.exit(main())
