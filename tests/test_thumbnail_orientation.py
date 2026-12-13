"""Generated thumbnails must have upright pixels even when the source uses EXIF rotation."""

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
