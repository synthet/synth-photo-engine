"""Unit tests for the #810 pilot re-detection script's pure helpers (no DB, no GPU)."""
import json
import os
from collections import Counter

import pytest
from PIL import Image

from modules.bird_detection import rank_boxes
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


class _OneBirdDetector:
    """Finds one bird; ``_resolve_weights_path`` lets ``apply`` hash the (stubbed) weights."""

    def _resolve_weights_path(self):
        return "w.pt"

    def detect_boxes(self, image):
        return rank_boxes([{"xyxy": (10, 20, 110, 120), "conf": 0.9}], *image.size, max_det=10)


def _photos(tmp_path, ids, *, create=True):
    """Frames whose files sit in a real folder under ``tmp_path/Photos``, the mount root."""
    folder = tmp_path / "Photos" / "2026-04-08"
    folder.mkdir(parents=True)
    frames = []
    for i in ids:
        path = folder / f"DSC_{i}.jpg"
        if create:
            Image.new("RGB", (400, 300), (10, 20, 30)).save(path)
        frames.append({"image_id": i, "file_path": str(path), "v0": {"run_id": 100 + i}})
    return tmp_path / "Photos", frames


def _mount(monkeypatch, root):
    """While ``mount["up"]`` is off, paths under ``root`` fail ``os.path.exists`` and ``isdir``, as a
    bind mount does when it drops out during a suspend. Every other path is left alone."""
    mount = {"up": True}
    prefix = os.path.normcase(os.path.abspath(root)) + os.sep
    real_exists, real_isdir = os.path.exists, os.path.isdir

    def visible(path):
        try:
            return mount["up"] or not os.path.normcase(os.path.abspath(os.fspath(path))).startswith(prefix)
        except TypeError:
            return True

    monkeypatch.setattr(os.path, "exists", lambda path: real_exists(path) and visible(path))
    monkeypatch.setattr(os.path, "isdir", lambda path: real_isdir(path) and visible(path))
    return mount


def _stub_apply(monkeypatch, tmp_path, frames, on_write=lambda run: None):
    """``apply`` with only the DB and the detector stubbed: the real ``localize_image`` decodes,
    classifies and builds every run. ``state`` maps image_id to its current bird run in
    ``_CURRENT_SQL`` shape; ``runs`` keeps each run production code wrote, in order."""
    from modules import db, localization, localization_runner

    state = {f["image_id"]: {"run_id": f["v0"]["run_id"], "status": "detected",
                             "detector_version": p.V0_VERSION, "region_id": 1} for f in frames}
    runs = []
    run_ids = iter(range(200, 300))

    def write_run(run, regions, *, publish=True):
        run_id = next(run_ids)
        runs.append(dict(run))
        top = regions[0] if regions else None
        x1, y1, x2, y2 = top["region"] if top else (None,) * 4
        state[run["image_id"]] = {
            "run_id": run_id, "status": run["status"], "detector_version": run["detector_version"],
            "error_code": run.get("error_code"), "error_detail": run.get("error_detail"),
            "display_width": run.get("display_width"), "display_height": run.get("display_height"),
            "region_id": run_id if top else None, "x1": x1, "y1": y1, "x2": x2, "y2": y2,
            "confidence": top["conf"] if top else None,
        }
        on_write(run)
        return run_id

    class _Conn:
        def query_one(self, sql, params):
            row = state.get(params[0])
            return dict(row) if row else None

    ctx = localization.DetectorContext(enabled=True, detector=_OneBirdDetector(), version=p.V1_VERSION,
                                       config_hash="h")
    monkeypatch.setattr(localization, "localization_config", lambda: {})
    monkeypatch.setattr(localization, "load_detector_context", lambda cfg: ctx)
    monkeypatch.setattr(localization, "weights_sha256", lambda path: p.V1_SHA256)
    monkeypatch.setattr(localization, "max_regions_per_class", lambda cfg: 10)
    monkeypatch.setattr(localization, "write_run", write_run)
    monkeypatch.setattr(localization, "get_current_run", lambda image_id: state.get(image_id))
    monkeypatch.setattr(localization_runner, "scene_router_or_none", lambda: None)
    monkeypatch.setattr(db, "get_connector", lambda: _Conn())
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"schema": p.SCHEMA, "frames": frames}), encoding="utf-8")
    return state, runs, manifest


def test_a_batch_interrupted_by_a_suspend_completes_on_relaunch(monkeypatch, tmp_path):
    """af-ko8lx AC-2, simulated: the PC sleeps after frame 1, so the photo mount drops out (file and
    folder gone). The real ``localize_image`` writes frame 2 as a retryable ``source_unavailable`` run
    and the process dies before its results line. The relaunched ``apply`` re-detects frame 2 and the
    batch completes, with no manual DB edit. Only the DB, the detector and the mount are faked."""
    root, frames = _photos(tmp_path, (1, 2, 3))
    mount = _mount(monkeypatch, root)

    def on_write(run):
        if run["image_id"] == 1:
            mount["up"] = False  # the PC sleeps after frame 1
        elif not mount["up"]:
            raise KeyboardInterrupt("suspended mid-batch")  # dies after the DB write, before the results line

    state, runs, manifest = _stub_apply(monkeypatch, tmp_path, frames, on_write)
    results = tmp_path / "results.jsonl"
    with pytest.raises(KeyboardInterrupt):
        p.apply(manifest, results, limit=0)
    assert [r["image_id"] for r in p._load_results(results)] == [1]
    assert [(r["image_id"], r["status"]) for r in runs] == [(1, "detected"), (2, "retryable_error")]
    frame2 = runs[1]
    assert frame2["is_retryable"] is True and frame2["error_code"] == "source_unavailable"
    assert frame2["detector_version"] == p.V1_VERSION
    assert state[3]["run_id"] == 103  # frame 3 never started

    mount["up"] = True
    assert p.apply(manifest, results, limit=0) == Counter({"detected": 2})
    assert sorted(r["image_id"] for r in p._load_results(results)) == [1, 2, 3]
    assert [(r["image_id"], r["status"]) for r in runs[2:]] == [(2, "detected"), (3, "detected")]
    assert all(state[i]["status"] == "detected" and state[i]["detector_version"] == p.V1_VERSION
               and state[i]["region_id"] is not None for i in (1, 2, 3))


def test_a_retryable_results_line_is_retried_on_relaunch(monkeypatch, tmp_path):
    """af-410s4: the mount drops for frame 2 while the process keeps running, so frame 2 gets a
    retryable ``source_unavailable`` run and a results line. The relaunch re-detects it anyway."""
    root, frames = _photos(tmp_path, (1, 2, 3))
    mount = _mount(monkeypatch, root)

    def on_write(run):
        mount["up"] = run["image_id"] != 1  # down for frame 2 only, back for frame 3

    state, runs, manifest = _stub_apply(monkeypatch, tmp_path, frames, on_write)
    results = tmp_path / "results.jsonl"
    assert p.apply(manifest, results, limit=0) == Counter({"detected": 2, "retryable_error": 1})
    assert runs[1]["image_id"] == 2 and runs[1]["error_code"] == "source_unavailable"

    mount["up"] = True
    assert p.apply(manifest, results, limit=0) == Counter({"detected": 1})
    assert [(r["image_id"], r["status"]) for r in runs[3:]] == [(2, "detected")]
    assert state[2]["status"] == "detected" and state[2]["detector_version"] == p.V1_VERSION
    assert p.apply(manifest, results, limit=0) == Counter()  # nothing left on a third launch


def test_a_file_missing_from_a_reachable_folder_is_terminal_and_not_readmitted(monkeypatch, tmp_path):
    """The contrast to the suspend: the folder is there, only the file is gone, so the real
    ``localize_image`` writes a terminal ``file_missing`` run that a relaunch leaves alone."""
    _root, frames = _photos(tmp_path, (9,), create=False)
    state, runs, manifest = _stub_apply(monkeypatch, tmp_path, frames)
    results = tmp_path / "results.jsonl"
    assert p.apply(manifest, results, limit=0) == Counter({"terminal_error": 1})
    assert runs[0]["error_code"] == "file_missing" and runs[0]["is_retryable"] is False
    assert p._load_results(results)[0]["v1"]["skip_reason"] == "file_missing"
    assert p.should_redetect(state[9], 109) is False


def _line(image_id, status):
    return {"image_id": image_id, "v1": {"status": status}, "seconds": 0.1}


def test_batch_status_uses_the_last_line_per_frame():
    """af-bew9l AC-1: a retried frame has two lines (retryable, then detected). Completeness and the
    status counts take the last line per frame, so 2 frames are 2 finished, not 3 lines."""
    manifest = {"frames": [{"image_id": 1}, {"image_id": 2}]}
    results = [_line(1, "retryable_error"), _line(2, "detected"), _line(1, "detected")]
    assert p.batch_status(manifest, results) == {
        "frames": 2, "finished": 2, "counts": {"detected": 2}, "retryable": [], "missing": [],
    }


def test_batch_status_reports_a_frame_left_retryable_or_missing():
    manifest = {"frames": [{"image_id": 1}, {"image_id": 2}, {"image_id": 3}]}
    results = [_line(1, "detected"), _line(2, "detected"), _line(2, "retryable_error")]
    assert p.batch_status(manifest, results) == {
        "frames": 3, "finished": 1, "counts": {"detected": 1, "retryable_error": 1},
        "retryable": [2], "missing": [3],
    }


def test_a_frame_left_retryable_at_batch_end_is_reported(monkeypatch, tmp_path, caplog, capsys):
    """af-bew9l AC-2: the mount drops for frame 2 and stays down, so ``apply`` ends with frame 2
    retryable. ``apply`` names it in a warning, and the ``status`` mode prints it and exits 1."""
    root, frames = _photos(tmp_path, (1, 2, 3))
    mount = _mount(monkeypatch, root)

    def on_write(run):
        mount["up"] = run["image_id"] != 1  # down for frame 2 only

    _, _, manifest = _stub_apply(monkeypatch, tmp_path, frames, on_write)
    results = tmp_path / "results.jsonl"
    with caplog.at_level("WARNING"):
        assert p.apply(manifest, results, limit=0) == Counter({"detected": 2, "retryable_error": 1})
    assert any("retryable" in r.getMessage() and "[2]" in r.getMessage() for r in caplog.records)

    monkeypatch.setattr("sys.argv", ["x", "status", "--manifest", str(manifest), "--results", str(results)])
    assert p.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert report["retryable"] == [2] and report["finished"] == 2 and report["frames"] == 3

    mount["up"] = True
    p.apply(manifest, results, limit=0)
    assert p.main() == 0
    assert json.loads(capsys.readouterr().out)["finished"] == 3
