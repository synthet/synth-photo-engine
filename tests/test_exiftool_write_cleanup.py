"""An interrupted exiftool write must not block later writes to the same photo (af-q4w1v)."""
import logging
import os
import shutil
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from modules import exif_extractor, file_write_lock, metadata_runner, xmp

ORIGINAL = b"original bytes"


@pytest.fixture
def photo(tmp_path, monkeypatch):
    path = tmp_path / "photo.nef"
    path.write_bytes(ORIGINAL)
    monkeypatch.setattr(exif_extractor, "_get_exiftool_path", lambda: "exiftool")
    return path


def _temp(path):
    return path.with_name(path.name + "_exiftool_tmp")


# Stands in for exiftool: starts a write to its last argument and doesn't finish by itself.
FAKE_EXIFTOOL = """
import os, signal, sys, time
target, mode = sys.argv[-1], os.environ["FAKE_EXIFTOOL"]
partial = target + "_exiftool_tmp"
def interrupted(*_):
    if mode == "cleans up":
        os.unlink(partial)
    if mode == "finishes":
        os.replace(partial, target)
        print("1 image files updated", flush=True)
        os._exit(0)
    if mode != "hangs":
        os._exit(1)
signal.signal(signal.SIGINT, interrupted)
if mode != "stalls":
    with open(partial, "wb") as f:
        f.write(b"new bytes")
if mode == "replacing":
    os.unlink(target)
while True:
    time.sleep(0.1)
"""

posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows can't interrupt a single process")


@pytest.fixture
def fake_exiftool(tmp_path, monkeypatch):
    """Returns a function that puts a fake ``exiftool`` with the given behaviour on PATH."""
    folder = tmp_path / "bin"
    folder.mkdir()
    script = folder / "exiftool"
    script.write_text(f"#!{sys.executable}\n{FAKE_EXIFTOOL}")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder), prepend=os.pathsep)
    monkeypatch.setattr(exif_extractor, "get_exiftool_timeout_seconds", lambda **kw: 3)
    monkeypatch.setattr(exif_extractor, "EXIFTOOL_INTERRUPT_GRACE_SECONDS", 1)

    def use(mode):
        monkeypatch.setenv("FAKE_EXIFTOOL", mode)
        return [sys.executable, str(script)]

    return use


def _stub_exiftool(monkeypatch, run):
    monkeypatch.setattr(exif_extractor, "run_exiftool_write", lambda cmd, target: run(cmd))


def _write_id(path):
    return exif_extractor.write_image_unique_id(str(path), "abc")


def _write_rating(path):
    return xmp._write_metadata_embedded(str(path), rating=4)


def _write_gps(path):
    return xmp.write_gps_and_location_to_files(str(path), 1.0, 2.0, write_sidecar=False)


WRITES = pytest.mark.parametrize("write", [_write_id, _write_rating, _write_gps])


@posix_only
@WRITES
def test_timed_out_write_leaves_no_partial_file(photo, fake_exiftool, write):
    fake_exiftool("cleans up")
    assert write(photo) is False
    assert not _temp(photo).exists()
    assert photo.read_bytes() == ORIGINAL


@posix_only
def test_timed_out_gps_write_to_the_sidecar_leaves_no_partial_file(photo, fake_exiftool):
    sidecar = photo.with_suffix(".xmp")
    sidecar.write_bytes(ORIGINAL)
    fake_exiftool("cleans up")
    assert xmp.write_gps_and_location_to_files(str(photo), 1.0, 2.0, write_embedded=False) is False
    assert not _temp(sidecar).exists()
    assert sidecar.read_bytes() == ORIGINAL


@posix_only
def test_write_that_finishes_when_interrupted_counts_as_written(photo, fake_exiftool):
    result = exif_extractor.run_exiftool_write([*fake_exiftool("finishes"), str(photo)], str(photo))
    assert (result.returncode, result.stdout.strip()) == (0, "1 image files updated")
    assert photo.read_bytes() == b"new bytes"


def test_partial_file_of_a_killed_write_is_kept_and_reported(photo, fake_exiftool, caplog):
    with pytest.raises(subprocess.TimeoutExpired):
        exif_extractor.run_exiftool_write([*fake_exiftool("hangs"), str(photo)], str(photo))
    assert photo.read_bytes() == ORIGINAL
    assert _temp(photo).exists()
    assert f"{_temp(photo)} remains" in caplog.text


def test_only_copy_of_the_photo_is_never_deleted(photo, fake_exiftool, caplog):
    """exiftool can unlink the original before it renames the new file."""
    with pytest.raises(file_write_lock.WriteTargetMissingError, match="the only copy"):
        exif_extractor.run_exiftool_write([*fake_exiftool("replacing"), str(photo)], str(photo))
    assert _temp(photo).read_bytes() == b"new bytes"
    assert f"{_temp(photo)} is the only copy" in caplog.text


def test_partial_file_of_another_write_is_kept(photo, fake_exiftool):
    """The other write can start after ours, so checking for its file beforehand isn't enough."""
    cmd = [*fake_exiftool("stalls"), str(photo)]
    other = threading.Timer(1, _temp(photo).write_bytes, [b"another process"])
    other.start()
    with pytest.raises(subprocess.TimeoutExpired):
        exif_extractor.run_exiftool_write(cmd, str(photo))
    other.join()
    assert _temp(photo).read_bytes() == b"another process"


def test_refused_id_write_is_logged_with_its_reason(photo, monkeypatch, caplog):
    _stub_exiftool(
        monkeypatch, lambda cmd: SimpleNamespace(returncode=1, stderr="Error: Temporary file already exists")
    )
    with caplog.at_level(logging.ERROR):
        assert _write_id(photo) is False
    assert "Temporary file already exists" in caplog.text


def test_successful_id_write_runs_one_command(photo, monkeypatch):
    calls = []
    _stub_exiftool(monkeypatch, lambda cmd: calls.append(cmd) or SimpleNamespace(returncode=0, stderr=""))
    assert _write_id(photo) is True
    assert calls == [["exiftool", "-overwrite_original", "-ImageUniqueID=abc", str(photo)]]


def test_existing_id_is_not_written_again(photo, monkeypatch):
    monkeypatch.setattr(exif_extractor, "extract_exif", lambda path: {"image_unique_id": "old"})
    monkeypatch.setattr(exif_extractor, "write_image_unique_id", lambda *a: pytest.fail("wrote an existing ID"))
    assert exif_extractor.ensure_image_unique_id(str(photo), "new") == "old"


# Slows down a rename inside the real exiftool. With ``fail_first`` the first one fails, which makes
# exiftool unlink the original and rename again.
EXIFTOOL_CONFIG = """
require 'Image/ExifTool/Writer.pl';
{ no warnings 'redefine'; my $n = 0;
*Image::ExifTool::Rename = sub { my ($s, $o, $t) = @_; return 0 if FAIL_FIRST and ++$n == 1; sleep 60; return rename($o, $t); }; }
1;
"""


@posix_only
@pytest.mark.skipif(shutil.which("exiftool") is None, reason="needs exiftool")
@pytest.mark.parametrize("fail_first", [False, True])
def test_real_exiftool_timeout_never_loses_the_photo(tmp_path, monkeypatch, fail_first):
    from PIL import Image

    path = tmp_path / "photo.jpg"
    Image.new("RGB", (16, 16)).save(path)
    before = path.read_bytes()
    (tmp_path / ".ExifTool_config").write_text(EXIFTOOL_CONFIG.replace("FAIL_FIRST", str(int(fail_first))))
    monkeypatch.setattr(exif_extractor, "get_exiftool_timeout_seconds", lambda **kw: 5)
    with monkeypatch.context() as slow:
        slow.setenv("EXIFTOOL_HOME", str(tmp_path))
        if fail_first:
            with pytest.raises(file_write_lock.WriteTargetMissingError):
                _write_rating(path)
        else:
            assert _write_rating(path) is False
    if fail_first:
        assert not path.exists()
        with Image.open(_temp(path)) as survivor:
            survivor.load()
    else:
        assert path.read_bytes() == before
        assert not _temp(path).exists()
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
    monkeypatch.setattr(metadata_runner, "full_metadata", SimpleNamespace(try_store_full_metadata=lambda *a: None))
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
