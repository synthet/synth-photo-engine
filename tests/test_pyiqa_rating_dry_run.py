"""Unit tests for scripts/maintenance/pyiqa_rating_dry_run.py (no GPU/DB)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from scripts.maintenance import pyiqa_rating_dry_run as dry

STORED = {"liqe": 0.6, "topiq": 0.6, "arniqa": 0.6, "spaq": 0.5, "ava": 0.4}


class _Conn:
    """psycopg2-like connection that records every statement and session change."""

    def __init__(self, rows):
        self.readonly = None
        self.sql: list[str] = []
        self.sessions: list[bool] = []
        self.rollbacks = 0
        self._rows = rows

    def rollback(self):
        self.rollbacks += 1

    def set_session(self, readonly):
        self.sessions.append(readonly)
        self.readonly = readonly

    def cursor(self):
        cur = MagicMock()
        cur.execute.side_effect = lambda sql, params=None: self.sql.append(sql)
        cur.fetchall.return_value = self._rows
        return cur


def _row(image_id, rating, label, folder="/mnt/d/Photos/a", scores=None):
    return {"id": image_id, "file_path": f"{folder}/{image_id}.nef", "folder": folder,
            "rating": rating, "label": label, "scores": dict(STORED if scores is None else scores)}


def test_fetch_runs_only_selects_on_a_read_only_session_and_restores_it():
    conn = _Conn([(1, "/p/1.nef", "/p", 3, "Green", '{"spaq": 0.5}')])
    rows = dry.fetch_folder_images(conn, ["/p"], recursive=True)

    assert rows == [{"id": 1, "file_path": "/p/1.nef", "folder": "/p", "rating": 3,
                     "label": "Green", "scores": {"spaq": 0.5}}]
    assert conn.sessions == [True]
    assert conn.readonly is None  # pooled connection handed back as it came
    assert conn.rollbacks == 2
    assert conn.sql and all(s.lstrip().upper().startswith("SELECT") for s in conn.sql)


def test_fetch_restores_session_when_query_fails():
    conn = _Conn([])
    conn.cursor = lambda: MagicMock(execute=MagicMock(side_effect=RuntimeError("db down")))
    try:
        dry.fetch_folder_images(conn, ["/p"], recursive=False)
    except RuntimeError:
        pass
    assert conn.readonly is None


def test_like_prefix_escapes_wildcards_for_both_separators():
    assert dry._like_prefix("/mnt/d/a_b%/", "/") == r"/mnt/d/a\_b\%/%"
    assert dry._like_prefix("D:\\Photos", "\\") == "D:\\\\Photos\\\\%"


def test_skip_reason():
    assert dry.skip_reason(_row(1, None, "Green")) == "no_stored_rating"
    assert dry.skip_reason(_row(1, 3, "Green", scores={"liqe": 0.6})) == "no_stored_musiq"
    assert dry.skip_reason(_row(1, 3, "Green")) is None


def test_project_replaces_only_musiq_and_normalizes():
    seen = {}

    def fake_compute_all(scores):
        seen.update(scores)
        return {"rating": 4, "label": "Green", "general": 0.7}

    normalize = {"spaq": lambda raw: raw / 100, "ava": lambda raw: (raw - 1) / 9}
    with patch("modules.score_normalization.compute_all", fake_compute_all):
        dry.project(_row(1, 3, "Green"), {"spaq": 70.0, "ava": 5.5}, normalize)
    assert seen == {"liqe": 0.6, "topiq": 0.6, "arniqa": 0.6, "spaq": 0.7, "ava": 0.5}


def test_summarize_counts_changes_per_folder():
    rows = [_row(1, 3, "Green"), _row(2, 3, "Green"), _row(3, 4, "Blue"),
            _row(4, 2, "Red", folder="/mnt/d/Photos/b"), _row(5, 3, "Green")]
    results = {
        1: {"new": {"rating": 4, "label": "Green", "general": 0.71}},
        2: {"new": {"rating": 3, "label": "Green", "general": 0.6}},
        3: {"new": {"rating": 3, "label": "Yellow", "general": 0.55}},
        4: {"skip": "rendition_failed"},
    }
    with patch("modules.score_normalization.compute_all", lambda s: {"rating": 3}):
        out = dry.summarize(rows, results)

    a = out["folders"]["/mnt/d/Photos/a"]
    assert a["images"] == 4 and a["compared"] == 3
    assert (a["rating_changed"], a["up"], a["down"], a["label_changed"]) == (2, 1, 1, 1)
    assert a["transitions"] == {"3->4": 1, "4->3": 1}
    assert a["baseline_drift"] == 1  # image 3: stored 4, recompute of stored scores 3
    assert a["skipped"] == {"not_scored": 1}
    assert out["folders"]["/mnt/d/Photos/b"]["skipped"] == {"rendition_failed": 1}
    assert [c["id"] for c in out["changes"]] == [1, 3]
    assert out["changes"][1]["label"] == ["Blue", "Yellow"]


def test_markdown_has_one_line_per_folder():
    summary = {"folders": {"/p": {"images": 2, "compared": 2, "rating_changed": 1, "up": 1, "down": 0,
                                  "label_changed": 0, "baseline_drift": 0, "transitions": {"3->4": 1},
                                  "skipped": {}}}}
    table = dry.markdown(summary)
    assert table.splitlines()[2].startswith("| /p | 2 | 2 | 1 (50.0%) | 1 | 0 | 0 | 0 | 0 |")


def test_score_images_skips_a_missing_source_file_without_rendering(tmp_path):
    import sys
    import types

    present = tmp_path / "present.nef"
    present.write_bytes(b"x")
    rendered = []

    class _Renderer:
        def __init__(self, musiq_engine=None):
            assert musiq_engine == "pyiqa"

        def preprocess_image(self, src, output_dir=None, resolution_override=None):
            rendered.append(src)
            return src

    class _Scorer:
        def __init__(self, model_name):
            self.available = True

        def predict(self, path):
            return {"status": "success", "score": 50.0}

    fakes = {
        "modules.engines.musiq_pyiqa": types.SimpleNamespace(PyiqaMusiqScorer=_Scorer),
        "scripts.python.run_all_musiq_models": types.SimpleNamespace(MultiModelMUSIQ=_Renderer),
    }
    rows = [dict(_row(1, 3, "Green"), file_path=str(present)),
            dict(_row(2, 3, "Green"), file_path=str(tmp_path / "gone.nef"))]
    with patch.dict(sys.modules, fakes), \
            patch("modules.utils.convert_path_to_local", lambda p: p), \
            patch.object(dry, "musiq_normalizers", lambda: {"spaq": lambda r: r / 100, "ava": lambda r: r / 100}), \
            patch.object(dry, "project", lambda row, raw, norm: {"rating": 3, "label": "Green", "general": 0.6}):
        results = dry.score_images(rows)

    assert results[2] == {"skip": "file_missing"}
    assert "new" in results[1]
    assert rendered == [str(present)]
