"""Embedding-only BLIP backfill: same vectors as the keywords phase, and no other writes."""

from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image

from scripts.maintenance import backfill_blip_embeddings as backfill

SPACE = "blip_vit_b16_image"
MODEL = "Salesforce/blip-image-captioning-base"


class FakeProcessor:
    def __call__(self, image, return_tensors):
        assert return_tensors == "pt"
        return {"pixel_values": Mock(to=lambda device: ("pixels", image.size, device))}


@pytest.fixture
def captioner():
    """A loaded CaptionGenerator stand-in whose ``generate`` must never run."""
    return SimpleNamespace(
        model_name=MODEL,
        device="cpu",
        processor=FakeProcessor(),
        model=object(),
        load_model=Mock(),
        generate=Mock(side_effect=AssertionError("the backfill must not caption")),
    )


@pytest.fixture
def images(tmp_path):
    def make(name, size):
        path = tmp_path / name
        Image.new("RGB", size).save(path)
        return str(path)

    return make


def _row(image_id, file_path, thumbnail_path=""):
    return {"id": image_id, "file_path": file_path, "thumbnail_path": thumbnail_path, "thumbnail_path_win": None}


@pytest.fixture
def store(monkeypatch):
    from modules import db, embeddings_extract

    written = []

    def upsert(space, rows):
        written.append((space, rows))
        return len(rows)

    monkeypatch.setattr(db, "update_image_embeddings_batch_for_space", upsert)
    for name in ("update_image_fields_batch", "update_image_keywords_for_image", "set_image_phase_status"):
        monkeypatch.setattr(db, name, Mock(side_effect=AssertionError(f"{name} must not be called")))
    monkeypatch.setattr(
        embeddings_extract, "extract_blip_image_features",
        lambda model, pixels: np.full(768, pixels[1][0], dtype=np.float32),
    )
    return written


def test_writes_only_the_blip_space_without_captioning(captioner, images, store):
    rows = [_row(i, images(f"{i}.jpg", (10 + i, 8))) for i in (1, 2, 3)]

    persisted, failed = backfill.embed_rows(rows, captioner, chunk_size=2)

    assert (persisted, failed) == (3, [])
    assert [space for space, _ in store] == [SPACE, SPACE]
    flat = [r for _, chunk in store for r in chunk]
    assert [(r[0], r[1][0], r[2]) for r in flat] == [(1, 11.0, MODEL), (2, 12.0, MODEL), (3, 13.0, MODEL)]
    captioner.generate.assert_not_called()


def test_inputs_match_the_keywords_phase(captioner, images, store):
    thumb = images("thumb.jpg", (20, 8))
    rows = [
        _row(1, "/mnt/d/Photos/a.nef", thumb),                  # RAW: thumbnail
        _row(2, images("original.jpg", (30, 8)), thumb),        # JPEG: the original, not the thumbnail
    ]

    backfill.embed_rows(rows, captioner)

    assert [r[1][0] for r in store[0][1]] == [20.0, 30.0]


def test_unreadable_and_empty_results_are_named_and_not_written(captioner, images, store, monkeypatch, caplog):
    from modules import embeddings_extract

    good, empty = images("good.jpg", (11, 8)), images("empty.jpg", (99, 8))
    extract = embeddings_extract.extract_blip_image_features
    monkeypatch.setattr(
        embeddings_extract, "extract_blip_image_features",
        lambda model, pixels: None if pixels[1][0] == 99 else extract(model, pixels),
    )
    rows = [_row(1, "/nonexistent/a.jpg"), _row(2, good), _row(3, empty)]

    persisted, failed = backfill.embed_rows(rows, captioner)

    assert (persisted, failed) == (1, [1, 3])
    assert [r[0] for r in store[0][1]] == [2]
    assert "image_id=1" in caplog.text and "image_id=3" in caplog.text


def test_a_failed_write_names_its_images(captioner, images, store, monkeypatch, caplog):
    from modules import db

    results = iter([0, 1])  # the helper logs a database error and returns 0 for that chunk
    monkeypatch.setattr(db, "update_image_embeddings_batch_for_space", lambda space, rows: next(results))
    rows = [_row(i, images(f"{i}.jpg", (10 + i, 8))) for i in (1, 2, 3)]

    assert backfill.embed_rows(rows, captioner, chunk_size=2) == (1, [1, 2])
    assert "image_ids=[1, 2]" in caplog.text


@pytest.fixture
def cli(monkeypatch, captioner):
    from modules import db, embedding_spaces, tagging

    monkeypatch.setattr(db, "_get_db_engine", lambda: "postgres")
    monkeypatch.setattr(embedding_spaces, "get_embedding_space_id", lambda code: 4)
    select = Mock(return_value=[_row(1, "a.jpg")])
    monkeypatch.setattr(db, "get_images_missing_embedding_for_space", select)
    make = Mock(return_value=captioner)
    monkeypatch.setattr(tagging, "CaptionGenerator", make)
    # The GPU-runner proxy would send the work (and caption it) on another PC.
    monkeypatch.setattr(tagging, "new_caption_generator", Mock(side_effect=AssertionError("local model only")))
    return SimpleNamespace(select=select, make=make)


def test_dry_run_counts_missing_rows_and_loads_no_model(cli):
    assert backfill.main(["--limit", "5", "--dry-run"]) == 0
    cli.select.assert_called_once_with(SPACE, limit=5, raise_on_error=True)
    cli.make.assert_not_called()


def test_folder_id_restricts_the_selection(cli, monkeypatch):
    from modules import db_postgres

    monkeypatch.setattr(db_postgres, "execute_select_one", lambda sql, params: {"path": "/mnt/d/Photos/x"})
    assert backfill.main(["--folder-id", "9", "--dry-run"]) == 0
    cli.select.assert_called_once_with(
        SPACE, limit=None, raise_on_error=True, folder_path="/mnt/d/Photos/x"
    )


def test_unknown_folder_id_is_refused(cli, monkeypatch):
    from modules import db_postgres

    monkeypatch.setattr(db_postgres, "execute_select_one", lambda sql, params: None)
    assert backfill.main(["--folder-id", "9"]) == 2
    cli.select.assert_not_called()


@pytest.mark.parametrize(("result", "code"), [((1, []), 0), ((0, [1]), 1), ((0, []), 1)])
def test_exit_code_reports_an_incomplete_run(cli, monkeypatch, result, code):
    cli.select.side_effect = [[_row(1, "a.jpg")], []]
    monkeypatch.setattr(backfill, "embed_rows", Mock(return_value=result))
    assert backfill.main(["--device", "cpu"]) == code
    cli.make.assert_called_once_with(device="cpu")


def test_a_lost_commit_is_found_by_asking_the_database(cli, monkeypatch, caplog):
    """Ids 1 and 2 were selected and counted as stored; 2 is still missing, and 3 was never selected."""
    cli.select.side_effect = [
        [_row(1, "a.jpg"), _row(2, "b.jpg")],
        [_row(2, "b.jpg"), _row(3, "c.jpg")],
    ]
    monkeypatch.setattr(backfill, "embed_rows", Mock(return_value=(2, [])))

    assert backfill.main(["--limit", "2"]) == 1
    assert "not in the database: 1 image(s): [2]" in caplog.text
    cli.select.assert_called_with(SPACE, limit=None, raise_on_error=True)


def test_an_error_in_the_final_check_is_not_reported_as_complete(cli, monkeypatch):
    cli.select.side_effect = [[_row(1, "a.jpg")], RuntimeError("connection lost")]
    monkeypatch.setattr(backfill, "embed_rows", Mock(return_value=(1, [])))
    with pytest.raises(RuntimeError, match="connection lost"):
        backfill.main([])


def test_unregistered_space_is_refused_not_reported_as_complete(cli, monkeypatch):
    from modules import embedding_spaces

    monkeypatch.setattr(embedding_spaces, "get_embedding_space_id", lambda code: None)
    assert backfill.main(["--dry-run"]) == 2
    cli.select.assert_not_called()


def test_non_postgres_engine_is_refused(cli, monkeypatch):
    from modules import db

    monkeypatch.setattr(db, "_get_db_engine", lambda: "api")
    assert backfill.main([]) == 2
    cli.select.assert_not_called()


@pytest.mark.parametrize("raise_on_error", [True, False])
def test_failed_selection_query_is_not_reported_as_complete(monkeypatch, raise_on_error):
    """The real helper: it re-raises when asked, and keeps returning [] for its other callers."""
    from modules import db, db_legacy, db_postgres, embedding_spaces

    monkeypatch.setattr(db_legacy, "_get_db_engine", lambda: "postgres")
    monkeypatch.setattr(embedding_spaces, "get_embedding_space_id", lambda code: 4)
    monkeypatch.setattr(db_postgres, "execute_select", Mock(side_effect=RuntimeError("connection lost")))
    if raise_on_error:
        with pytest.raises(RuntimeError, match="connection lost"):
            db.get_images_missing_embedding_for_space(SPACE, raise_on_error=True)
    else:
        assert db.get_images_missing_embedding_for_space(SPACE) == []


def test_selection_error_stops_the_script(cli):
    cli.select.side_effect = RuntimeError("connection lost")
    with pytest.raises(RuntimeError, match="connection lost"):
        backfill.main([])
    cli.make.assert_not_called()
