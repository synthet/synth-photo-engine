"""Complete EXIF and XMP in PostgreSQL, with the real exiftool, and the backfill script (af-qw8au)."""

from __future__ import annotations

import hashlib
import shutil
import subprocess

import pytest

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(shutil.which("exiftool") is None, reason="needs exiftool"),
]

from PIL import Image  # noqa: E402

from modules import db, full_metadata  # noqa: E402
from modules import image_metadata as store  # noqa: E402
from scripts import backfill_full_metadata as script  # noqa: E402


@pytest.fixture(autouse=True)
def _postgres_clean(postgres_test_session, clean_postgres):
    yield


def _photo(folder, name: str, sidecar: bool = True):
    """Path and image id of a JPEG with EXIF, embedded XMP and, by default, a sidecar."""
    folder.mkdir(exist_ok=True)
    path = folder / f"{name}.jpg"
    Image.new("RGB", (32, 24)).save(path)
    tags = ["-IFD0:Model=Z 8", "-ExifIFD:ISO=400", "-XMP-dc:Subject=owl", "-XMP-dc:Subject=ночь"]
    subprocess.run(["exiftool", "-q", "-overwrite_original", "-charset", "utf8", *tags, str(path)], check=True)
    if sidecar:
        subprocess.run(["exiftool", "-q", "-XMP-xmp:Rating=4", str(path.with_suffix(".xmp"))], check=True)
    row = db.get_connector().execute_returning("INSERT INTO images (file_path) VALUES (?) RETURNING id", (str(path),))
    return path, int(row[0]["id"])


def _entries(image_id: int) -> dict:
    return {(e["kind"], e["name"]): e for e in store.list_entries(image_id, include_data=True)}


def test_store_reread_and_removed_sidecar(tmp_path):
    path, image_id = _photo(tmp_path, "a")
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    full_metadata.store_full_metadata(str(path), image_id)
    first = _entries(image_id)
    assert set(first) == {("exif", ""), ("xmp", "embedded"), ("xmp", "sidecar")}
    assert first["exif", ""]["data"]["IFD0:Model"] == "Z 8" and first["exif", ""]["data"]["ExifIFD:ISO"] == 400
    assert first["xmp", "embedded"]["data"]["XMP-dc:Subject"][0] == "owl"
    assert first["xmp", "sidecar"]["data"]["XMP-xmp:Rating"] == 4
    assert first["exif", ""]["provenance"]["exiftool_version"]
    assert not [tag for tag in first["exif", ""]["data"] if tag.startswith(("System:", "SourceFile", "XMP"))]

    store.upsert_entry(image_id, "xmp", "other-tool", name="sidecar", content="not ours")
    path.with_suffix(".xmp").unlink()
    full_metadata.store_full_metadata(str(path), image_id)
    second = _entries(image_id)
    assert second["exif", ""]["id"] == first["exif", ""]["id"]
    assert second["xmp", "sidecar"]["source"] == "other-tool" and len(second) == 3
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


@pytest.mark.parametrize("percent", [0, 20, 80])
def test_damaged_sidecar_keeps_the_last_good_entry(tmp_path, caplog, percent):
    path, image_id = _photo(tmp_path, "a")
    full_metadata.store_full_metadata(str(path), image_id)
    sidecar = path.with_suffix(".xmp")
    content = sidecar.read_bytes()
    sidecar.write_bytes(content[:len(content) * percent // 100])
    full_metadata.store_full_metadata(str(path), image_id)
    assert _entries(image_id)["xmp", "sidecar"]["data"]["XMP-xmp:Rating"] == 4
    assert "sidecar XMP" in caplog.text


def test_too_large_sidecar_does_not_cost_the_photo_its_exif(tmp_path, monkeypatch, caplog):
    path, image_id = _photo(tmp_path, "a")
    real = full_metadata.read_full_metadata
    monkeypatch.setattr(full_metadata, "read_full_metadata",
                        lambda p: {**real(p), ("xmp", "sidecar"): {"XMP-x:Big": "x" * store.MAX_JSON_BYTES}})
    full_metadata.store_full_metadata(str(path), image_id)
    assert set(_entries(image_id)) == {("exif", ""), ("xmp", "embedded")}
    assert "larger than" in caplog.text


def test_script_continues_where_it_stopped(tmp_path, monkeypatch):
    photos = [_photo(tmp_path / "in", f"p{i}", sidecar=False) for i in range(4)]
    _photo(tmp_path / "in_other", "x", sidecar=False)
    folder = str(tmp_path / "in").replace("\\", "/")
    db.get_connector().execute("UPDATE images SET file_path = replace(file_path, chr(92), '/')")
    done = lambda: [i for _, i in photos if _entries(i)]  # noqa: E731
    monkeypatch.setattr(script, "PAGE", 2)

    assert script.main(["--folder", folder, "--dry-run"]) == 0 and done() == []
    assert script.main(["--folder", folder + "/", "--limit", "3"]) == 0
    assert done() == [i for _, i in photos[:3]]
    read = []
    monkeypatch.setattr(script, "store_full_metadata",
                        lambda path, i: (read.append(i), full_metadata.store_full_metadata(path, i)))
    assert script.main(["--folder", folder]) == 0
    assert read == [photos[3][1]] and len(done()) == 4  # the other folder isn't read
    read.clear()
    assert script.main(["--folder", folder]) == 0 and read == []
    assert script.main(["--folder", folder, "--force"]) == 0 and read == [i for _, i in photos]


def test_script_goes_on_after_a_missing_photo_and_stops_when_all_fail(tmp_path, monkeypatch):
    gone, _ = _photo(tmp_path, "a", sidecar=False)
    _, good = _photo(tmp_path, "b", sidecar=False)
    gone.unlink()
    assert script.main([]) == 0 and _entries(good)
    (tmp_path / "b.jpg").unlink()
    monkeypatch.setattr(script, "MAX_FAILURES_IN_A_ROW", 1)
    assert script.main([]) == 1


@pytest.mark.parametrize("limit", [[], ["--limit", "1"]])
def test_script_gets_past_photos_that_always_fail(tmp_path, monkeypatch, limit):
    db.get_connector().execute(
        "INSERT INTO images (file_path) SELECT ? || n FROM generate_series(1, 7) n", (str(tmp_path / "gone"),))
    late = [_photo(tmp_path, name, sidecar=False)[1] for name in "ab"]
    monkeypatch.setattr(script, "MAX_FAILURES_IN_A_ROW", 3)
    assert script.main(limit) == 0
    assert [bool(_entries(i)) for i in late] == [True, not limit]
    assert script.main(limit) == 0
    assert all(_entries(i) for i in late)


def test_script_stops_when_the_database_refuses_every_photo(tmp_path, monkeypatch):
    for name in "abc":
        _photo(tmp_path, name, sidecar=False)
    calls = []

    def refuse(path, image_id):
        calls.append(image_id)
        raise RuntimeError("disk full")

    monkeypatch.setattr(script, "MAX_FAILURES_IN_A_ROW", 2)
    monkeypatch.setattr(script, "store_full_metadata", refuse)
    assert script.main([]) == 1 and len(calls) == 2


def test_script_waits_for_a_running_job(tmp_path, monkeypatch):
    _, image_id = _photo(tmp_path, "a", sidecar=False)
    db.get_connector().execute("INSERT INTO jobs (input_path, status) VALUES (?, ?)", ("/x", "running"))
    waits = []

    def sleep(seconds):
        assert _entries(image_id) == {}
        waits.append(seconds)
        if len(waits) == 2:
            db.get_connector().execute("UPDATE jobs SET status = 'completed'")

    monkeypatch.setattr(script.time, "sleep", sleep)
    assert script.main([]) == 0
    assert len(waits) == 2 and _entries(image_id)


def test_script_reports_speed_and_size(tmp_path, monkeypatch, caplog):
    for name in "abc":
        _photo(tmp_path, name, sidecar=False)
    monkeypatch.setattr(script, "REPORT_AFTER", 2)
    with caplog.at_level("INFO"):
        assert script.main([]) == 0
    assert "The other 1 photos" in caplog.text
