"""A CLIP vector stored by culling is reused by a keyword run with the same model, and only then.

Both real code paths meet in an in-memory store that keeps the version stamp and
filters on it, as the SQL does. The model loaders are faked: no DB, GPU or weights.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import numpy as np
import pytest

from modules import config, db, tagging, tagging_image_processor
from modules import embedding_extractors as ee
from modules.embedding_spaces import CLIP_IMAGE_DIM, CLIP_IMAGE_SPACE_CODE

DEFAULT = "openai/clip-vit-base-patch32"
OTHER = "example/other-clip"
IMAGE_ID = 7


def _vector(model_id):
    """A vector that shows which model made it."""
    vec = np.zeros(CLIP_IMAGE_DIM, dtype=np.float32)
    vec[sum(model_id.encode()) % CLIP_IMAGE_DIM] = 1.0
    return vec


@pytest.fixture
def world(monkeypatch):
    sections = {"tagging": {}, "embeddings": {}}
    rows = {}
    loaded = []

    def upsert(space, new_rows):
        for image_id, vec, version in new_rows:
            rows[(space, image_id)] = (np.asarray(vec, dtype=np.float32), version)
        return len(new_rows)

    def lookup(space, ids, *, model_version=None):
        found = {i: rows[(space, i)] for i in ids if (space, i) in rows}
        return {i: v.tobytes() for i, (v, stamp) in found.items() if model_version in (None, stamp)}

    class FakeModel:
        def __init__(self, model_id):
            self.model_id = model_id

        @classmethod
        def from_pretrained(cls, model_id, **_kwargs):
            loaded.append(model_id)
            return cls(model_id)

        def to(self, _device):
            return self

        def eval(self):
            return self

    def embed_paths(self, paths, batch_size=32, **_kwargs):
        self.load()
        return np.stack([_vector(self._model.model_id) for _ in paths]), list(paths)

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(float16="f16", float32="f32"))
    monkeypatch.setitem(
        sys.modules, "transformers", SimpleNamespace(CLIPModel=FakeModel, CLIPProcessor=FakeModel)
    )
    monkeypatch.setattr(config, "get_config_section", lambda name: sections.get(name, {}))
    monkeypatch.setattr(db, "update_image_embeddings_batch_for_space", upsert)
    monkeypatch.setattr(db, "get_image_embeddings_batch_for_space", lookup)
    monkeypatch.setattr(ee.CullingEmbedder, "embed_paths", embed_paths)
    return SimpleNamespace(sections=sections, rows=rows, loaded=loaded)


def _configure(world, clip_model=None, pin=None):
    world.sections["tagging"] = {"clip_model": clip_model} if clip_model else {}
    world.sections["embeddings"] = {"model_versions": {CLIP_IMAGE_SPACE_CODE: pin}} if pin else {}


def _cull(space=CLIP_IMAGE_SPACE_CODE, **kwargs):
    embedder = ee.CullingEmbedder(space, device="cpu", fp16=False)
    assert ee.generate_and_persist(space, [(IMAGE_ID, "/fake.jpg")], embedder=embedder, **kwargs) == 1


def _keyword_run():
    """Run the real keyword inference step; return the stored vector the scorer was given."""
    given = []

    class Scorer(tagging.KeywordScorer):
        def predict(self, image_path, image_embedding=None, **_kwargs):
            given.append(image_embedding)
            encoded = _vector(self.model_name) if image_embedding is None else image_embedding
            self.last_image_embedding = encoded
            return ["bird"]

    runner = tagging.TaggingRunner()
    runner.scorer = Scorer(device="cpu")
    tagging_image_processor._run_inference(
        runner, {"id": IMAGE_ID}, inference_path="/fake.jpg", custom_keywords=["bird"],
        generate_captions=False, write_keyword_relevance=False,
    )
    [embedding] = given
    return embedding


@pytest.mark.parametrize("clip_model, pin", [
    (None, None),
    (None, DEFAULT),
    (OTHER, None),
    (OTHER, "pinned-version"),
])
def test_keyword_run_reuses_the_vector_culling_stored(world, clip_model, pin):
    _configure(world, clip_model, pin)
    _cull()
    reused = _keyword_run()
    assert reused is not None, f"stored as {world.rows[(CLIP_IMAGE_SPACE_CODE, IMAGE_ID)][1]!r}"
    np.testing.assert_array_equal(reused, _vector(clip_model or DEFAULT))


@pytest.mark.parametrize("culled_with, tagged_with", [(None, OTHER), (OTHER, None), (OTHER, DEFAULT)])
def test_keyword_run_ignores_a_vector_culling_made_with_another_model(world, culled_with, tagged_with):
    _configure(world, culled_with)
    _cull()
    _configure(world, tagged_with)
    assert _keyword_run() is None
    # The run stores its own vector, so the next one can reuse it.
    np.testing.assert_array_equal(_keyword_run(), _vector(tagged_with or DEFAULT))


@pytest.mark.parametrize("made_by, clip_model", [(OTHER, None), (DEFAULT, OTHER)])
def test_stamp_from_before_the_fix_is_not_trusted(world, made_by, clip_model):
    # Culling used to write this stamp whichever CLIP model it had loaded.
    world.rows[(CLIP_IMAGE_SPACE_CODE, IMAGE_ID)] = (_vector(made_by), f"hf_clip:{DEFAULT}")
    _configure(world, clip_model)
    assert _keyword_run() is None


@pytest.mark.parametrize("clip_model", [None, OTHER])
def test_culling_stamps_the_clip_model_it_loaded(world, clip_model):
    _configure(world, clip_model)
    _cull()
    _, stamp = world.rows[(CLIP_IMAGE_SPACE_CODE, IMAGE_ID)]
    assert set(world.loaded) == {stamp} == {clip_model or DEFAULT}


def test_an_explicit_version_still_wins(world):
    _configure(world, pin="pinned-version")
    _cull(model_version="explicit")
    assert world.rows[(CLIP_IMAGE_SPACE_CODE, IMAGE_ID)][1] == "explicit"


def test_other_culling_towers_keep_their_stamp(world, monkeypatch):
    space = "openclip_l14_laion2b_image"
    _configure(world, OTHER, "pinned-version")
    monkeypatch.setattr(ee.CullingEmbedder, "embed_paths", lambda self, paths, **_k: (np.ones((1, 768)), paths))
    _cull(space)
    assert world.rows[(space, IMAGE_ID)][1] == "open_clip:ViT-L-14"
