"""MobileNetV2 Keras weights as a torch module, checked against the production TF embedding (af-ihsm8).

The ONNX export of the production Keras MobileNetV2 (T-4, scripts/research/onnx_engines) is
converted to a torch nn.Module with onnx2torch; the embeddings are compared with the production
TF ones on T-4's 200-image cohort. A cosine near 1 means the default embedding space
(mobilenet_v2_imagenet_gap) could run on torch with no new space or thresholds.

    python scripts/research/torch_engine/mnv2_port.py --onnx <T-4 models>/mnv2.onnx \
        --cohort <T-4 cohort dir> [--device cuda]

Inputs come from T-4: mnv2_input.npy (keras preprocess_input, NHWC) and gpushell_tf_mnv2.npy.
"""

from __future__ import annotations

import argparse
import json
import sys
from importlib import metadata
from pathlib import Path

import numpy as np


def main(argv: list[str] | None = None) -> int:
    import onnx
    import onnx2torch
    import torch

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--onnx", type=Path, required=True)
    ap.add_argument("--cohort", type=Path, required=True)
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    ap.add_argument("--json", type=Path)
    args = ap.parse_args(argv)

    torch.backends.cudnn.allow_tf32 = False
    torch.backends.cuda.matmul.allow_tf32 = False
    model = onnx2torch.convert(onnx.load(str(args.onnx))).eval().to(args.device)
    x = np.load(args.cohort / "mnv2_input.npy")
    ref = np.load(args.cohort / "gpushell_tf_mnv2.npy")
    outs = []
    with torch.no_grad():
        for k in range(0, len(x), 32):
            outs.append(model(torch.from_numpy(x[k:k + 32]).to(args.device)).float().cpu().numpy())
    emb = np.concatenate(outs).reshape(len(x), -1)
    cos = (emb * ref).sum(1) / (np.linalg.norm(emb, axis=1) * np.linalg.norm(ref, axis=1))
    result = {"n": len(x), "device": args.device, "torch": torch.__version__,
              "onnx2torch": metadata.version("onnx2torch"), "dim": int(emb.shape[1]),
              "min_cos": float(cos.min()), "median_cos": float(np.median(cos)),
              "max_abs": float(np.abs(emb - ref).max())}
    text = json.dumps(result, indent=1)
    if args.json:
        args.json.write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
