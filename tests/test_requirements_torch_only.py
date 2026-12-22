"""The app's requirements install one CUDA stack: torch, no TensorFlow (af-gtiww T-4)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP_REQUIREMENTS = ("requirements.txt", "requirements/requirements_wsl_gpu.txt")


def _packages(path: str) -> set[str]:
    lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
    names = (re.match(r"[A-Za-z0-9._-]+", line.strip()) for line in lines)
    return {re.sub(r"[-_.]+", "-", m.group(0)).lower() for m in names if m}


@pytest.mark.parametrize("path", APP_REQUIREMENTS)
def test_app_requirements_have_no_tensorflow(path):
    packages = _packages(path)
    assert not {p for p in packages if p.startswith(("tensorflow", "tf-keras"))} and "keras" not in packages


@pytest.mark.parametrize("path", APP_REQUIREMENTS)
def test_app_requirements_keep_h5py(path):
    """The torch MobileNetV2 reads the Keras .h5 weights; TensorFlow used to bring h5py in."""
    assert {"torch", "h5py"} <= _packages(path)


def test_the_image_is_built_from_the_checked_requirements():
    assert "COPY requirements/requirements_wsl_gpu.txt" in (ROOT / "Dockerfile").read_text(encoding="utf-8")
