import hashlib
import json

import pytest

from modules.student_scoring import StudentScorerError, StudentScorerService


def _bundle(tmp_path, **extra):
    (tmp_path / "weights.pt").write_bytes(b"test")
    meta = {
        "weights_sha256": hashlib.sha256(b"test").hexdigest(),
        "manifest_id": "m",
        "protocol_id": "p",
        **extra,
    }
    (tmp_path / "bundle.meta.json").write_text(json.dumps(meta))
    return tmp_path


def test_rejected_replacement_preserves_model(tmp_path, monkeypatch):
    svc = StudentScorerService()
    bundle = _bundle(tmp_path, bundle_kind="trained")
    monkeypatch.setattr(svc, "_load_torch_model", lambda *a: object())
    svc.load_bundle(bundle)
    working = svc._model

    def fail(*args):
        raise RuntimeError("bad keys")

    monkeypatch.setattr(svc, "_load_torch_model", fail)
    with pytest.raises((RuntimeError, StudentScorerError)):
        svc.load_bundle(bundle)
    assert svc._model is working
    _bundle(tmp_path, bundle_kind="reference")
    with pytest.raises(StudentScorerError):
        svc.load_bundle(bundle)
    assert svc._model is working


def test_reference_bundle_without_weights_is_rejected(tmp_path, monkeypatch):
    svc = StudentScorerService()
    monkeypatch.setattr(svc, "_load_torch_model", lambda *a: object())
    (tmp_path / "good").mkdir()
    svc.load_bundle(_bundle(tmp_path / "good", bundle_kind="trained"))
    working = svc._model

    # The exporter writes this kind of bundle when it can't build a model.
    placeholder = tmp_path / "reference"
    placeholder.mkdir()
    (placeholder / "weights_placeholder.json").write_text("{}")
    meta = {
        "weights_sha256": hashlib.sha256(b"{}").hexdigest(),
        "manifest_id": "m",
        "protocol_id": "p",
        "bundle_kind": "reference",
    }
    (placeholder / "bundle.meta.json").write_text(json.dumps(meta))
    with pytest.raises(StudentScorerError, match="reference"):
        svc.load_bundle(placeholder)
    assert svc._model is working


def test_bundle_exported_before_bundle_kind_still_loads(tmp_path, monkeypatch):
    svc = StudentScorerService()
    monkeypatch.setattr(svc, "_load_torch_model", lambda *a: object())
    svc.load_bundle(_bundle(tmp_path))
    assert svc.loaded


@pytest.mark.ml
@pytest.mark.parametrize("key", ["model", "state_dict"])
def test_trained_weights_really_load(tmp_path, key):
    torch = pytest.importorskip("torch")
    pytest.importorskip("timm")
    from scripts.research.student_scorer.models import (
        StudentArchConfig,
        build_image_student,
    )

    arch = {"backbone": "mobilenetv3_large", "input_size": 224}
    model = build_image_student(StudentArchConfig(pretrained=False, **arch))
    blob = {key: model.state_dict(), "epoch": 1, "val_masked_teacher_loss": 0.5, "teachers": ["a"], "arch": arch}
    torch.save(blob, tmp_path / "weights.pt")
    meta = {
        "weights_sha256": hashlib.sha256((tmp_path / "weights.pt").read_bytes()).hexdigest(),
        "manifest_id": "m", "protocol_id": "p", "architecture": arch,
    }
    (tmp_path / "bundle.meta.json").write_text(json.dumps(meta))
    svc = StudentScorerService()
    svc.load_bundle(tmp_path)
    loaded = svc._model.state_dict()
    assert all(torch.equal(value, loaded[name]) for name, value in model.state_dict().items())


@pytest.mark.ml
def test_incomplete_weights_are_rejected(tmp_path):
    torch = pytest.importorskip("torch")
    pytest.importorskip("timm")
    from scripts.research.student_scorer.models import (
        StudentArchConfig,
        build_image_student,
    )

    arch = {"backbone": "mobilenetv3_large", "input_size": 224}
    state = build_image_student(StudentArchConfig(pretrained=False, **arch)).state_dict()
    state.pop(next(iter(state)))
    torch.save({"model": state}, tmp_path / "weights.pt")
    meta = {
        "weights_sha256": hashlib.sha256((tmp_path / "weights.pt").read_bytes()).hexdigest(),
        "manifest_id": "m", "protocol_id": "p", "architecture": arch,
    }
    (tmp_path / "bundle.meta.json").write_text(json.dumps(meta))
    svc = StudentScorerService()
    with pytest.raises(RuntimeError, match="Missing key"):
        svc.load_bundle(tmp_path)
    assert not svc.loaded
