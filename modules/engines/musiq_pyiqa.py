"""MUSIQ SPAQ / AVA on torch through pyiqa (af-gtiww T-2).

``PyiqaMusiqScorer`` mirrors ``modules.liqe.LiqeScorer``: a long-lived object that loads
one pyiqa MUSIQ metric (``musiq-spaq`` or ``musiq-ava``) once and scores images on
demand, returning the same dict shape. ``MultiModelMUSIQ`` uses it in place of the
TF Hub models when ``scoring.musiq_engine`` is ``"pyiqa"``, so scoring never imports
TensorFlow.

pyiqa's MUSIQ is on the TF Hub scale (SPAQ 0-100, AVA 1-10). On the 1,170-photo
cohort of docs/reports/torch-engine-parity-2026-12-07.md it ranks images like TF Hub
(Spearman 0.989 SPAQ, 0.993 AVA), but about 3% of star ratings move by one star, so
its scores carry their own ``model_version``.

The metric reads the image file itself, as in that report: the scoring input is
already the 512 px rendition, so no resize happens here.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import logging
from typing import Any

logger = logging.getLogger(__name__)

# torch loads with the first scorer, not at import (as in modules/liqe.py).
TORCH_AVAILABLE = importlib.util.find_spec("torch") is not None

#: pyiqa metric per production MUSIQ model name.
PYIQA_MUSIQ_ARCH: dict[str, str] = {"spaq": "musiq-spaq", "ava": "musiq-ava"}


class PyiqaMusiqScorer:
    """One pyiqa MUSIQ metric (SPAQ or AVA) on torch."""

    def __init__(self, model_name: str, device: str = "cuda") -> None:
        if model_name not in PYIQA_MUSIQ_ARCH:
            raise ValueError(f"No pyiqa MUSIQ metric for {model_name!r}")
        self.model_name = model_name
        self.arch = PYIQA_MUSIQ_ARCH[model_name]
        self.device = device
        self.available = False
        self.metric = None

        if not TORCH_AVAILABLE:
            logger.warning("MUSIQ (pyiqa): PyTorch not installed; %s unavailable", self.arch)
            return

        import torch

        if self.device == "cuda" and not torch.cuda.is_available():
            logger.info("MUSIQ (pyiqa): CUDA not available, using CPU")
            self.device = "cpu"
        try:
            import pyiqa

            with contextlib.redirect_stdout(io.StringIO()):
                self.metric = pyiqa.create_metric(
                    self.arch, device=torch.device(self.device), as_loss=False
                )
            self.available = True
            logger.info("MUSIQ (pyiqa) %s loaded on %s", self.arch, self.device)
        except ImportError:
            logger.warning("MUSIQ (pyiqa): pyiqa not installed; %s unavailable", self.arch)
        except Exception as exc:
            logger.error("MUSIQ (pyiqa): failed to load %s: %s", self.arch, exc)

    def predict(self, image_path: str) -> dict[str, Any]:
        """Score one image file. Returns ``{"score", "status", ...}`` like ``LiqeScorer``."""
        if not self.available:
            return {"error": "Model not loaded", "status": "failed"}

        import torch

        try:
            with torch.no_grad():
                score = float(self.metric(image_path).reshape(-1)[0])
            return {"score": score, "status": "success", "device": self.device}
        except Exception as exc:
            return {"error": str(exc), "status": "failed"}


__all__ = ["PYIQA_MUSIQ_ARCH", "PyiqaMusiqScorer"]
