"""Scoring completeness requires every required model (af-xtk7h, #904 E-6).

An image with success rows for only some of the fused models used to count as
scored, so finalize_phantom_scores could build a composite from partial rows.
No database needed: the config and connector are faked.
"""
from __future__ import annotations

import pytest

from modules import db_legacy
from modules import score_normalization as snorm


@pytest.fixture
def cfg(monkeypatch):
    holder = {"cfg": {}}
    monkeypatch.setattr(snorm, "_load_config", lambda: holder["cfg"])
    return holder


def test_required_models_default_to_the_fused_models(cfg):
    assert snorm.get_required_scoring_models() == ("arniqa", "ava", "liqe", "spaq", "topiq")


def test_required_models_skip_shadow_disabled_zero_weight_and_unsafe_names(cfg):
    cfg["cfg"] = {"scoring": {
        "fusion": {"general": {"liqe": 0.5, "spaq": 0.5, "ava": 0.0, "bad'name": 0.1},
                   "technical": {"topiq": 0.6, "arniqa": 0.4}},
        "models": {"topiq": {"enabled": True, "shadow": True}, "arniqa": {"enabled": False}},
    }}
    assert snorm.get_required_scoring_models() == ("liqe", "spaq")


class _OneRowConn:
    def __init__(self, row):
        self.row = row
        self.calls = []

    def query_one(self, sql, params=None):
        self.calls.append((sql, params))
        return self.row


@pytest.fixture
def pg(monkeypatch):
    monkeypatch.setattr(db_legacy, "_get_db_engine", lambda: "postgres")


def _required(monkeypatch, names):
    monkeypatch.setattr(snorm, "get_required_scoring_models", lambda: tuple(names))


@pytest.mark.parametrize("present, expected", [(None, False), (0, False), (1, False), (2, True)])
def test_is_image_scoring_complete_needs_every_required_model(monkeypatch, pg, present, expected):
    _required(monkeypatch, ["ava", "spaq"])
    conn = _OneRowConn(None if present is None else {"n": present})
    monkeypatch.setattr(db_legacy, "get_connector", lambda: conn)
    assert db_legacy.is_image_scoring_complete(7) is expected
    sql, params = conn.calls[0]
    assert "COUNT(DISTINCT" in sql and "'ava'" in sql and "'spaq'" in sql
    assert params == (7,)


def test_incomplete_sql_counts_required_models(monkeypatch, pg):
    _required(monkeypatch, ["ava", "liqe", "spaq"])
    sql = db_legacy.get_phase_incomplete_sql("scoring", "i")
    assert "COUNT(DISTINCT ims.model_name)" in sql
    assert "ims.image_id = i.id" in sql
    assert "('ava', 'liqe', 'spaq')" in sql
    assert sql.rstrip().endswith("< 3)")


def test_no_required_models_keeps_the_any_of_rule(monkeypatch, pg):
    _required(monkeypatch, [])
    sql = db_legacy.get_phase_incomplete_sql("scoring", "i")
    assert sql.startswith("(NOT EXISTS (")
    conn = _OneRowConn({"hit": 1})
    monkeypatch.setattr(db_legacy, "get_connector", lambda: conn)
    assert db_legacy.is_image_scoring_complete(7) is True
    assert "LIMIT 1" in conn.calls[0][0]


def test_unsafe_name_with_trailing_newline_is_rejected(cfg):
    cfg["cfg"] = {"scoring": {"fusion": {"general": {"liqe": 1.0, "spaq\n": 1.0}}}}
    assert snorm.get_required_scoring_models() == ("liqe",)
