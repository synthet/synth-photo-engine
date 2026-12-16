"""MobileNetV2 (Keras ImageNet weights, no top, average pooling) as a torch module.

Production culling embeddings (``mobilenet_v2_imagenet_gap``, 1280-d) come from
``tensorflow.keras.applications.MobileNetV2(weights="imagenet", include_top=False,
pooling="avg")``. This module rebuilds that network in torch and loads the same Keras
weights file with h5py, so the embeddings stay in the same space without importing
TensorFlow (single-CUDA-stack epic af-gtiww, T-1). Research measured the same weights
on torch at minimum cosine 0.999987 against TF (docs/reports/torch-engine-parity-2026-12-07.md).

Differences from torchvision's MobileNetV2 that matter for parity: TF "same" padding on
stride-2 layers pads only bottom/right on even inputs, BatchNorm epsilon is 1e-3, and the
input is scaled to [-1, 1] (Keras ``preprocess_input`` for MobileNetV2).

``TorchMobileNetV2Embedder.predict(batch, verbose=0)`` takes the same NHWC float batch that
``ClusteringEngine.extract_features`` builds, so it stands in for the Keras model.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import urllib.request
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

WEIGHTS_FILE = "mobilenet_v2_weights_tf_dim_ordering_tf_kernels_1.0_224_no_top.h5"
WEIGHTS_URL = "https://storage.googleapis.com/tensorflow/keras-applications/mobilenet_v2/" + WEIGHTS_FILE
WEIGHTS_SHA256 = "f8aff69536bd77a692c594f559c798c19bf7f3f36668fc9fa00b21c6aab4797c"

# (expansion t, output channels c, repeats n, first stride s), as in Keras / the paper (alpha 1.0).
_BLOCKS = ((1, 16, 1, 1), (6, 24, 2, 2), (6, 32, 3, 2), (6, 64, 4, 2), (6, 96, 3, 1), (6, 160, 3, 2), (6, 320, 1, 1))
_BN_EPS = 1e-3
_TF32_LOCK = threading.Lock()


def preprocess_input(x: np.ndarray) -> np.ndarray:
    """Keras ``mobilenet_v2.preprocess_input`` ("tf" mode): [0, 255] -> [-1, 1]."""
    return x / 127.5 - 1.0


def keras_weights_path() -> Path:
    """The Keras weights cache path (``$KERAS_HOME/models`` or ``~/.keras/models``)."""
    home = os.environ.get("KERAS_HOME") or os.path.join(os.path.expanduser("~"), ".keras")
    return Path(home) / "models" / WEIGHTS_FILE


def ensure_weights(path: Path | None = None) -> Path:
    """Return the weights file, downloading it to the Keras cache like Keras does when missing."""
    path = Path(path) if path else keras_weights_path()
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        logger.info("Downloading MobileNetV2 Keras weights to %s", path)
        urllib.request.urlretrieve(WEIGHTS_URL, tmp)  # noqa: S310 - fixed https URL
        digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
        if digest != WEIGHTS_SHA256:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"MobileNetV2 weights checksum mismatch: {digest}")
        tmp.replace(path)
    return path


def _build_model():
    import torch
    from torch import nn
    import torch.nn.functional as F

    class SamePad(nn.Module):
        """TF "same" padding for a stride-2, kernel-3 layer: extra row/column at bottom/right."""

        def forward(self, x):
            ph = max(3 - (x.shape[2] % 2 or 2), 0)
            pw = max(3 - (x.shape[3] % 2 or 2), 0)
            return F.pad(x, (pw // 2, pw - pw // 2, ph // 2, ph - ph // 2))

    def conv_bn(cin, cout, kernel, stride=1, groups=1, relu=True):
        layers = []
        if stride == 2:
            layers.append(SamePad())
        pad = kernel // 2 if stride == 1 else 0
        layers += [nn.Conv2d(cin, cout, kernel, stride, pad, groups=groups, bias=False), nn.BatchNorm2d(cout, eps=_BN_EPS)]
        if relu:
            layers.append(nn.ReLU6())
        return nn.Sequential(*layers)

    class Block(nn.Module):
        def __init__(self, cin, cout, stride, t):
            super().__init__()
            hidden = cin * t
            self.expand = conv_bn(cin, hidden, 1) if t != 1 else None
            self.depthwise = conv_bn(hidden, hidden, 3, stride, groups=hidden)
            self.project = conv_bn(hidden, cout, 1, relu=False)
            self.residual = stride == 1 and cin == cout

        def forward(self, x):
            y = self.expand(x) if self.expand is not None else x
            y = self.project(self.depthwise(y))
            return x + y if self.residual else y

    class MobileNetV2GAP(nn.Module):
        def __init__(self):
            super().__init__()
            self.stem = conv_bn(3, 32, 3, 2)
            blocks, cin = [], 32
            for t, c, n, s in _BLOCKS:
                for i in range(n):
                    blocks.append(Block(cin, c, s if i == 0 else 1, t))
                    cin = c
            self.blocks = nn.ModuleList(blocks)
            self.head = conv_bn(cin, 1280, 1)

        def forward(self, x):
            x = self.stem(x)
            for block in self.blocks:
                x = block(x)
            return torch.mean(self.head(x), dim=(2, 3))

    return MobileNetV2GAP()


def _load_keras_weights(model, h5_path: Path) -> None:
    """Copy the Keras h5 weights into ``model`` (layer names as in the Keras 2 weights file)."""
    import h5py
    import torch

    with h5py.File(h5_path, "r") as f:

        def arrays(layer: str) -> dict[str, np.ndarray]:
            group = f[layer]
            out = {}
            for raw in group.attrs["weight_names"]:
                name = raw.decode() if isinstance(raw, bytes) else raw
                out[name.split("/")[-1].split(":")[0]] = np.asarray(group[name])
            return out

        def set_conv(seq, layer: str, depthwise: bool = False) -> None:
            conv = next(m for m in seq if isinstance(m, torch.nn.Conv2d))
            w = arrays(layer)["depthwise_kernel" if depthwise else "kernel"]
            # Keras: (kh, kw, in, out) or depthwise (kh, kw, in, 1); torch: (out, in/groups, kh, kw).
            w = w.transpose(2, 3, 0, 1) if depthwise else w.transpose(3, 2, 0, 1)
            if tuple(conv.weight.shape) != w.shape:
                raise ValueError(f"{layer}: torch {tuple(conv.weight.shape)} vs keras {w.shape}")
            conv.weight.data.copy_(torch.from_numpy(np.ascontiguousarray(w)))

        def set_bn(seq, layer: str) -> None:
            bn = next(m for m in seq if isinstance(m, torch.nn.BatchNorm2d))
            a = arrays(layer)
            for attr, key in (("weight", "gamma"), ("bias", "beta"), ("running_mean", "moving_mean"), ("running_var", "moving_variance")):
                getattr(bn, attr).data.copy_(torch.from_numpy(a[key]))

        set_conv(model.stem, "Conv1")
        set_bn(model.stem, "bn_Conv1")
        for i, block in enumerate(model.blocks):
            for part in ("expand", "depthwise", "project"):
                seq = getattr(block, part)
                if seq is None:
                    continue
                set_conv(seq, f"mobl{i}_conv_{i}_{part}", depthwise=part == "depthwise")
                set_bn(seq, f"bn{i}_conv_{i}_bn_{part}")
        set_conv(model.head, "Conv_1")
        set_bn(model.head, "Conv_1_bn")


class TorchMobileNetV2Embedder:
    """Keras-compatible ``predict`` over the torch port; returns (N, 1280) float32."""

    def __init__(self, device: str | None = None, weights_path: Path | None = None) -> None:
        import torch

        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        model = _build_model()
        _load_keras_weights(model, ensure_weights(weights_path))
        self.model = model.eval().to(self.device)

    def predict(self, batch: np.ndarray, verbose: int = 0) -> np.ndarray:  # noqa: ARG002 - Keras signature
        import torch

        x = torch.from_numpy(np.ascontiguousarray(batch, dtype=np.float32)).permute(0, 3, 1, 2).to(self.device)
        # cuDNN convolutions use TF32 by default, which reorders near-tied neighbours against TF on CPU.
        # The flag is process-wide: the lock keeps overlapping calls from restoring the wrong value.
        with _TF32_LOCK, torch.inference_mode():
            previous = torch.backends.cudnn.allow_tf32
            torch.backends.cudnn.allow_tf32 = False
            try:
                return self.model(x).float().cpu().numpy()
            finally:
                torch.backends.cudnn.allow_tf32 = previous
