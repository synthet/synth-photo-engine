"""Which remove candidates lost their species label to the threshold T (af-zccva)."""

import pytest

from modules.agent_cull import service
from modules.agent_cull.config import AgentCullConfig

ROWS = {1: {"keywords": ["birds"]}, 2: {"keywords": "species:Hawk, birds"}, 3: {"keywords": []}, 4: {}}


def _validated(**decisions):
    return {"rejected_image_decisions": [
        {"image_id": int(k[1:]), "decision": v} for k, v in decisions.items()]}


@pytest.fixture
def lookups(monkeypatch):
    seen = []

    def below(conn, image_id):
        seen.append(image_id)
        return image_id == 1

    monkeypatch.setattr("modules.localization_auto_select.below_threshold", below)
    monkeypatch.setattr("modules.db.get_connector", lambda: object())
    return seen


def test_only_unlabelled_remove_candidates_are_looked_up(lookups):
    got = service.species_withheld_ids(
        AgentCullConfig(), _validated(i1="remove", i2="remove", i3="keep", i4="remove"), ROWS)
    assert got == {1}
    assert lookups == [1, 4]


def test_a_failed_lookup_keeps_the_photo(monkeypatch):
    def boom(conn, image_id):
        raise RuntimeError("db down")

    monkeypatch.setattr("modules.localization_auto_select.below_threshold", boom)
    monkeypatch.setattr("modules.db.get_connector", lambda: object())
    assert service.species_withheld_ids(AgentCullConfig(), _validated(i1="remove"), ROWS) == {1}


def test_no_lookup_when_the_gate_is_off(lookups):
    from dataclasses import replace

    cfg = AgentCullConfig()
    cfg = replace(cfg, local_gates=replace(cfg.local_gates, block_unique_species=False))
    assert service.species_withheld_ids(cfg, _validated(i1="remove"), ROWS) == set()
    assert lookups == []
