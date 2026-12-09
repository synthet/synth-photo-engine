"""Unit tests for the #810 pilot re-detection script's pure helpers (no DB, no GPU)."""
import json
import types
from collections import Counter

import pytest

from scripts.maintenance import redetect_v0_pilot_810 as p


def _row(**kw):
    base = {"detector_version": p.V0_VERSION, "status": "detected", "region_id": 5,
            "has_legacy_payload": False}
    base.update(kw)
    return base


@pytest.mark.parametrize("row,expected", [
    (None, "no_current_bird_run"),
    (_row(detector_version=p.V1_VERSION), "current_run_not_v0"),
    (_row(status="no_detection"), "v0_not_detected"),
    (_row(region_id=None), "v0_not_detected"),
    (_row(has_legacy_payload=True), "has_legacy_payload"),
    (_row(), "eligible"),
])
def test_eligibility(row, expected):
    assert p.eligibility(row) == expected


def test_include_legacy_admits_legacy_payload_runs():
    assert p.eligibility(_row(has_legacy_payload=True)) == "has_legacy_payload"
    assert p.eligibility(_row(has_legacy_payload=True), include_legacy=True) == "eligible"
    assert p.eligibility(_row(status="no_detection"), include_legacy=True) == "v0_not_detected"


def test_terciles_split_pool_evenly():
    areas = [i / 30 for i in range(30)]
    cuts = p.tercile_cuts(areas)
    strata = [p.stratum_for(a, cuts) for a in areas]
    assert strata.count("small") == strata.count("medium") == strata.count("large") == 10


def _pool(n=90):
    cuts = (0.1, 0.2)
    pool = []
    for i in range(n):
        area = (i % 3) * 0.1 + 0.05
        pool.append({"image_id": i, "stratum": p.stratum_for(area, cuts)})
    return pool


def test_draw_is_seeded_stratified_and_sized():
    a = p.draw_stratified(_pool(), seed=810, size=20)
    b = p.draw_stratified(_pool(), seed=810, size=20)
    assert a == b and len(a) == 20
    counts = {s: sum(f["stratum"] == s for f in a) for s in p.STRATA}
    assert counts == {"small": 7, "medium": 7, "large": 6}
    assert p.draw_stratified(_pool(), seed=811, size=20) != a


def test_draw_refuses_short_stratum():
    with pytest.raises(ValueError):
        p.draw_stratified(_pool(6), seed=1, size=9)


def test_result_record_detected_and_skipped():
    det = p.result_record(1, {"run_id": 9, "status": "detected", "detector_version": p.V1_VERSION,
                              "region_id": 3, "x1": 0.1, "y1": 0.2, "x2": 0.3, "y2": 0.4,
                              "confidence": 0.9, "display_width": 10, "display_height": 8}, 1.23456)
    assert det["v1"]["box"] == [0.1, 0.2, 0.3, 0.4] and det["v1"]["skip_reason"] is None
    assert det["seconds"] == 1.235
    skip = p.result_record(2, {"run_id": 10, "status": "disabled", "error_code": "scene_route",
                               "region_id": None}, 0.5)
    assert skip["v1"]["status"] == "disabled" and skip["v1"]["box"] is None
    assert skip["v1"]["skip_reason"] == "scene_route"
    assert p.result_record(3, None, 0.0)["v1"]["status"] == "missing"


@pytest.mark.parametrize("current,expected", [
    (None, False),
    ({"run_id": 7, "detector_version": p.V0_VERSION, "status": "detected"}, True),
    ({"run_id": 9, "detector_version": p.V1_VERSION, "status": "retryable_error"}, True),
    ({"run_id": 9, "detector_version": p.V1_VERSION, "status": "detected"}, False),
    ({"run_id": 9, "detector_version": p.V1_VERSION, "status": "terminal_error"}, False),
    ({"run_id": 8, "detector_version": p.V0_VERSION, "status": "retryable_error"}, False),
])
def test_should_redetect_frozen_v0_or_a_retryable_v1_attempt(current, expected):
    assert p.should_redetect(current, 7) is expected


def test_rollback_restores_v0_and_demotes_new_run():
    manifest = {"frames": [{"image_id": 1, "v0": {"run_id": 100}}, {"image_id": 2, "v0": {"run_id": 200}}]}
    results = [{"image_id": 1, "v1": {"run_id": 101}}, {"image_id": 2, "v1": {"run_id": 200}},
               {"image_id": 3, "v1": {"run_id": 301}}]
    sql = p.rollback_statements(manifest, results)
    assert sql == [
        "UPDATE image_localization_runs SET is_current = FALSE WHERE id = 101 AND image_id = 1;",
        "UPDATE image_localization_runs SET is_current = TRUE WHERE id = 100 AND image_id = 1;",
    ]


def test_draw_all_takes_every_eligible_frame_sorted():
    pool = _pool(2000)[::-1]
    out = p.draw_all(pool)
    assert [f["image_id"] for f in out] == list(range(2000))


def test_draw_all_works_where_a_stratified_draw_cannot():
    pool = [f for f in _pool(90) if f["stratum"] != "large"]  # no large stratum
    with pytest.raises(ValueError):
        p.draw_stratified(pool, seed=1, size=60)
    assert len(p.draw_all(pool)) == 60


def _stub_apply(monkeypatch, tmp_path, frames, localize):
    """``apply`` with the DB, detector and runner stubbed. ``state`` maps image_id to its current run."""
    from modules import db, localization, localization_runner

    state = {f["image_id"]: {"run_id": f["v0"]["run_id"], "status": "detected",
                             "detector_version": p.V0_VERSION, "region_id": 1} for f in frames}

    class _Conn:
        def query_one(self, sql, params):
            row = state.get(params[0])
            return dict(row) if row else None

    ctx = types.SimpleNamespace(enabled=True, load_error=None, version=p.V1_VERSION,
                                detector=types.SimpleNamespace(_resolve_weights_path=lambda: "w.pt"))
    monkeypatch.setattr(localization, "localization_config", lambda: {})
    monkeypatch.setattr(localization, "load_detector_context", lambda cfg: ctx)
    monkeypatch.setattr(localization, "weights_sha256", lambda path: p.V1_SHA256)
    monkeypatch.setattr(localization, "max_regions_per_class", lambda cfg: 10)
    monkeypatch.setattr(localization_runner, "scene_router_or_none", lambda: None)
    monkeypatch.setattr(localization_runner, "localize_routed",
                        lambda router, image_id, path, ctx, max_regions: localize(state, image_id))
    monkeypatch.setattr(db, "get_connector", lambda: _Conn())
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"schema": p.SCHEMA, "frames": frames}), encoding="utf-8")
    return state, manifest


def test_a_batch_interrupted_by_a_suspend_completes_on_relaunch(monkeypatch, tmp_path):
    """af-ko8lx AC-2, simulated: the PC sleeps while frame 2 decodes. Its run is written as a
    retryable ``source_unavailable`` and the process dies before the results line. The relaunched
    ``apply`` re-detects frame 2 and the batch completes, with no manual DB edit. A real suspend's
    mount behaviour (the folder failing ``isdir``) is assumed here, not reproduced."""
    frames = [{"image_id": i, "file_path": f"/photos/{i}.nef", "v0": {"run_id": 100 + i}} for i in (1, 2, 3)]
    run_ids = iter(range(200, 300))
    asleep = {"on": True}

    def localize(state, image_id):
        if image_id == 2 and asleep["on"]:
            state[2] = {"run_id": next(run_ids), "status": "retryable_error", "detector_version": p.V1_VERSION,
                        "error_code": "source_unavailable", "region_id": None}
            raise KeyboardInterrupt("suspended mid-batch")
        state[image_id] = {"run_id": next(run_ids), "status": "detected", "detector_version": p.V1_VERSION,
                           "region_id": 7, "x1": 0.1, "y1": 0.2, "x2": 0.3, "y2": 0.4, "confidence": 0.9,
                           "display_width": 10, "display_height": 8}

    state, manifest = _stub_apply(monkeypatch, tmp_path, frames, localize)
    results = tmp_path / "results.jsonl"
    with pytest.raises(KeyboardInterrupt):
        p.apply(manifest, results, limit=0)
    assert [r["image_id"] for r in p._load_results(results)] == [1]
    assert state[2]["status"] == "retryable_error"

    asleep["on"] = False
    assert p.apply(manifest, results, limit=0) == Counter({"detected": 2})
    assert sorted(r["image_id"] for r in p._load_results(results)) == [1, 2, 3]
    assert all(state[i]["status"] == "detected" and state[i]["detector_version"] == p.V1_VERSION
               for i in (1, 2, 3))
