import hashlib
import json
import ntpath
import os
import posixpath
import unicodedata
from pathlib import Path
from types import SimpleNamespace

import pytest

from modules import xmp
from modules.student_scoring import StudentScorerError, StudentScorerService


def _keywords(path):
    desc = xmp._get_description(xmp._get_or_create_xmp(path)[0])
    return [e.text for e in desc.findall("dc:subject/rdf:Bag/rdf:li", xmp.NAMESPACES)]


def test_generated_keywords_keep_keywords_written_by_others(tmp_path):
    path = str(tmp_path / "bird.nef")
    write = xmp.write_metadata_unified
    assert write(path, keywords=["Field, note", "Heron"], rating=5)
    assert write(path, keywords=["Heron", "water"], rating=2, automatic=True)
    assert write(path, keywords=["sky"], automatic=True)
    # "water" was generated and is replaced; the earlier keywords were not.
    assert _keywords(path) == ["Field, note", "Heron", "sky"]
    # Review fields are written as before: automatic mode only merges keywords.
    desc = xmp._get_description(xmp._get_or_create_xmp(path)[0])
    assert desc.get("{{{}}}Rating".format(xmp.NAMESPACES["xmp"])) == "2"


def test_external_keyword_removal_survives_rescan(tmp_path):
    path = str(tmp_path / "bird.jpg")
    assert xmp.write_metadata_unified(path, keywords=["flying"], automatic=True)
    assert xmp.write_metadata_unified(path, keywords=["private"])
    assert xmp.write_metadata_unified(path, keywords=["flying", "new"], automatic=True)
    assert _keywords(path) == ["private", "new"]


NESTED = """<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF
 xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:dc="http://purl.org/dc/elements/1.1/"
 xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/">
 <rdf:Description rdf:about=""><crs:Look><rdf:Description crs:Name="Adobe Color"/></crs:Look></rdf:Description>
 {extra}</rdf:RDF></x:xmpmeta>"""
SUBJECT = """<rdf:Description rdf:about=""><dc:subject><rdf:Bag><rdf:li>mine</rdf:li></rdf:Bag></dc:subject>
 </rdf:Description>"""


@pytest.mark.parametrize("extra, kept", [("", []), (SUBJECT, ["mine"])])
def test_sidecar_with_several_descriptions_gets_keywords(tmp_path, extra, kept):
    path = str(tmp_path / "bird.nef")
    side = Path(xmp.get_xmp_path(path))
    side.write_text(NESTED.format(extra=extra))
    for generated in (["heron"], ["sky"]):
        assert xmp.write_metadata_unified(path, keywords=generated, automatic=True)
        root = xmp.ET.parse(side).getroot()
        bags = root.findall(".//dc:subject", xmp.NAMESPACES)
        assert len(bags) == 1
        assert [e.text for e in bags[0].findall(".//rdf:li", xmp.NAMESPACES)] == kept + generated
    assert b"Adobe Color" in side.read_bytes()


def test_generated_accessibility_text_is_refreshed(tmp_path):
    path = str(tmp_path / "bird.nef")
    for text in ("old", "new"):
        assert xmp.write_metadata_unified(
            path, alt_text=text + " alt", extended_description=text + " long", automatic=True
        )
    written = Path(xmp.get_xmp_path(path)).read_text(encoding="utf-8")
    assert "new alt" in written and "new long" in written and "old" not in written


def test_read_only_sidecar_is_left_alone(tmp_path):
    path = str(tmp_path / "bird.nef")
    assert xmp.write_metadata_unified(path, rating=1)
    side = Path(xmp.get_xmp_path(path))
    before = side.read_bytes()
    side.chmod(0o444)
    try:
        if os.access(side, os.W_OK):
            pytest.skip("running as a user that ignores file modes")
        assert not xmp.write_metadata_unified(path, rating=2)
        assert side.read_bytes() == before
        assert [p.name for p in tmp_path.iterdir()] == [side.name]
    finally:
        side.chmod(0o644)


@pytest.mark.parametrize("subject, kept", [
    ("<dc:subject/>", []),
    ("<dc:subject><rdf:Seq><rdf:li>mine</rdf:li></rdf:Seq></dc:subject>", ["mine"]),
])
def test_unusual_keyword_collections_are_merged(tmp_path, subject, kept):
    path = str(tmp_path / "bird.nef")
    side = Path(xmp.get_xmp_path(path))
    side.write_text(NESTED.format(extra=f'<rdf:Description rdf:about="">{subject}</rdf:Description>'))
    assert xmp.write_metadata_unified(path, keywords=["heron"], alt_text="a heron", automatic=True)
    root = xmp.ET.parse(side).getroot()
    assert [e.text for e in root.findall(".//dc:subject/rdf:Bag/rdf:li", xmp.NAMESPACES)] == kept + ["heron"]
    assert "a heron" in side.read_text(encoding="utf-8")


def test_keywords_never_go_inside_a_nested_description(tmp_path):
    path = str(tmp_path / "bird.nef")
    side = Path(xmp.get_xmp_path(path))
    nested = NESTED.format(extra="").replace(
        '<rdf:Description crs:Name="Adobe Color"/>',
        '<rdf:Description crs:Name="Adobe Color"><dc:subject><rdf:Bag/></dc:subject></rdf:Description>')
    side.write_text(nested)
    assert xmp.write_metadata_unified(path, keywords=["heron"], automatic=True)
    root = xmp.ET.parse(side).getroot()
    top = root.findall("rdf:RDF/rdf:Description/dc:subject/rdf:Bag/rdf:li", xmp.NAMESPACES)
    assert [e.text for e in top] == ["heron"]


@pytest.mark.parametrize("content", [
    "",
    '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"/>',
])
def test_empty_sidecar_can_be_written(tmp_path, content):
    path = str(tmp_path / "bird.nef")
    Path(xmp.get_xmp_path(path)).write_text(content)
    assert xmp.write_metadata_unified(path, rating=3, keywords=["heron"], automatic=True)
    assert _keywords(path) == ["heron"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_sidecar_keeps_its_permissions(tmp_path):
    path = str(tmp_path / "bird.nef")
    assert xmp.write_metadata_unified(path, rating=1)
    side = Path(xmp.get_xmp_path(path))
    side.chmod(0o664)
    assert xmp.write_metadata_unified(path, rating=2)
    assert side.stat().st_mode & 0o777 == 0o664


def test_corrupt_sidecar_is_not_recreated(tmp_path, monkeypatch):
    path = str(tmp_path / "bird.nef")
    side = Path(xmp.get_xmp_path(path))
    side.write_bytes(b"<corrupt")
    calls = []
    monkeypatch.setattr(
        xmp, "_write_metadata_embedded", lambda *a, **kw: calls.append(a) or True
    )
    result = xmp.write_metadata_result(path, rating=2, use_embedded=True)
    assert result.sidecar is False and result.embedded is True
    assert side.read_bytes() == b"<corrupt"
    # The boolean wrapper keeps its meaning: at least one requested write succeeded.
    assert xmp.write_metadata_unified(path, rating=2, use_embedded=True)
    assert not xmp.write_metadata_unified(path, rating=2)


def test_paired_files_still_get_sidecar_writes(tmp_path):
    for ext in ("nef", "JPG"):
        (tmp_path / ("bird." + ext)).touch()
    assert xmp.write_metadata_unified(str(tmp_path / "bird.nef"), rating=4)
    assert xmp.write_pick_reject_flag(str(tmp_path / "bird.nef"), 1)


def _bundle(tmp_path, **extra):
    (tmp_path / "weights.pt").write_bytes(b"test")
    meta = {
        "weights_sha256": hashlib.sha256(b"test").hexdigest(),
        "manifest_id": "m",
        "protocol_id": "p",
        **extra,
    }
    (tmp_path / "bundle.meta.json").write_text(json.dumps(meta))
    return tmp_path


def test_rejected_replacement_preserves_model(tmp_path, monkeypatch):
    svc = StudentScorerService()
    bundle = _bundle(tmp_path, bundle_kind="trained")
    monkeypatch.setattr(svc, "_load_torch_model", lambda *a: object())
    svc.load_bundle(bundle)

    def fail(*args):
        raise RuntimeError("bad keys")

    monkeypatch.setattr(svc, "_load_torch_model", fail)
    with pytest.raises((RuntimeError, StudentScorerError)):
        svc.load_bundle(bundle)
    assert svc.loaded
    _bundle(tmp_path, bundle_kind="reference")
    with pytest.raises(StudentScorerError):
        svc.load_bundle(bundle)


def test_bundle_exported_before_bundle_kind_still_loads(tmp_path, monkeypatch):
    svc = StudentScorerService()
    monkeypatch.setattr(svc, "_load_torch_model", lambda *a: object())
    svc.load_bundle(_bundle(tmp_path))
    assert svc.loaded


@pytest.mark.ml
@pytest.mark.parametrize("key", ["model", "state_dict"])
def test_trained_weights_really_load(tmp_path, key):
    torch = pytest.importorskip("torch")
    pytest.importorskip("timm")
    from scripts.research.student_scorer.models import (
        StudentArchConfig,
        build_image_student,
    )

    arch = {"backbone": "mobilenetv3_large", "input_size": 224}
    model = build_image_student(StudentArchConfig(pretrained=False, **arch))
    blob = {key: model.state_dict(), "epoch": 1, "val_masked_teacher_loss": 0.5, "teachers": ["a"], "arch": arch}
    torch.save(blob, tmp_path / "weights.pt")
    meta = {
        "weights_sha256": hashlib.sha256((tmp_path / "weights.pt").read_bytes()).hexdigest(),
        "manifest_id": "m", "protocol_id": "p", "architecture": arch,
    }
    (tmp_path / "bundle.meta.json").write_text(json.dumps(meta))
    svc = StudentScorerService()
    svc.load_bundle(tmp_path)
    loaded = svc._model.state_dict()
    assert all(torch.equal(value, loaded[name]) for name, value in model.state_dict().items())


def _prune_env(monkeypatch, tmp_path, rows):
    from modules.mcp.tools import maintenance
    from modules.vexlum import policy

    deleted = []

    def delete(path):
        deleted.append(path)
        rows[:] = [row for row in rows if row[1] != path]
        return True, "ok"

    monkeypatch.delenv("VEXLUM_TOKEN_SECRET", raising=False)
    monkeypatch.setenv("VEXLUM_TOKEN_KEY_FILE", str(tmp_path.parent / (tmp_path.name + ".key")))
    policy.reset_token_key_cache()
    monkeypatch.setattr(
        maintenance.db, "get_connector", lambda: SimpleNamespace(query=lambda sql: list(rows))
    )
    monkeypatch.setattr(maintenance.db, "delete_image", delete)
    monkeypatch.setattr(xmp.utils, "resolve_file_path", lambda *a: None)
    return maintenance, deleted


def test_prune_needs_a_fresh_matching_preview(monkeypatch, tmp_path):
    (tmp_path / "other.jpg").touch()
    rows = [(2, None), (3, str(tmp_path / "b.jpg"))]
    maintenance, deleted = _prune_env(monkeypatch, tmp_path, rows)
    preview = maintenance.prune_missing_files()
    assert preview["to_prune_count"] == 1
    assert preview["skipped_without_path"] == 1
    assert not maintenance.prune_missing_files(False).get("success")
    assert not maintenance.prune_missing_files(False, "1.bad", 1).get("success")
    assert not maintenance.prune_missing_files(False, preview["preview_token"], 2).get("success")
    gone = str(tmp_path / "c.jpg")
    rows[1] = (3, gone)
    assert not maintenance.prune_missing_files(False, preview["preview_token"], 1).get("success")
    assert not deleted
    token = maintenance.prune_missing_files()["preview_token"]
    assert maintenance.prune_missing_files(False, token, 1)["pruned_count"] == 1
    assert not maintenance.prune_missing_files(False, token, 1).get("success")
    assert deleted == [gone]


def test_preview_can_be_applied_by_another_process(monkeypatch, tmp_path):
    from modules.vexlum import policy

    (tmp_path / "other.jpg").touch()
    maintenance, deleted = _prune_env(monkeypatch, tmp_path, [(1, str(tmp_path / "gone.jpg"))])
    token = maintenance.prune_missing_files()["preview_token"]
    policy.reset_token_key_cache()  # a new CLI process starts with no cached key
    assert maintenance.prune_missing_files(False, token, 1)["pruned_count"] == 1
    assert len(deleted) == 1


def test_prune_of_a_deleted_folder(monkeypatch, tmp_path):
    (tmp_path / "kept").mkdir()
    path = str(tmp_path / "removed" / "a.jpg")
    maintenance, deleted = _prune_env(monkeypatch, tmp_path, [(1, path)])
    preview = maintenance.prune_missing_files()
    assert preview["to_prune_count"] == 1
    assert maintenance.prune_missing_files(False, preview["preview_token"], 1)["pruned_count"] == 1
    assert deleted == [path]


def test_empty_ancestor_proves_nothing(monkeypatch, tmp_path):
    # An empty directory may be an unmounted mount point.
    (tmp_path / "mount").mkdir()
    rows = [(1, str(tmp_path / "mount" / "2024" / "a.jpg"))]
    maintenance, _ = _prune_env(monkeypatch, tmp_path, rows)
    preview = maintenance.prune_missing_files()
    assert preview["to_prune_count"] == 0
    assert preview["skipped_unconfirmed"] == 1


@pytest.mark.parametrize("flavour, tree, path, absent", [
    # /mnt/d is mounted and /mnt/e is not.
    (posixpath, {"/mnt": (1, ["d"])}, "/mnt/e/Archive/a.jpg", False),
    # /mnt/d only holds other mount points; its Photos mount is missing.
    (posixpath, {"/mnt": (1, ["d"]), "/mnt/d": (1, ["Other"])}, "/mnt/d/Photos/a.jpg", False),
    # The mount point exists, but nothing is mounted on it.
    (posixpath, {"/mnt": (1, ["d"]), "/mnt/d": (1, [])}, "/mnt/d/a.jpg", False),
    (posixpath, {"/mnt": (1, ["d"]), "/mnt/d": (2, ["2023"])}, "/mnt/d/2024/a.jpg", True),
    # An empty folder elsewhere may be a mount point too.
    (posixpath, {"/data/photos": (1, [])}, "/data/photos/a.jpg", False),
    # The same name, stored decomposed on disk.
    (posixpath, {"/data/photos": (1, [unicodedata.normalize("NFD", "café.jpg")])}, "/data/photos/café.jpg", False),
    # Another disk may have taken the drive letter.
    (ntpath, {"D:/": (1, ["Backup"])}, "D:/Photos/a.jpg", False),
    (ntpath, {"D:/Photos": (1, ["2023"])}, "D:/Photos/2024/a.jpg", True),
])
def test_missing_mount_is_not_a_deleted_folder(monkeypatch, flavour, tree, path, absent):
    from contextlib import nullcontext

    from modules.mcp.tools import maintenance

    def lookup(folder):
        if folder not in tree:
            raise FileNotFoundError(folder)
        return tree[folder]

    monkeypatch.setattr(maintenance, "os", SimpleNamespace(
        path=flavour,
        stat=lambda p: SimpleNamespace(st_dev=lookup(p)[0]),
        scandir=lambda p: nullcontext([SimpleNamespace(name=n) for n in lookup(p)[1]]),
    ))
    monkeypatch.setattr(xmp.utils, "convert_path_to_local", lambda p: p)
    assert maintenance._confirmed_absent(path) is absent


def test_confirmation_deadline_is_checked_before_the_rescan(monkeypatch, tmp_path):
    from modules.vexlum.policy import TOKEN_TTL_SECONDS

    (tmp_path / "other.jpg").touch()
    path = str(tmp_path / "gone.jpg")
    rows = [(1, path)]
    maintenance, deleted = _prune_env(monkeypatch, tmp_path, rows)
    clock = [1_000_000.0]
    monkeypatch.setattr(maintenance, "time", SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr("modules.vexlum.policy.time", SimpleNamespace(time=lambda: clock[0]))
    token = maintenance.prune_missing_files()["preview_token"]
    clock[0] += TOKEN_TTL_SECONDS + 1
    assert not maintenance.prune_missing_files(False, token, 1).get("success")
    assert not deleted

    token = maintenance.prune_missing_files()["preview_token"]
    clock[0] += TOKEN_TTL_SECONDS - 1

    def slow_scan(sql):
        clock[0] += 60  # the rescan outlasts the remaining window
        return list(rows)

    monkeypatch.setattr(
        maintenance.db, "get_connector", lambda: SimpleNamespace(query=slow_scan)
    )
    assert maintenance.prune_missing_files(False, token, 1)["pruned_count"] == 1
    assert deleted == [path]


def test_prune_through_the_vexlum_confirm_flow(monkeypatch, tmp_path):
    service = pytest.importorskip("modules.vexlum.service")
    (tmp_path / "other.jpg").touch()
    path = str(tmp_path / "gone.jpg")
    _, deleted = _prune_env(monkeypatch, tmp_path, [(1, path)])
    monkeypatch.setattr("modules.mcp_server._db_available", True)
    monkeypatch.setenv("VEXLUM_ALLOW_ELEVATED", "1")
    action = "maintenance.prune_missing_files"
    preview = service.execute(action, {}, dry_run=True)["data"]["preview"]
    args = {"preview_token": preview["preview_token"], "expected_count": preview["to_prune_count"]}
    confirm = service.execute(action, args, dry_run=True)["data"]["confirm_token"]
    assert not deleted
    result = service.execute(action, args, confirmed=True, confirm_token=confirm)
    assert result["data"]["pruned_count"] == 1
    assert deleted == [path]


@pytest.mark.parametrize("floor, stamped", [(0.25, True), (0, True), (None, False), ("0.2", False), (True, False)])
def test_version_stamp_only_for_numeric_floors(floor, stamped):
    from modules.tagging import TAGGER_VERSION, tagger_version_for

    assert (tagger_version_for(floor) != TAGGER_VERSION) is stamped
