"""Export the production Keras MobileNetV2 (ImageNet, GAP) embedding model to ONNX (af-cbrl3).

Run in the tfexport venv (tensorflow 2.21.0 / keras 3.15.1, the gpu-shell versions; envs/tfexport.txt):

    venvs/tfexport/Scripts/python scripts/research/onnx_engines/export_mobilenet.py \
        --cohort .agent/scratch/onnx_engines/cohort --out .agent/scratch/onnx_engines/models

The model is built exactly as modules/clustering.py builds it. preprocess_input stays outside
the graph: the cohort already holds the production 224x224 inputs after preprocess_input
(mnv2_input.npy). Tries tf2onnx.convert.from_keras first, then Keras' own ONNX export.
Writes <out>/mnv2.onnx, merges an entry into <out>/export.json, and writes
<cohort>/windows_tf_mnv2.npy (TF on Windows CPU, a second reference).
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
import traceback
from pathlib import Path

import numpy as np


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cohort", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--opset", type=int, default=17)
    args = ap.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)

    import keras
    import tensorflow as tf
    from tensorflow.keras.applications import MobileNetV2

    model = MobileNetV2(weights="imagenet", include_top=False, pooling="avg", input_shape=(224, 224, 3))
    x = np.load(args.cohort / "mnv2_input.npy")
    ref = model.predict(x, batch_size=32, verbose=0).astype(np.float32)
    np.save(args.cohort / "windows_tf_mnv2.npy", ref)

    path = args.out / "mnv2.onnx"
    info: dict = {"model": "mnv2", "source": "tf.keras.applications.MobileNetV2(imagenet, avg)",
                  "opset_requested": args.opset, "input": [None, 224, 224, 3],
                  "env": {"python": platform.python_version(), "tensorflow": tf.__version__,
                          "keras": keras.__version__}}
    t0 = time.perf_counter()
    try:
        import tf2onnx

        spec = (tf.TensorSpec((None, 224, 224, 3), tf.float32, name="image"),)
        tf2onnx.convert.from_keras(model, input_signature=spec, opset=args.opset, output_path=str(path))
        info.update(exportable=True, exporter=f"tf2onnx {tf2onnx.__version__} from_keras")
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc(limit=3)
        info["error_tf2onnx"] = f"{type(exc).__name__}: {str(exc)[:400]}"
        try:
            model.export(str(path), format="onnx")
            info.update(exportable=True, exporter="keras.Model.export(format='onnx')")
        except Exception as exc2:  # noqa: BLE001
            traceback.print_exc(limit=3)
            info["error_keras"] = f"{type(exc2).__name__}: {str(exc2)[:400]}"
            info["exportable"] = False
    info["export_s"] = round(time.perf_counter() - t0, 1)
    if info.get("exportable"):
        import onnx

        proto = onnx.load(str(path))
        info.update(bytes=path.stat().st_size, nodes=len(proto.graph.node),
                    opset=max(o.version for o in proto.opset_import if o.domain in ("", "ai.onnx")))
    export_json = args.out / "export.json"
    data = json.loads(export_json.read_text()) if export_json.exists() else {"models": []}
    data["models"] = [m for m in data["models"] if m.get("model") != "mnv2"] + [info]
    export_json.write_text(json.dumps(data, indent=1))
    print(json.dumps(info, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
