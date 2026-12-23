"""Planning and dry-run rules of the species tag refresh (af-6cpk3); no database, no model."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from modules import bird_detection
from modules import bird_species as bs
from scripts.maintenance import refresh_old_species_tags as cli


def _before(iid=1, names=("species:old bird",), csv="birds,species:Old Bird,forest", source="auto", **extra):
    rows = [{"image_id": iid, "keyword_id": n, "name": name, "source": source, "confidence": 1.0}
            for n, name in enumerate(names, 1)]
    return {"id": iid, "file_path": __file__, "csv": csv, "box": None, "selection": None, "rows": rows, **extra}


def _named(species="New Bird", mode="region", **extra):
    return {"outcome": "named", "species": species, "confidence": 0.9, "mode": mode, **extra}


@pytest.mark.parametrize("csv,expected", [
    ("birds,species:A,forest,species:B", "birds,species:New,forest"),
    ("Species:A", "species:New"),
    ("birds,forest", "birds,forest"),
    ("", ""),
    (None, None),
])
def test_csv_changes_only_species_entries(csv, expected):
    assert cli.new_csv(csv, "species:New") == expected


def test_plan_replaces_several_tags_and_records_the_input_used():
    before = _before(names=("species:new bird", "species:old bird"))
    assert cli.plan(before, _named()) == {
        "keyword": "species:New Bird", "confidence": 0.9, "source": "bioclip_region",
        "csv": "birds,species:New Bird,forest"}
    assert cli.plan(before, _named(mode="stored_box"))["source"] == "bioclip"


@pytest.mark.parametrize("prediction", [
    None, {"outcome": "abstain"}, {"outcome": "no_box"}, {"outcome": "transient"}, {"outcome": "error"},
    {"outcome": "missing"}, _named("Old Bird"),
])
def test_plan_keeps_the_old_tags_without_a_new_name(prediction):
    assert cli.plan(_before(), prediction) is None


def test_report_splits_by_source_and_lists_what_needs_review():
    cohort = [_before(1), _before(2, source="bioclip"), _before(3), _before(4)]
    out = cli.report(cohort, {1: _named(route="direct"), 2: _named("Old Bird", mode="legacy", route="direct"),
                              3: {"outcome": "abstain"}})
    assert out["by_mode"] == {"region": {"change": 1}, "legacy": {"same": 1}}
    assert out["decode_routes"] == {"direct": 2}
    assert out["by_source"] == {"auto": {"change": 1, "abstain": 1, "not_run": 1}, "bioclip": {"same": 1}}
    assert out["top_changes"] == [("old bird -> new bird", 1)]
    assert out["not_changed"] == {"abstain": [3], "not_run": [4]}


def test_parity_tolerates_only_an_abstention_near_the_floor():
    cohort = [_before(i) for i in range(1, 7)]
    for before, confidence in zip(cohort, (0.9, 0.51, 0.51, 0.53, 0.51, 0.9)):
        before["rows"][0]["confidence"] = confidence
    abstain = {"outcome": "abstain"}
    out = cli.parity(cohort, {1: _named("Old Bird"), 2: abstain, 3: _named(), 4: abstain, 5: {"outcome": "error"}})
    assert [r["id"] for r in out["near_floor"]] == [2]
    assert [r["id"] for r in out["different"]] == [3, 4, 5, 6]


def test_exclude_species_drops_the_new_name_and_rejects_a_typo():
    changes = cli.planned_changes([_before(1), _before(2)], {1: _named("Bird A"), 2: _named("Bird B")})
    assert [b["id"] for b, _ in cli.exclude_species(changes, ["bird a"])] == [2]
    with pytest.raises(SystemExit, match="bird c"):
        cli.exclude_species(changes, ["Bird C"])


def test_apply_refuses_predictions_that_differ_from_the_approved_report(files, monkeypatch):
    from modules import db

    monkeypatch.setattr(db, "get_connector", lambda: SimpleNamespace(query_one=lambda *a: {"n": 0}))
    monkeypatch.setattr(cli, "predict", lambda *a: {"outcome": "abstain"})
    cli.dry_run(files.cohort, files.out, None, {"threshold": 0.5}, [])
    backup = files.out.with_name("db.dump")
    backup.write_bytes(b"x")
    with pytest.raises(SystemExit, match="approved report"):
        cli.main(["apply", "--cohort", str(files.cohort), "--predictions", str(files.out), "--backup", str(backup),
                  "--log", str(files.out.with_name("log")), "--limit", "1", "--predictions-sha256", "0" * 64])


class _Classifier:
    last_decode_route = "embedded"
    last_image_embedding = np.ones(4, dtype=np.float32)
    last_bbox = None

    def __init__(self, found=(("New Bird", 0.9),), error=None):
        self.found, self.last_error, self.calls = list(found), error, []

    def classify(self, path, names, **kwargs):
        self.calls.append(kwargs)
        return self.found


@pytest.fixture
def choice(monkeypatch):
    value = {"mode": "region", "region": (0, 0, 1, 1)}
    monkeypatch.setattr(bs, "species_input_for_image", lambda iid: value)
    monkeypatch.setattr(bird_detection, "embedded_detector_enabled", lambda: True)
    return value


def test_predict_uses_the_selected_region(choice):
    classifier = _Classifier()
    out = cli.predict(_before(selection=[5, 6]), classifier, ["New Bird"], 0.5)
    assert (out["outcome"], out["species"], out["mode"]) == ("named", "New Bird", "region")
    assert classifier.calls == [{"threshold": 0.5, "top_k": 1, "region": (0, 0, 1, 1), "use_detector": False}]


def test_predict_separates_abstention_from_failure(choice):
    assert cli.predict(_before(), _Classifier(found=()), [], 0.5)["outcome"] == "abstain"
    assert cli.predict(_before(), _Classifier(found=(), error="boom"), [], 0.5)["outcome"] == "error"
    classifier = _Classifier(found=())
    classifier.last_image_embedding = None  # the model never ran
    assert cli.predict(_before(), classifier, [], 0.5)["outcome"] == "error"


def test_predict_never_falls_back_to_a_thumbnail(choice):
    classifier = _Classifier()
    assert cli.predict(_before(file_path="/gone/a.nef"), classifier, [], 0.5) == {"outcome": "missing"}
    assert classifier.calls == []


def test_predict_refuses_a_selection_it_cannot_use(choice):
    choice.update(mode="legacy", region=None)
    classifier = _Classifier()
    assert cli.predict(_before(selection=[5, 6]), classifier, [], 0.5)["outcome"] == "error"
    assert classifier.calls == []


@pytest.mark.parametrize("bbox,outcome", [({"detected": False}, "no_box"),
                                          ({"detected": False, "error": "detector_unavailable"}, "transient")])
def test_predict_ignores_a_whole_frame_species(choice, bbox, outcome):
    choice.update(mode="legacy", region=None)
    classifier = _Classifier()
    classifier.last_bbox = bbox
    assert cli.predict(_before(), classifier, [], 0.5)["outcome"] == outcome


@pytest.fixture
def files(tmp_path):
    cohort = tmp_path / "cohort.json"
    cohort.write_text(json.dumps({"kind": "old", "images": [_before(1), _before(2), _before(3)]}))
    return SimpleNamespace(cohort=cohort, out=tmp_path / "predictions.jsonl")


def test_dry_run_resumes_retries_failures_and_repairs_a_cut_line(files, monkeypatch):
    seen = []
    outcomes = {1: {"outcome": "named", "species": "X", "confidence": 0.9, "mode": "region"},
                2: {"outcome": "transient"}, 3: {"outcome": "abstain"}}
    monkeypatch.setattr(cli, "predict", lambda b, *a: seen.append(b["id"]) or outcomes[b["id"]])
    assert cli.dry_run(files.cohort, files.out, None, {"threshold": 0.5}, []) == {
        "named": 1, "transient": 1, "abstain": 1}

    files.out.write_bytes(files.out.read_bytes()[:-5])  # killed while writing image 3
    seen.clear()
    outcomes[2] = {"outcome": "abstain"}
    assert cli.dry_run(files.cohort, files.out, None, {"threshold": 0.5}, []) == {"abstain": 2}
    assert seen == [2, 3]
    _, predictions = cli._load_predictions(files.out, files.cohort)
    assert {i: p["outcome"] for i, p in predictions.items()} == {1: "named", 2: "abstain", 3: "abstain"}


def test_dry_run_refuses_other_settings_or_another_list(files, monkeypatch):
    monkeypatch.setattr(cli, "predict", lambda *a: {"outcome": "abstain"})
    cli.dry_run(files.cohort, files.out, None, {"threshold": 0.5}, [])
    with pytest.raises(SystemExit, match="settings changed"):
        cli.dry_run(files.cohort, files.out, None, {"threshold": 0.4}, [])
    files.cohort.write_text(json.dumps({"kind": "old", "images": [_before(1)]}))
    with pytest.raises(SystemExit, match="different image list"):
        cli.dry_run(files.cohort, files.out, None, {"threshold": 0.5}, [])


def test_dry_run_stops_when_the_photo_drive_is_gone(files, monkeypatch):
    monkeypatch.setattr(cli, "MAX_MISSING_IN_A_ROW", 2)
    monkeypatch.setattr(cli, "predict", lambda *a: {"outcome": "missing"})
    with pytest.raises(SystemExit, match="photo drive"):
        cli.dry_run(files.cohort, files.out, None, {"threshold": 0.5}, [])
