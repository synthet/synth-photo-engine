"""MobileNetV2 torch port of the Keras weights (af-gtiww T-1, af-vbhl9)."""

import builtins

import numpy as np
import pytest

torch = pytest.importorskip("torch")
h5py = pytest.importorskip("h5py")

from modules.engines import mobilenet_v2_torch as mnv2  # noqa: E402


def _write_keras_style_h5(model, path):
    """Write ``model``'s parameters as a Keras 2 weights file (the production layer names)."""
    with h5py.File(path, "w") as f:
        layers = []

        def put(layer, arrays):
            g = f.create_group(layer)
            names = []
            for key, arr in arrays.items():
                name = f"{layer}/{key}:0"
                g.create_dataset(name, data=arr)
                names.append(name.encode())
            g.attrs["weight_names"] = names
            layers.append(layer.encode())

        def conv(seq, layer, depthwise=False):
            w = next(m for m in seq if isinstance(m, torch.nn.Conv2d)).weight.detach().numpy()
            key = "depthwise_kernel" if depthwise else "kernel"
            put(layer, {key: w.transpose(2, 3, 0, 1) if depthwise else w.transpose(2, 3, 1, 0)})

        def bn(seq, layer):
            b = next(m for m in seq if isinstance(m, torch.nn.BatchNorm2d))
            put(layer, {
                "gamma": b.weight.detach().numpy(), "beta": b.bias.detach().numpy(),
                "moving_mean": b.running_mean.numpy(), "moving_variance": b.running_var.numpy(),
            })

        conv(model.stem, "Conv1")
        bn(model.stem, "bn_Conv1")
        for i, block in enumerate(model.blocks):
            for part in ("expand", "depthwise", "project"):
                seq = getattr(block, part)
                if seq is not None:
                    conv(seq, f"mobl{i}_conv_{i}_{part}", depthwise=part == "depthwise")
                    bn(seq, f"bn{i}_conv_{i}_bn_{part}")
        conv(model.head, "Conv_1")
        bn(model.head, "Conv_1_bn")
        f.attrs["layer_names"] = layers


def _randomized_model(seed=0):
    torch.manual_seed(seed)
    model = mnv2._build_model()
    with torch.no_grad():
        for p in model.parameters():
            p.copy_(torch.randn_like(p) * 0.1)
        for m in model.modules():
            if isinstance(m, torch.nn.BatchNorm2d):
                m.running_mean.copy_(torch.randn_like(m.running_mean) * 0.1)
                m.running_var.copy_(torch.rand_like(m.running_var) + 0.5)
    return model.eval()


def test_preprocess_matches_keras_tf_mode():
    x = np.array([[0.0, 127.5, 255.0]], dtype=np.float32)
    np.testing.assert_allclose(mnv2.preprocess_input(x), [[-1.0, 0.0, 1.0]])


def test_architecture_is_mobilenet_v2_gap():
    model = mnv2._build_model().eval()
    assert len(model.blocks) == 17
    assert sum(p.numel() for p in model.parameters()) == 2_223_872  # Keras MobileNetV2 no-top trainable params
    with torch.inference_mode():
        out = model(torch.zeros(2, 3, 224, 224))
    assert tuple(out.shape) == (2, 1280)


def test_keras_weights_load_into_the_matching_layers(tmp_path):
    source = _randomized_model(seed=1)
    h5_path = tmp_path / mnv2.WEIGHTS_FILE
    _write_keras_style_h5(source, h5_path)

    embedder = mnv2.TorchMobileNetV2Embedder(device="cpu", weights_path=h5_path)

    for (name, a), b in zip(source.state_dict().items(), embedder.model.state_dict().values()):
        assert torch.equal(a, b), name
    batch = np.random.default_rng(0).uniform(-1, 1, (2, 224, 224, 3)).astype(np.float32)
    with torch.inference_mode():
        expected = source(torch.from_numpy(batch).permute(0, 3, 1, 2)).numpy()
    np.testing.assert_allclose(embedder.predict(batch, verbose=0), expected, rtol=1e-5, atol=1e-5)


@pytest.mark.parametrize("before", [True, False])
@pytest.mark.parametrize("fails", [False, True])
def test_predict_runs_without_tf32_and_restores_it(monkeypatch, before, fails):
    monkeypatch.setattr(torch.backends.cudnn, "allow_tf32", before)
    seen = []

    def model(x):
        seen.append(torch.backends.cudnn.allow_tf32)
        if fails:
            raise RuntimeError("out of memory")
        return x.mean(dim=(2, 3))

    embedder = mnv2.TorchMobileNetV2Embedder.__new__(mnv2.TorchMobileNetV2Embedder)
    embedder.device, embedder.model = "cpu", model
    batch = np.zeros((1, 8, 8, 3), dtype=np.float32)
    if fails:
        with pytest.raises(RuntimeError, match="out of memory"):
            embedder.predict(batch)
    else:
        assert embedder.predict(batch).shape == (1, 3)

    assert seen == [False]
    assert torch.backends.cudnn.allow_tf32 is before


def test_tf_same_padding_on_stride_two():
    """TF 'same' pads stride-2 layers bottom/right only on even sizes, evenly on odd ones."""
    model = mnv2._build_model()
    pad = model.stem[0]
    assert tuple(pad(torch.zeros(1, 1, 224, 224)).shape[2:]) == (225, 225)
    assert tuple(pad(torch.zeros(1, 1, 7, 7)).shape[2:]) == (9, 9)
    x = torch.ones(1, 1, 4, 4)
    padded = pad(x)
    assert padded[0, 0, 0].sum() == 4 and padded[0, 0, -1].sum() == 0  # top row kept, bottom row added


def test_missing_weights_are_downloaded_and_checked(tmp_path, monkeypatch):
    target = tmp_path / "models" / mnv2.WEIGHTS_FILE

    def fake_retrieve(url, dest):
        assert url == mnv2.WEIGHTS_URL
        dest.write_bytes(b"not the weights")

    monkeypatch.setattr(mnv2.urllib.request, "urlretrieve", fake_retrieve)
    with pytest.raises(RuntimeError, match="checksum"):
        mnv2.ensure_weights(target)
    assert not target.exists()


@pytest.mark.parametrize("processing", [{}, {"mobilenet_engine": None}, {"mobilenet_engine": "torch"}])
@pytest.mark.parametrize("on_runner", [False, True])
def test_torch_port_is_the_default_without_tensorflow(monkeypatch, tmp_path, processing, on_runner):
    from modules import clustering, config

    monkeypatch.setattr(clustering, "DEFAULT_CACHE_DIR", str(tmp_path))

    class Stub:
        device = "cpu"

    real_section = config.get_config_section

    def section(name):
        if name == "processing":
            return processing
        return real_section(name)

    real_import = builtins.__import__

    def no_tensorflow(name, *args, **kwargs):
        if name.split(".")[0] == "tensorflow":
            raise AssertionError("TensorFlow imported on the torch path")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(config, "get_config_section", section)
    monkeypatch.setattr(mnv2, "TorchMobileNetV2Embedder", Stub)
    monkeypatch.setattr("modules.remote_gpu.client.phase_is_remote", lambda phase: False)
    monkeypatch.setattr(builtins, "__import__", no_tensorflow)

    if on_runner:
        from modules.remote_gpu.server import ModelProvider

        model = ModelProvider().embedding_model()
    else:
        engine = clustering.ClusteringEngine()
        engine.load_model()
        model = engine.model

    assert isinstance(model, Stub)


def test_tensorflow_engine_is_still_selectable(monkeypatch, tmp_path):
    import sys
    from types import ModuleType

    from modules import clustering, config

    keras_model = object()
    applications = ModuleType("tensorflow.keras.applications")
    applications.MobileNetV2 = lambda **kwargs: keras_model
    for name in ("tensorflow", "tensorflow.keras"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    monkeypatch.setitem(sys.modules, "tensorflow.keras.applications", applications)
    monkeypatch.setattr(config, "get_config_section", lambda name: {"mobilenet_engine": "tensorflow"})
    monkeypatch.setattr("modules.remote_gpu.client.phase_is_remote", lambda phase: False)

    engine = clustering.ClusteringEngine(cache_dir=str(tmp_path))
    engine.load_model()

    assert engine.model is keras_model


def test_matches_keras_on_the_production_weights():
    """Parity with the production Keras model; runs where TensorFlow and the cached weights exist."""
    if not mnv2.keras_weights_path().is_file():
        pytest.skip("Keras MobileNetV2 weights not cached")
    keras = pytest.importorskip("tensorflow.keras.applications")

    x = np.random.default_rng(904).uniform(0, 255, (4, 224, 224, 3)).astype(np.float32)
    xp = mnv2.preprocess_input(x)
    tf_emb = keras.MobileNetV2(weights="imagenet", include_top=False, pooling="avg",
                               input_shape=(224, 224, 3)).predict(xp, verbose=0)
    torch_emb = mnv2.TorchMobileNetV2Embedder(device="cpu").predict(xp)

    cos = (tf_emb * torch_emb).sum(1) / np.linalg.norm(tf_emb, axis=1) / np.linalg.norm(torch_emb, axis=1)
    assert cos.min() >= 0.9999
