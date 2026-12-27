"""Complete EXIF and XMP: reading and the metadata step, without a database (af-qw8au)."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest

from modules import full_metadata, metadata_runner

PHOTO = {
    "SourceFile": "/photos/a.nef", "ExifTool:ExifToolVersion": 13.1, "System:FileName": "a.nef",
    "File:FileType": "NEF", "IFD0:Model": "Z 8", "Nikon:ShutterCount": 5, "GPS:GPSLatitude": 1.5,
    "IFD0:ThumbnailImage": "(Binary data 12013 bytes, use -b option to extract)",
    "XMP-dc:Subject": ["owl"], "XMP-crs:Look": {"Name": "x"},
}
SIDECAR = {
    "SourceFile": "/photos/a.xmp", "System:FileName": "a.xmp", "File:FileType": "XMP", "XMP-xmp:Rating": 4,
}
EXIF = {"File:FileType": "NEF", "IFD0:Model": "Z 8", "Nikon:ShutterCount": 5, "GPS:GPSLatitude": 1.5}


@pytest.fixture
def exiftool(monkeypatch, tmp_path):
    """Answers with ``output``; ``commands`` holds what was run."""
    fake = SimpleNamespace(output=[PHOTO], commands=[], photo=tmp_path / "a.nef", sidecar=tmp_path / "a.xmp")
    fake.photo.write_bytes(b"raw")

    real_run = subprocess.run

    def run(command, **kwargs):
        if command[0] != "exiftool":  # e.g. the platform module asking for the Windows version
            return real_run(command, **kwargs)
        fake.commands.append(command)
        if isinstance(fake.output, Exception):
            raise fake.output
        text = fake.output if isinstance(fake.output, str) else json.dumps(fake.output)
        return subprocess.CompletedProcess(command, 0, text, "stderr text")

    monkeypatch.setattr(full_metadata, "get_exiftool_path", lambda: "exiftool")
    monkeypatch.setattr(full_metadata.subprocess, "run", run)
    return fake


def test_tags_are_split_and_binary_data_and_paths_left_out(exiftool):
    exiftool.sidecar.write_text("<x/>")
    exiftool.output = [PHOTO, SIDECAR]
    assert full_metadata.read_full_metadata(str(exiftool.photo)) == {
        ("exif", ""): EXIF,
        ("xmp", "embedded"): {"XMP-dc:Subject": ["owl"], "XMP-crs:Look": {"Name": "x"}},
        ("xmp", "sidecar"): {"XMP-xmp:Rating": 4},
    }
    assert len(exiftool.commands) == 1 and exiftool.commands[0][-2:] == [str(exiftool.photo), str(exiftool.sidecar)]
    assert not [option for option in exiftool.commands[0] if "=" in option or "overwrite" in option]


def test_photo_without_a_sidecar(exiftool):
    found = full_metadata.read_full_metadata(str(exiftool.photo))
    assert found["xmp", "sidecar"] == {} and exiftool.commands[0][-1] == str(exiftool.photo)


def test_unreadable_sidecar_keeps_the_photo_and_the_old_sidecar_entry(exiftool, caplog):
    exiftool.sidecar.write_text("broken")
    exiftool.output = [PHOTO, {"SourceFile": "a.xmp", "ExifTool:Error": "File format error"}]
    found = full_metadata.read_full_metadata(str(exiftool.photo))
    assert found["exif", ""] == EXIF and ("xmp", "sidecar") not in found
    assert "File format error" in caplog.text


@pytest.mark.parametrize("answer", [
    {"SourceFile": "a.xmp", "ExifTool:Warning": "XMP format error (no closing tag for x:xmpmeta) [x2]"},
    {**SIDECAR, "ExifTool:Warning": "XMP format error (no closing tag for rdf:RDF)"},
    {"SourceFile": "a.xmp", "File:FileType": "TXT"},
])
def test_damaged_sidecar_is_not_taken_for_a_removed_one(exiftool, caplog, answer):
    exiftool.sidecar.write_text("broken")
    exiftool.output = [PHOTO, answer]
    found = full_metadata.read_full_metadata(str(exiftool.photo))
    assert found["exif", ""] == EXIF and ("xmp", "sidecar") not in found
    assert "sidecar XMP" in caplog.text


def test_damaged_embedded_xmp_keeps_the_old_entry(exiftool, caplog):
    exiftool.output = [{**PHOTO, "ExifTool:Warning": "XMP format error (no closing tag for rdf:RDF)"}]
    found = full_metadata.read_full_metadata(str(exiftool.photo))
    assert found["exif", ""] == EXIF and ("xmp", "embedded") not in found
    assert "embedded XMP" in caplog.text


def test_other_warnings_change_nothing(exiftool, caplog):
    exiftool.sidecar.write_text("<x/>")
    exiftool.output = [PHOTO, {**SIDECAR, "ExifTool:Warning": "[minor] Fixed incorrect URI for xmlns:x"}]
    assert full_metadata.read_full_metadata(str(exiftool.photo))["xmp", "sidecar"] == {"XMP-xmp:Rating": 4}
    assert caplog.text == ""


@pytest.mark.parametrize("output", [
    "", "[]", "not json", [{"SourceFile": "a.nef", "ExifTool:Error": "File is empty"}],
    subprocess.TimeoutExpired("exiftool", 30), OSError("gone"),
])
def test_failures_are_errors_for_the_script_and_warnings_for_the_metadata_step(exiftool, caplog, output):
    exiftool.output = output
    with pytest.raises(full_metadata.FullMetadataError):
        full_metadata.store_full_metadata(str(exiftool.photo), 7)
    full_metadata.try_store_full_metadata(str(exiftool.photo), 7)
    assert "image_id=7" in caplog.text


def test_missing_photo_or_exiftool(exiftool, monkeypatch):
    with pytest.raises(full_metadata.FullMetadataError, match="not found"):
        full_metadata.read_full_metadata(str(exiftool.photo) + "x")
    monkeypatch.setattr(full_metadata, "get_exiftool_path", lambda: None)
    with pytest.raises(full_metadata.FullMetadataError, match="exiftool not found"):
        full_metadata.read_full_metadata(str(exiftool.photo))
    assert exiftool.commands == []


def test_metadata_step_succeeds_when_exiftool_fails(exiftool, tmp_path, monkeypatch, caplog):
    exiftool.output = OSError("gone")
    thumb = tmp_path / "thumb.jpg"
    thumb.write_bytes(b"jpg")
    statuses = []
    monkeypatch.setattr(metadata_runner, "db", SimpleNamespace(
        set_image_phase_status=lambda image_id, phase, status, **kw: statuses.append(status),
        update_image_uuid=lambda *a: None, update_image_thumbnail_paths=lambda *a: True,
    ))
    monkeypatch.setattr(metadata_runner, "exif_extractor", SimpleNamespace(
        ensure_image_unique_id=lambda *a: "abc", extract_and_upsert_exif=lambda *a: None,
    ))
    monkeypatch.setattr(metadata_runner, "xmp", SimpleNamespace(
        write_image_unique_id=lambda *a: True, extract_and_upsert_xmp=lambda *a: None,
    ))
    monkeypatch.setattr(metadata_runner.thumbnails, "get_thumb_path", lambda path: str(thumb))
    result = metadata_runner.MetadataRunner()._process_metadata_image_row(
        {"id": 7, "file_path": str(exiftool.photo), "uuid": "abc"}, skip_existing=False, job_id=1,
        report_collector=None, log=lambda *a, **kw: None, processed_count=0, skipped_count=0,
    )
    assert result == (1, 0) and statuses[-1] == metadata_runner.PhaseStatus.DONE
    assert len(exiftool.commands) == 1 and "image_id=7" in caplog.text
