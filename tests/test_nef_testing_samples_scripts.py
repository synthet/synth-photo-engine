"""The sample scripts must notice changed files and keep recorded hashes (no network, no DB)."""

from __future__ import annotations

import hashlib
import importlib
import json
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts" / "python"
MODULES = (
    "nef_testing_samples_sources",
    "nef_testing_manifest",
    "verify_nef_testing_samples",
    "download_nef_testing_samples",
)
SAMPLE = "public/D300/D300_MMC_2821.NEF"


@pytest.fixture
def load(monkeypatch):
    """Import a sample script with the RAW readers stubbed."""
    raw = SimpleNamespace(sizes=SimpleNamespace(width=1, height=1), raw_type="Flat", color_desc=b"RGBG")
    exifread = SimpleNamespace(process_file=lambda f, details: {"Image Model": "NIKON D300"})
    monkeypatch.syspath_prepend(str(SCRIPTS))
    monkeypatch.setitem(sys.modules, "exifread", exifread)
    monkeypatch.setitem(sys.modules, "rawpy", SimpleNamespace(imread=lambda path: nullcontext(raw)))
    for name in MODULES:
        monkeypatch.delitem(sys.modules, name, raising=False)
    yield importlib.import_module
    for name in MODULES:
        sys.modules.pop(name, None)


def put(root: Path, rel: str, content: bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def record(root: Path, contents: dict[str, bytes]) -> None:
    files = [
        {"path": rel, "sha256": hashlib.sha256(data).hexdigest(), "source_url": None, "size_bytes": len(data)}
        for rel, data in contents.items()
    ]
    (root / "manifest.json").write_text(json.dumps({"files": files}), encoding="utf-8")


def entries(root: Path) -> dict[str, dict]:
    data = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    return {entry["path"]: entry for entry in data["files"]}


def verify(load, monkeypatch, root: Path) -> int:
    monkeypatch.setattr(sys, "argv", ["verify", str(root)])
    return load("verify_nef_testing_samples").main()


def test_verify_passes_when_files_match(load, monkeypatch, tmp_path, capsys):
    put(tmp_path, SAMPLE, b"original")
    record(tmp_path, {SAMPLE: b"original"})
    assert verify(load, monkeypatch, tmp_path) == 0
    assert "1 match manifest.json" in capsys.readouterr().out


def test_verify_fails_when_a_file_changed(load, monkeypatch, tmp_path, capsys):
    put(tmp_path, SAMPLE, b"rewritten")
    record(tmp_path, {SAMPLE: b"original"})
    assert verify(load, monkeypatch, tmp_path) == 1
    assert f"{SAMPLE}: SHA-256 differs" in capsys.readouterr().err


def test_verify_fails_without_nef_files(load, monkeypatch, tmp_path):
    record(tmp_path, {SAMPLE: b"original"})
    assert verify(load, monkeypatch, tmp_path) == 1


def test_verify_fails_when_no_file_is_listed(load, monkeypatch, tmp_path):
    put(tmp_path, "public/D300/OTHER.NEF", b"other")
    record(tmp_path, {SAMPLE: b"original"})
    assert verify(load, monkeypatch, tmp_path) == 1


def test_verify_fails_when_exif_cannot_be_read(load, monkeypatch, tmp_path):
    def broken(f, details):
        raise ValueError("broken")

    put(tmp_path, SAMPLE, b"original")
    record(tmp_path, {SAMPLE: b"original"})
    monkeypatch.setattr(sys.modules["exifread"], "process_file", broken)
    assert verify(load, monkeypatch, tmp_path) == 1


def test_verify_uses_the_repo_manifest_for_another_root(load, monkeypatch, tmp_path):
    repo, root = tmp_path / "repo", tmp_path / "downloads"
    repo.mkdir()
    record(repo, {SAMPLE: b"original"})
    put(root, SAMPLE, b"rewritten")
    script = load("verify_nef_testing_samples")
    monkeypatch.setattr(script, "default_testing_samples_root", lambda: str(repo))
    monkeypatch.setattr(sys, "argv", ["verify", str(root)])
    assert script.main() == 1
    put(root, SAMPLE, b"original")
    assert script.main() == 0


def test_download_uses_manifest_paths_and_keeps_recorded_hashes(load, monkeypatch, tmp_path):
    script = load("download_nef_testing_samples")
    listed = set(load("nef_testing_samples_sources").source_url_by_relpath())
    absent = "public/D300/LIBRARY.NEF"
    record(tmp_path, {SAMPLE: b"original", absent: b"not on disk"})
    before = entries(tmp_path)

    def fake_download(url, dest, *, dry_run, force):
        put(dest.parent, dest.name, b"rewritten")
        return "ok"

    monkeypatch.setattr(script, "download_one", fake_download)
    monkeypatch.setattr(sys, "argv", ["download", str(tmp_path)])
    assert script.main() == 0

    assert {p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*.NEF")} == listed
    after = entries(tmp_path)
    assert set(after) == listed | {absent}
    assert after[SAMPLE] == before[SAMPLE]
    assert after[absent] == before[absent]
