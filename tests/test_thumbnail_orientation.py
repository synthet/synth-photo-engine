"""Generated thumbnails must have upright pixels even when the source uses EXIF rotation."""

import shutil
import subprocess
from types import SimpleNamespace

import pytest
from PIL import Image

from modules import thumbnails


def test_generate_jpeg_thumbnail_bakes_exif_orientation(tmp_path, monkeypatch):
    source = tmp_path / "portrait.jpg"
    thumbnail = tmp_path / "thumbnail.jpg"
    image = Image.new("RGB", (40, 20), "red")
    exif = Image.Exif()
    exif[274] = 8
    image.save(source, exif=exif)
    monkeypatch.setattr(thumbnails, "get_thumb_path", lambda _: str(thumbnail))

    result = thumbnails.generate_thumbnail(str(source))

    assert result == str(thumbnail)
    with Image.open(thumbnail) as generated:
        assert generated.size == (20, 40)
        assert generated.getexif().get(274) in (None, 1)


def _raw_preview_setup(tmp_path, monkeypatch, embedded):
    """Run generate_preview on a fake NEF and return the exiftool argument lists it ran."""
    import sys
    import types

    source = tmp_path / "frame.nef"
    source.write_bytes(b"raw")
    preview = tmp_path / "preview.jpg"
    monkeypatch.setattr(thumbnails, "ensure_preview_dir", lambda: None)
    monkeypatch.setattr(thumbnails, "get_preview_filename", lambda _: str(preview))
    monkeypatch.setattr(thumbnails, "extract_embedded_jpeg", lambda *a, **k: embedded)

    class _Raw:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def postprocess(self, **_):
            # libraw has already applied the camera rotation: portrait pixels.
            return __import__("numpy").zeros((40, 20, 3), dtype="uint8")

    monkeypatch.setitem(sys.modules, "rawpy", types.SimpleNamespace(imread=lambda _: _Raw()))
    monkeypatch.setattr(thumbnails.shutil, "which", lambda name: "/usr/bin/" + name)
    calls = []
    monkeypatch.setattr(thumbnails.subprocess, "run", lambda cmd, **_: calls.append(cmd))

    result = thumbnails.generate_preview(str(source))

    assert result == str(preview)
    return [c for c in calls if "-Orientation" in c]


def test_rawpy_preview_is_not_tagged_with_source_orientation(tmp_path, monkeypatch):
    orientation_copies = _raw_preview_setup(tmp_path, monkeypatch, embedded=None)

    assert orientation_copies == []


def test_embedded_preview_still_gets_source_orientation(tmp_path, monkeypatch):
    embedded = Image.new("RGB", (1200, 800), "red")

    orientation_copies = _raw_preview_setup(tmp_path, monkeypatch, embedded=embedded)

    assert len(orientation_copies) == 1


def _fake_raw(tmp_path, monkeypatch, copies):
    """A portrait NEF whose extracted JPEG has landscape pixels. ``copies`` are the outcomes of the tag copies."""
    source = tmp_path / "portrait.nef"
    source.write_bytes(b"raw")
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(thumbnails, "ensure_preview_dir", lambda: None)
    monkeypatch.setattr(thumbnails, "get_preview_filename", lambda _: str(out / "preview.jpg"))
    monkeypatch.setattr(thumbnails, "get_thumb_path", lambda _: str(out / "thumb.jpg"))
    monkeypatch.setattr(thumbnails, "extract_embedded_jpeg", lambda *a, **k: Image.new("RGB", (1200, 800), "red"))
    monkeypatch.setattr(thumbnails.shutil, "which", lambda name: name if name == "exiftool" else None)

    def _no_rawpy(_):
        raise OSError("unsupported RAW")

    monkeypatch.setitem(__import__("sys").modules, "rawpy", SimpleNamespace(imread=_no_rawpy))
    timeouts = []
    real_run = subprocess.run

    def run(cmd, **kwargs):
        if cmd[0] != "exiftool":  # ``platform`` starts a process on Windows
            return real_run(cmd, **kwargs)
        timeout = kwargs["timeout"]
        target, partial = cmd[-1], thumbnails.Path(f"{cmd[-1]}_exiftool_tmp")
        assert not partial.exists(), "exiftool refuses to write while its partial file exists"
        timeouts.append(timeout)
        if copies.pop(0) == "timeout":
            partial.write_bytes(b"part")
            raise subprocess.TimeoutExpired(cmd, timeout)
        with Image.open(target) as img:
            img.load()
            exif = Image.Exif()
            exif[274] = 8
            img.save(target, "JPEG", exif=exif)

    monkeypatch.setattr(thumbnails.subprocess, "run", run)
    return source, out, timeouts


GENERATORS = pytest.mark.parametrize("generate", [thumbnails.generate_thumbnail, thumbnails.generate_preview])


@GENERATORS
def test_raw_whose_orientation_copy_times_out_leaves_no_file(tmp_path, monkeypatch, generate):
    source, out, timeouts = _fake_raw(tmp_path, monkeypatch, ["timeout", "timeout"])

    assert generate(str(source)) is None
    assert list(out.iterdir()) == []
    assert timeouts == list(thumbnails.EXIFTOOL_TIMEOUTS)


@GENERATORS
def test_raw_orientation_copy_is_retried_after_a_timeout(tmp_path, monkeypatch, generate):
    source, out, _ = _fake_raw(tmp_path, monkeypatch, ["timeout", "ok"])

    result = generate(str(source))

    assert [str(p) for p in out.iterdir()] == [result]
    with Image.open(result) as generated:
        assert generated.width > generated.height
        assert generated.getexif().get(274) == 8


@GENERATORS
def test_raw_is_tagged_once_when_nothing_times_out(tmp_path, monkeypatch, generate):
    source, _, timeouts = _fake_raw(tmp_path, monkeypatch, ["ok"])

    with Image.open(generate(str(source))) as generated:
        assert generated.width > generated.height  # pixels not rotated as well
        assert generated.getexif().get(274) == 8
    assert len(timeouts) == 1


@pytest.mark.skipif(shutil.which("exiftool") is None, reason="needs exiftool")
def test_real_exiftool_copies_the_orientation(tmp_path):
    source, target = tmp_path / "source.jpg", tmp_path / "thumb.jpg"
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (40, 20)).save(source, exif=exif)

    thumbnails._publish_jpeg(Image.new("RGB", (40, 20)), str(target), quality=85, orientation_from=str(source))

    with Image.open(target) as generated:
        assert generated.getexif().get(274) == 6
    assert sorted(p.name for p in tmp_path.iterdir()) == ["source.jpg", "thumb.jpg"]


def test_metadata_run_does_not_record_a_thumbnail_without_its_orientation(tmp_path, monkeypatch):
    from modules import metadata_runner

    source, out, _ = _fake_raw(tmp_path, monkeypatch, ["timeout", "timeout"])
    statuses = []
    monkeypatch.setattr(metadata_runner, "db", SimpleNamespace(
        set_image_phase_status=lambda image_id, phase, status, **kw: statuses.append(status),
        update_image_uuid=lambda *a: None,
        update_image_thumbnail_paths=lambda *a: pytest.fail("recorded a missing thumbnail"),
    ))
    monkeypatch.setattr(metadata_runner, "exif_extractor", SimpleNamespace(
        ensure_image_unique_id=lambda *a: "abc", extract_and_upsert_exif=lambda *a: None,
    ))
    monkeypatch.setattr(metadata_runner, "full_metadata", SimpleNamespace(try_store_full_metadata=lambda *a: None))
    monkeypatch.setattr(metadata_runner, "xmp", SimpleNamespace(
        write_image_unique_id=lambda *a: True, extract_and_upsert_xmp=lambda *a: None,
    ))

    metadata_runner.MetadataRunner()._process_metadata_image_row(
        {"id": 1, "file_path": str(source), "uuid": "abc"},
        skip_existing=False, job_id=7, report_collector=None, log=lambda *a, **kw: None,
        processed_count=0, skipped_count=0,
    )

    assert statuses[-1] == metadata_runner.PhaseStatus.FAILED
    assert list(out.iterdir()) == []
