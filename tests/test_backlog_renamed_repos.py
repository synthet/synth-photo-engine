"""The backlog scripts must match board items under the renamed repos (#909)."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def hb():
    return _load("housekeeping_backlog", SCRIPTS / "housekeeping_backlog.py")


def test_project_item_for_matches_the_renamed_backend_repo(hb, monkeypatch):
    # `gh project item-list` reports the repo under its current name.
    items = {"items": [
        {"id": "PVTI_gallery_5", "content": {"number": 5, "repository": "synthet/synth-photo-gallery"}},
        {"id": "PVTI_engine_5", "content": {"number": 5, "repository": "synthet/synth-photo-engine"}},
    ]}
    monkeypatch.setattr(hb, "gh_json", lambda *args: json.loads(json.dumps(items)))
    assert hb.project_item_for(hb.BACKEND, 5) == "PVTI_engine_5"
    assert hb.project_item_for(hb.GALLERY, 5) == "PVTI_gallery_5"


def test_housekeeping_config_uses_the_renamed_repos():
    config = json.loads((SCRIPTS / "backlog_housekeeping_config.json").read_text(encoding="utf-8"))
    text = json.dumps(config)
    assert "image-scoring-" not in text
    assert "synthet/synth-photo-engine" in config["promote_ready"]


def test_old_repo_names_still_resolve_as_aliases(monkeypatch):
    sys.path.insert(0, str(SCRIPTS / "agent_skills"))
    bs = _load("backlog_stage", SCRIPTS / "agent_skills" / "backlog_stage.py")
    assert bs.resolve_repo("image-scoring-pipeline") == bs.resolve_repo("backend") == "synthet/synth-photo-engine"
    assert bs.resolve_repo("image-scoring-gallery") == bs.resolve_repo("synth-photo-gallery") == "synthet/synth-photo-gallery"
