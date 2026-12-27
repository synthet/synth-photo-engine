"""Path allowlist resolution for modules.ui.security."""

import json
import os
import threading

import pytest
from fastapi import HTTPException

import modules.config as cfg
from modules.ui import security as ui_security


def test_validate_file_path_uses_system_allowed_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(cfg, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(cfg, "ENVIRONMENT_FILE", tmp_path / "environment.json")

    allowed_root = tmp_path / "allowed"
    allowed_root.mkdir()
    image = allowed_root / "photo.jpg"
    image.write_text("x", encoding="utf-8")

    (tmp_path / "config.json").write_text(
        json.dumps({"system": {"allowed_paths": [str(allowed_root)]}}),
        encoding="utf-8",
    )

    ui_security._ALLOWED_IMAGE_ROOTS = None
    monkeypatch.setattr(cfg, "get_default_allowed_paths", lambda: [])

    resolved = ui_security._validate_file_path(str(image))
    assert resolved == os.path.realpath(str(image))


@pytest.mark.parametrize("configured", [[], ["configured"]])
def test_request_during_the_first_validation_uses_the_complete_list(monkeypatch, tmp_path, configured):
    """Endpoints in worker threads can validate a path while another one builds the list (af-1q595)."""
    default_root = tmp_path / "default"
    building, release = threading.Event(), threading.Event()

    def slow_defaults():
        building.set()
        release.wait(timeout=5)
        return [str(default_root)]

    monkeypatch.setattr(ui_security, "_ALLOWED_IMAGE_ROOTS", None)
    monkeypatch.setattr(cfg, "get_allowed_paths_from_config", lambda: [str(tmp_path / name) for name in configured])
    monkeypatch.setattr(cfg, "get_default_allowed_paths", slow_defaults)
    results = []

    def validate(name):
        try:
            ui_security._validate_file_path(str(tmp_path / name / "photo.jpg"))
            results.append((name, 200))
        except HTTPException as e:
            results.append((name, e.status_code))

    first = threading.Thread(target=validate, args=("default",))
    first.start()
    assert building.wait(timeout=5)
    others = [threading.Thread(target=validate, args=(name,)) for name in ("default", "outside")]
    for thread in others:
        thread.start()
    for thread in others:
        thread.join(timeout=0.5)  # with a half-built list they answer now
    release.set()
    for thread in [first, *others]:
        thread.join(timeout=10)
    assert sorted(results) == [("default", 200), ("default", 200), ("outside", 403)]
