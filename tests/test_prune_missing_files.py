import ntpath
import posixpath
import unicodedata
from types import SimpleNamespace

import pytest

from modules import utils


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
    monkeypatch.setattr(utils, "resolve_file_path", lambda *a: None)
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
    monkeypatch.setattr(utils, "convert_path_to_local", lambda p: p)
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
