"""An interrupted exiftool write must not block later writes to the same photo (af-q4w1v)."""
import logging
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from modules import exif_extractor, metadata_runner, xmp

ORIGINAL = b"original bytes"


@pytest.fixture
def photo(tmp_path, monkeypatch):
    path = tmp_path / "photo.nef"
    path.write_bytes(ORIGINAL)
    monkeypatch.setattr(exif_extractor, "_get_exiftool_path", lambda: "exiftool")
    return path


def _temp(path):
    return path.with_name(path.name + "_exiftool_tmp")


def _stub_exiftool(monkeypatch, run):
    """Replace only exiftool: ``platform`` starts processes through ``subprocess`` as well."""
    real_run = subprocess.run
    monkeypatch.setattr(
        "subprocess.run", lambda cmd, **kw: run(cmd, **kw) if cmd[0] == "exiftool" else real_run(cmd, **kw)
    )


def _killed_write(cmd, **kwargs):
    """What a timed-out exiftool leaves: a partial copy next to an unchanged file."""
    with open(f"{cmd[-1]}_exiftool_tmp", "wb") as f:
        f.write(b"part")
    raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])


def _write_id(path):
    return exif_extractor.write_image_unique_id(str(path), "abc")


def _write_rating(path):
    return xmp._write_metadata_embedded(str(path), rating=4)


def _write_gps(path):
    return xmp.write_gps_and_location_to_files(str(path), 1.0, 2.0, write_sidecar=False)


WRITES = pytest.mark.parametrize("write", [_write_id, _write_rating, _write_gps])


@WRITES
def test_timed_out_write_removes_its_partial_file(photo, monkeypatch, write):
    _stub_exiftool(monkeypatch, _killed_write)
    assert write(photo) is False
    assert not _temp(photo).exists()
    assert photo.read_bytes() == ORIGINAL


def test_timed_out_gps_write_to_the_sidecar_removes_its_partial_file(photo, monkeypatch):
    sidecar = photo.with_suffix(".xmp")
    sidecar.write_bytes(ORIGINAL)
    _stub_exiftool(monkeypatch, _killed_write)
    assert xmp.write_gps_and_location_to_files(str(photo), 1.0, 2.0, write_embedded=False) is False
    assert not _temp(sidecar).exists()
    assert sidecar.read_bytes() == ORIGINAL


@WRITES
def test_partial_file_from_before_the_write_is_kept(photo, monkeypatch, write):
    _temp(photo).write_bytes(b"another process")

    def run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    _stub_exiftool(monkeypatch, run)
    assert write(photo) is False
    assert _temp(photo).read_bytes() == b"another process"


def test_refused_id_write_is_logged_with_its_reason(photo, monkeypatch, caplog):
    _stub_exiftool(
        monkeypatch, lambda cmd, **kw: SimpleNamespace(returncode=1, stderr="Error: Temporary file already exists")
    )
    with caplog.at_level(logging.ERROR):
        assert _write_id(photo) is False
    assert "Temporary file already exists" in caplog.text


def test_successful_id_write_runs_one_command(photo, monkeypatch):
    calls = []
    _stub_exiftool(monkeypatch, lambda cmd, **kw: calls.append(cmd) or SimpleNamespace(returncode=0, stderr=""))
    assert _write_id(photo) is True
    assert calls == [["exiftool", "-overwrite_original", "-ImageUniqueID=abc", str(photo)]]


def test_existing_id_is_not_written_again(photo, monkeypatch):
    monkeypatch.setattr(exif_extractor, "extract_exif", lambda path: {"image_unique_id": "old"})
    monkeypatch.setattr(exif_extractor, "write_image_unique_id", lambda *a: pytest.fail("wrote an existing ID"))
    assert exif_extractor.ensure_image_unique_id(str(photo), "new") == "old"


@pytest.mark.skipif(shutil.which("exiftool") is None, reason="needs exiftool")
def test_next_write_succeeds_after_a_timeout(tmp_path, monkeypatch):
    from PIL import Image

    path = tmp_path / "photo.jpg"
    Image.new("RGB", (16, 16)).save(path)
    with monkeypatch.context() as broken:
        _stub_exiftool(broken, _killed_write)
        assert _write_rating(path) is False
    assert _write_rating(path) is True


@pytest.mark.parametrize("embedded, snapshot, warned", [
    ("abc", {}, False),
    (None, {"image_unique_id": "not written into the file"}, True),
])
def test_metadata_run_reports_an_id_that_was_not_written(photo, tmp_path, monkeypatch, embedded, snapshot, warned):
    thumb = tmp_path / "thumb.jpg"
    thumb.write_bytes(b"jpg")
    statuses, reported, logged = [], [], []
    monkeypatch.setattr(metadata_runner, "db", SimpleNamespace(
        set_image_phase_status=lambda image_id, phase, status, **kw: statuses.append(status),
        update_image_uuid=lambda *a: None,
        update_image_thumbnail_paths=lambda *a: True,
    ))
    monkeypatch.setattr(metadata_runner, "exif_extractor", SimpleNamespace(
        ensure_image_unique_id=lambda *a: embedded, extract_and_upsert_exif=lambda *a: None,
    ))
    monkeypatch.setattr(metadata_runner, "xmp", SimpleNamespace(
        write_image_unique_id=lambda *a: True, extract_and_upsert_xmp=lambda *a: None,
    ))
    monkeypatch.setattr(metadata_runner.thumbnails, "get_thumb_path", lambda path: str(thumb))
    result = metadata_runner.MetadataRunner()._process_metadata_image_row(
        {"id": 1, "file_path": str(photo), "uuid": "abc"},
        skip_existing=False,
        job_id=7,
        report_collector=SimpleNamespace(record_after=lambda image_id, after, action: reported.append((after, action))),
        log=lambda msg, level="INFO", image_id=None: logged.append((level, msg)),
        processed_count=0,
        skipped_count=0,
    )
    assert result == (1, 0)
    assert statuses[-1] == metadata_runner.PhaseStatus.DONE
    assert reported == [(snapshot, "processed")]
    assert any(level == "WARNING" and "ImageUniqueID" in msg for level, msg in logged) is warned
