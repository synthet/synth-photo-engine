"""A phase's models are dropped when the phase ends (af-vgjkd, AC-5 of docs/specs/single-cuda-stack-impl)."""

from __future__ import annotations

import gc
import sys
import threading
import weakref
from types import SimpleNamespace

import pytest

from modules import model_release, scoring
from modules.bird_species import BioCLIPClassifier, BirdSpeciesRunner
from modules.clustering import ClusteringRunner
from modules.engines.base import IScoringModel
from modules.engines.host import MultiModelHost
from modules.engines.liqe_model import LiqeModelWrapper
from modules.engines.musiq_model import MusiqModelWrapper
from modules.engines.registry import ModelRegistry
from modules.model_release import ModelLease, free_gpu_memory
from modules.pipeline import safe_runner_thread
from modules.selection_runner import SelectionRunner
from modules.tagging import CaptionGenerator, KeywordScorer, TaggingRunner


class Weights:
    """Stands in for a loaded model; can be weakly referenced."""


class FakeTorch:
    def __init__(self, initialized=True):
        self.emptied = 0
        self.cuda = SimpleNamespace(
            is_initialized=lambda: initialized,
            memory_reserved=lambda: 0,
            memory_allocated=lambda: 0,
            empty_cache=self._empty,
        )

    def _empty(self):
        self.emptied += 1


@pytest.fixture(autouse=True)
def fake_torch(monkeypatch):
    torch = FakeTorch()
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setattr("modules.remote_gpu.client._embedded_client", None)
    return torch


def _bare(cls, **attrs):
    """An instance without its constructor, which would load weights or read config."""
    obj = cls.__new__(cls)
    obj.__dict__.update(attrs)
    return obj


def _run_batch(runner, func=lambda: None):
    safe_runner_thread(runner, None, func)


def _tagger():
    runner = TaggingRunner()
    runner.scorer = _bare(KeywordScorer, model=Weights())
    runner.captioner = _bare(CaptionGenerator, model=Weights())
    return runner, [weakref.ref(runner.scorer.model), weakref.ref(runner.captioner.model)]


def _birds():
    runner = BirdSpeciesRunner()
    runner.classifier = _bare(BioCLIPClassifier, model=Weights(), detector=Weights())
    return runner, [weakref.ref(runner.classifier.model), weakref.ref(runner.classifier.detector)]


def _selection():
    runner = SelectionRunner()
    runner._service._cluster_engine.model = Weights()
    return runner, [weakref.ref(runner._service._cluster_engine.model)]


def _clustering():
    runner = ClusteringRunner()
    runner.engine.model = Weights()
    return runner, [weakref.ref(runner.engine.model)]


RUNNERS = [_tagger, _birds, _selection, _clustering]


@pytest.mark.parametrize("build", RUNNERS)
def test_models_are_freed_when_a_batch_ends(build, fake_torch):
    runner, refs = build()
    during = []
    _run_batch(runner, lambda: during.append(all(ref() is not None for ref in refs)))
    assert during == [True]
    assert [ref() for ref in refs] == [None] * len(refs)
    assert fake_torch.emptied == 1
    assert runner.is_running is False


@pytest.mark.parametrize("build", RUNNERS)
def test_models_are_freed_when_a_batch_fails(build, fake_torch):
    runner, refs = build()

    def boom():
        in_use = [ref() for ref in refs]  # a frame of the failed batch holds the models
        raise RuntimeError(len(in_use))

    with pytest.raises(RuntimeError):
        _run_batch(runner, boom)
    gc.collect()
    assert [ref() for ref in refs] == [None] * len(refs)
    assert fake_torch.emptied == 1


def test_culling_drops_the_clip_model_of_its_quality_score(monkeypatch):
    from modules import similar_search

    clip = Weights()
    ref = weakref.ref(clip)
    monkeypatch.setattr(similar_search, "_clip_model_cache", {"loaded": (clip, object(), "cuda")})
    del clip
    _run_batch(SelectionRunner(), lambda: None)
    gc.collect()
    assert ref() is None
    assert similar_search._clip_model_cache == {}


def test_models_are_freed_before_the_runner_reports_idle(monkeypatch):
    runner, refs = _tagger()
    runner.is_running = True
    seen = []
    monkeypatch.setattr(model_release, "free_gpu_memory",
                        lambda after: seen.append((runner.is_running, refs[0]() is None)))
    _run_batch(runner)
    assert seen == [(True, True)]


def test_a_runner_without_kept_models_still_frees_gpu_memory(fake_torch):
    _run_batch(SimpleNamespace(is_running=True))
    assert fake_torch.emptied == 1


def test_gpu_runner_proxies_and_injected_models_are_kept():
    class RemoteScorer(KeywordScorer):
        runs_remotely = True

    runner = TaggingRunner()
    runner.scorer = remote = _bare(RemoteScorer)
    runner.captioner = injected = Weights()
    _run_batch(runner)
    assert runner.scorer is remote and runner.captioner is injected


def test_freeing_never_imports_torch_or_starts_cuda(monkeypatch):
    idle = FakeTorch(initialized=False)
    monkeypatch.setitem(sys.modules, "torch", idle)
    free_gpu_memory("test")
    assert idle.emptied == 0
    monkeypatch.delitem(sys.modules, "torch")
    free_gpu_memory("test")
    assert "torch" not in sys.modules


# --- a single-image request on another thread -------------------------------


def test_release_waits_for_a_single_image_request():
    drops = []
    lease = ModelLease(lambda: drops.append(1))
    started, finish = threading.Event(), threading.Event()

    def request():
        with lease.use():
            started.set()
            finish.wait(5)

    thread = threading.Thread(target=request)
    thread.start()
    assert started.wait(5)
    with lease.use(release_after=True):
        pass
    assert drops == []
    finish.set()
    thread.join(5)
    assert drops == [1]


def test_a_finished_request_does_not_drop_the_next_batchs_models():
    drops = []
    lease = ModelLease(lambda: drops.append(1))
    request = lease.use()
    request.__enter__()
    with lease.use(release_after=True):
        pass
    with lease.use(release_after=True):
        request.__exit__(None, None, None)
        assert drops == []
    assert drops == [1]


def test_a_single_image_request_alone_keeps_its_models():
    drops = []
    with ModelLease(lambda: drops.append(1)).use():
        pass
    assert drops == []


@pytest.mark.parametrize("make", [TaggingRunner, scoring.ScoringRunner])
def test_run_single_image_holds_the_lease(make, monkeypatch):
    runner = make()
    seen = []
    monkeypatch.setattr(runner, "_run_single_image", lambda *a: seen.append(runner.model_lease._users) or (True, "ok"))
    assert runner.run_single_image("x.jpg") == (True, "ok")
    assert seen == [1]


def test_a_failing_drop_does_not_fail_the_batch():
    def drop():
        raise RuntimeError("drop")

    runner = SimpleNamespace(is_running=True, model_lease=ModelLease(drop))
    _run_batch(runner)
    assert runner.is_running is False


# --- scoring ----------------------------------------------------------------


class CountingModel(IScoringModel):
    name = "liqe"

    def __init__(self, ok=True):
        self.loads = 0
        self.ok = ok
        self.weights = None

    def load(self):
        if self.weights is None and self.ok:
            self.loads += 1
            self.weights = Weights()
        return self.ok

    def unload(self):
        self.weights = None

    def predict(self, image_path):
        return {}


@pytest.fixture
def scoring_host(monkeypatch):
    monkeypatch.setattr("modules.remote_gpu.client.phase_is_remote", lambda phase: False)
    registry = ModelRegistry()
    registry.register(CountingModel())
    host = MultiModelHost(backend=SimpleNamespace(), registry=registry)
    built = []
    monkeypatch.setattr("modules.engines.factory.create_production_scoring_host",
                        lambda **kw: built.append(1) or host)
    return host, registry.get("liqe"), built


def _log(*args, **kwargs):
    pass


def test_scoring_unloads_after_a_batch_and_reloads_the_same_host(scoring_host):
    host, model, built = scoring_host
    runner = scoring.ScoringRunner()
    for batch in (1, 2):
        _run_batch(runner, lambda: runner._init_shared_scorer(_log))
        assert model.weights is None
        assert model.loads == batch
    assert runner._init_shared_scorer(_log) is True
    assert model.weights is not None and runner.shared_scorer is host
    assert built == [1]


def test_fix_db_run_unloads_too(scoring_host, monkeypatch):
    _, model, _ = scoring_host
    runner = scoring.ScoringRunner()
    monkeypatch.setattr(runner, "_fix_db_internal", lambda job_id: runner._init_shared_scorer(_log))
    assert runner.start_fix_db(1) == "Started"
    runner._thread.join(5)
    assert model.loads == 1 and model.weights is None


def test_scoring_unloads_when_the_phase_moves_to_the_gpu_runner(scoring_host, monkeypatch):
    _, model, _ = scoring_host
    runner = scoring.ScoringRunner()
    runner._init_shared_scorer(_log)
    remote = SimpleNamespace()
    monkeypatch.setattr("modules.remote_gpu.client.phase_is_remote", lambda phase: True)
    monkeypatch.setattr("modules.remote_gpu.proxies.create_remote_scoring_host", lambda: remote)
    assert runner._init_shared_scorer(_log) is True
    assert runner.shared_scorer is remote and model.weights is None


def test_a_mode_change_keeps_the_models_of_a_running_batch(scoring_host, monkeypatch):
    _, model, _ = scoring_host
    runner = scoring.ScoringRunner()
    remote = SimpleNamespace()
    during = []

    def batch():
        runner._init_shared_scorer(_log)
        monkeypatch.setattr("modules.remote_gpu.client.phase_is_remote", lambda phase: True)
        monkeypatch.setattr("modules.remote_gpu.proxies.create_remote_scoring_host", lambda: remote)
        with runner.model_lease.use():  # a single-image request on another thread
            runner._init_shared_scorer(_log)
            during.append(model.weights is not None)
        during.append(model.weights is not None)

    _run_batch(runner, batch)
    assert during == [True, True]
    assert runner.shared_scorer is remote and model.weights is None


def test_concurrent_requests_load_the_models_once(scoring_host):
    _, model, _ = scoring_host
    runner = scoring.ScoringRunner()
    threads = [threading.Thread(target=runner._init_shared_scorer, args=(_log,)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert model.loads == 1


def test_a_failed_load_leaves_no_partial_models(scoring_host):
    host, model, _ = scoring_host
    broken = CountingModel(ok=False)
    broken.name = "spaq"
    host.registry.register(broken)
    assert scoring.ScoringRunner()._init_shared_scorer(_log) is False
    assert model.loads == 1 and model.weights is None


def test_injected_scoring_engine_is_never_unloaded():
    engine = MultiModelHost(backend=SimpleNamespace(), registry=ModelRegistry())
    model = CountingModel()
    engine.registry.register(model)
    model.load()
    runner = scoring.ScoringRunner(scoring_engine=engine)
    _run_batch(runner)
    assert runner.shared_scorer is engine and model.weights is not None


def test_model_wrappers_unload_and_load_again(monkeypatch):
    monkeypatch.setattr("modules.liqe.LiqeScorer", lambda device: SimpleNamespace(available=True, VERSION="t"))
    liqe = LiqeModelWrapper()
    models = {}
    backend = SimpleNamespace(load_model=lambda n: bool(models.setdefault(n, True)),
                              unload_model=lambda n: models.pop(n, None))
    spaq = MusiqModelWrapper("spaq", backend)
    for wrapper in (liqe, spaq):
        assert wrapper.load() and wrapper.load_status == "loaded"
        wrapper.unload()
        assert wrapper.load_status == "unknown"
        assert wrapper.predict("x")["status"] == "not_loaded"
        assert wrapper.load()
    liqe.unload()
    spaq.unload()
    assert liqe.scorer is None and models == {}


def test_an_injected_wrapper_scorer_survives_unload():
    scorer = SimpleNamespace(available=True)
    wrapper = LiqeModelWrapper(scorer=scorer)
    wrapper.unload()
    assert wrapper.scorer is scorer and wrapper.load() is True


# --- embedded fallback of the GPU runner ------------------------------------


def _embedded(monkeypatch):
    from modules.remote_gpu import client
    from modules.remote_gpu.runtime import InferenceRuntime
    from modules.remote_gpu.server import ModelProvider

    registry = ModelRegistry()
    model = CountingModel()
    model.load()
    registry.register(model)
    provider = ModelProvider()
    provider._models = {"scoring": MultiModelHost(backend=SimpleNamespace(), registry=registry), "bioclip": Weights()}
    embedded = client.EmbeddedGpuClient()
    embedded._runtime = InferenceRuntime(provider)
    monkeypatch.setattr(client, "_embedded_client", embedded)
    return embedded, provider, model


def test_embedded_fallback_models_are_dropped_after_a_phase(monkeypatch):
    _, provider, model = _embedded(monkeypatch)
    _run_batch(SimpleNamespace(is_running=True))
    assert provider._models == {} and model.weights is None


def test_embedded_fallback_in_use_is_left_alone(monkeypatch):
    embedded, provider, model = _embedded(monkeypatch)
    held, finish = threading.Event(), threading.Event()

    def call():
        with embedded._admit():
            held.set()
            finish.wait(5)

    thread = threading.Thread(target=call)
    thread.start()
    assert held.wait(5)
    _run_batch(SimpleNamespace(is_running=True))
    finish.set()
    thread.join(5)
    assert model.weights is not None and "bioclip" in provider._models
