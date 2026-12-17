"""pyiqa MUSIQ engine behind scoring.musiq_engine (af-gtiww T-2)."""

from __future__ import annotations

import builtins
import sys
import types

import pytest

torch = pytest.importorskip("torch")

import scripts.python.run_all_musiq_models as rmm  # noqa: E402
from modules.engines import musiq_pyiqa  # noqa: E402


class _FakeMetric:
    def __init__(self, arch: str, value: float) -> None:
        self.arch = arch
        self.value = value
        self.calls: list = []

    def __call__(self, image_path):
        self.calls.append(image_path)
        return torch.tensor([[self.value]])


@pytest.fixture
def fake_pyiqa(monkeypatch):
    created: dict[str, _FakeMetric] = {}
    values = {"musiq-spaq": 61.5, "musiq-ava": 4.75}

    def create_metric(arch, device=None, as_loss=True):
        assert as_loss is False
        created[arch] = _FakeMetric(arch, values[arch])
        return created[arch]

    monkeypatch.setitem(sys.modules, "pyiqa", types.SimpleNamespace(create_metric=create_metric))
    return created


@pytest.fixture
def no_tensorflow(monkeypatch):
    real_import = builtins.__import__

    def guarded(name, *args, **kwargs):
        if name.split(".")[0] in ("tensorflow", "tensorflow_hub", "kagglehub"):
            raise AssertionError(f"{name} imported on the pyiqa path")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded)


class _FakeLiqe:
    def __init__(self, device="cuda"):
        self.device = device
        self.available = True

    def predict(self, image_path):
        return {"score": 3.5, "status": "success"}


def test_scorer_loads_the_matching_pyiqa_metric_and_scores_the_file(fake_pyiqa):
    scorer = musiq_pyiqa.PyiqaMusiqScorer("ava", device="cpu")

    assert scorer.available
    assert scorer.predict("/x/rendition.jpg") == {"score": 4.75, "status": "success", "device": "cpu"}
    assert fake_pyiqa["musiq-ava"].calls == ["/x/rendition.jpg"]


def test_scorer_rejects_a_model_pyiqa_does_not_provide():
    with pytest.raises(ValueError):
        musiq_pyiqa.PyiqaMusiqScorer("koniq")


def test_scorer_reports_a_failed_prediction(fake_pyiqa):
    scorer = musiq_pyiqa.PyiqaMusiqScorer("spaq", device="cpu")

    def boom(_path):
        raise OSError("unreadable")

    scorer.metric = boom
    assert scorer.predict("/x/bad.jpg") == {"error": "unreadable", "status": "failed"}


def test_pyiqa_engine_scores_spaq_ava_and_liqe_without_tensorflow(fake_pyiqa, no_tensorflow, monkeypatch):
    monkeypatch.setattr(rmm, "LiqeScorer", _FakeLiqe)
    backend = rmm.MultiModelMUSIQ(musiq_engine="pyiqa")

    assert backend.VERSION == "5.2.0-pyiqa"
    assert backend.device in ("/GPU:0", "/CPU:0")
    for name in ("spaq", "ava", "liqe"):
        assert backend.load_model(name)
    assert backend.predict_quality("/x/r.jpg", "spaq") == pytest.approx(61.5)
    assert backend.predict_quality("/x/r.jpg", "ava") == pytest.approx(4.75)
    assert backend.predict_quality("/x/r.jpg", "liqe") == pytest.approx(3.5)


@pytest.mark.parametrize("config", [{}, {"scoring": {"musiq_engine": None}}, {"scoring": {"musiq_engine": "pyiqa"}}])
def test_pyiqa_is_the_default_without_tensorflow(no_tensorflow, monkeypatch, config):
    monkeypatch.setattr(rmm, "_merged_app_config", lambda: config)
    default = rmm.MultiModelMUSIQ()
    assert default.musiq_engine == "pyiqa"
    assert default.VERSION == "5.2.0-pyiqa"
    assert default.model_types["spaq"] == default.model_types["ava"] == "pyiqa"


def test_tensorflow_engine_is_still_selectable(monkeypatch):
    monkeypatch.setattr(rmm, "_merged_app_config", lambda: {"scoring": {"musiq_engine": "tensorflow"}})
    switched = rmm.MultiModelMUSIQ(skip_gpu=True)
    assert switched.musiq_engine == "tensorflow"
    assert switched.VERSION == "5.2.0"
    assert switched.model_types["spaq"] == "musiq"


def test_unknown_engine_is_refused():
    with pytest.raises(ValueError, match="musiq_engine"):
        rmm.MultiModelMUSIQ(skip_gpu=True, musiq_engine="onnx")


def test_production_host_writes_the_pyiqa_model_version(fake_pyiqa, no_tensorflow, monkeypatch):
    from modules.engines.factory import create_production_scoring_host
    from modules.engines.registry import ModelRegistry

    monkeypatch.setattr(rmm, "_merged_app_config", lambda: {})
    host = create_production_scoring_host(liqe_scorer=_FakeLiqe(), registry=ModelRegistry())

    assert host.VERSION == "5.2.0-pyiqa"


def test_validate_config_rejects_an_unknown_musiq_engine(monkeypatch, tmp_path):
    from modules import config

    cfg = tmp_path / "config.json"
    cfg.write_text("{}")
    monkeypatch.setattr(config, "CONFIG_FILE", cfg)
    monkeypatch.setattr(config, "load_config", lambda: {"scoring": {"musiq_engine": "onnx"}})
    issues = config.validate_config()["issues"]
    assert any("scoring.musiq_engine" in i for i in issues)


@pytest.mark.parametrize("section, key", [("scoring", "musiq_engine"), ("processing", "mobilenet_engine")])
@pytest.mark.parametrize("installed", [False, True])
def test_validate_config_flags_a_tensorflow_engine_without_tensorflow(monkeypatch, tmp_path, section, key, installed):
    from modules import config

    cfg = tmp_path / "config.json"
    cfg.write_text("{}")
    monkeypatch.setattr(config, "CONFIG_FILE", cfg)
    monkeypatch.setattr(config, "load_config", lambda: {section: {key: "tensorflow"}})
    monkeypatch.setattr(config, "find_spec", lambda name: object() if installed else None)
    issues = config.validate_config()["issues"]
    assert any("TensorFlow is not installed" in i for i in issues) is not installed


def test_host_loads_liqe_before_the_other_scorers():
    from modules.engines.host import MultiModelHost
    from modules.engines.registry import ModelRegistry

    order: list[str] = []

    class _Model:
        def __init__(self, name):
            self.name = name

        def load(self):
            order.append(self.name)
            return True

    reg = ModelRegistry()
    for name in ("topiq", "arniqa", "spaq", "ava", "liqe"):
        reg.register(_Model(name))
    object.__setattr__(reg, "_resolve_config", staticmethod(lambda _s: {}))

    MultiModelHost(backend=object(), registry=reg).load_enabled_and_shadow()

    assert order == ["liqe", "topiq", "arniqa", "spaq", "ava"]
