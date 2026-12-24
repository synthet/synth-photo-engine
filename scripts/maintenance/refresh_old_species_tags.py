"""Replace outdated ``species:*`` tags with the current classifier result (af-6cpk3).

Plan: docs/planning/bird-species-tag-refresh-plan.md. Run the steps in this order:

  freeze   save the image list with its current tags (read-only session)
  dry-run  classify the list into a predictions file (read-only session)
  report   print what would change
  apply    write the first --limit planned changes, after a verified backup
  verify   compare the database with the plan
  undo     put the old tags back

Only ``species:*`` keyword rows and their copy in ``images.keywords`` are written. An image that
changed since ``freeze`` is skipped and listed. An abstention keeps the old tags. ``apply`` and
``undo`` compare the live state with the plan, so both can be stopped and run again.
"""

from __future__ import annotations

import argparse
import base64
import collections
import hashlib
import json
import os
import random
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

OLD_SOURCES = ("auto", "bioclip", "phase4a_remediation", "repair_legacy_keywords_junction")
FINAL_OUTCOMES = ("named", "abstain", "no_box")
MAX_MISSING_IN_A_ROW = 25
# Host check: a stored tag this close above the 0.5 floor may turn into an abstention.
PARITY_MARGIN = 0.02

# Outdated: only old sources, a usable box or selection, and no stored crop vector (those are current).
_OLD_SQL = """
    SELECT i.id FROM images i
    JOIN (SELECT k.image_id, bool_and(k.source IN ('auto', 'bioclip', 'phase4a_remediation',
                                                   'repair_legacy_keywords_junction')) AS old_only
          FROM image_keywords k JOIN keywords_dim d ON d.keyword_id = k.keyword_id
          WHERE d.keyword_norm LIKE 'species:%' GROUP BY k.image_id) t ON t.image_id = i.id AND t.old_only
    LEFT JOIN image_localization_selections s
           ON s.image_id = i.id AND s.detector_key = 'bird' AND s.revoked_at IS NULL
    WHERE EXISTS (SELECT 1 FROM image_keywords b JOIN keywords_dim bd ON bd.keyword_id = b.keyword_id
                  WHERE b.image_id = i.id AND bd.keyword_norm = 'birds')
      AND CASE WHEN s.id IS NULL THEN (i.bird_bbox->>'x1') IS NOT NULL
               ELSE localization_selection_species_allowed(s.id) END
      AND NOT EXISTS (SELECT 1 FROM image_embeddings_768 e JOIN embedding_spaces es ON es.id = e.embedding_space_id
                      WHERE e.image_id = i.id AND es.code = 'bioclip_2_crop')
    ORDER BY i.id
"""
# Already current: a dry run over these must reproduce the stored tag (checks host, model, list and crop).
_CURRENT_SQL = """
    SELECT k.image_id AS id FROM image_keywords k JOIN keywords_dim d ON d.keyword_id = k.keyword_id
    WHERE d.keyword_norm LIKE 'species:%'
    GROUP BY k.image_id HAVING COUNT(*) = 1 AND MIN(k.source) = 'bioclip_region' ORDER BY k.image_id
"""
_STATE_SQL = """
    SELECT i.id, i.file_path, to_jsonb(i)->>'keywords' AS csv, i.bird_bbox AS box,
           (SELECT jsonb_build_array(s.id, s.region_id) FROM image_localization_selections s
             WHERE s.image_id = i.id AND s.detector_key = 'bird' AND s.revoked_at IS NULL) AS selection,
           (SELECT jsonb_agg(to_jsonb(k) || jsonb_build_object('name', d.keyword_norm) ORDER BY k.keyword_id)
              FROM image_keywords k JOIN keywords_dim d ON d.keyword_id = k.keyword_id
             WHERE k.image_id = i.id AND d.keyword_norm LIKE 'species:%') AS rows
    FROM images i WHERE i.id IN ({})
"""
# Everything on the image that a species write must leave alone.
_OTHER_SQL = """
    SELECT to_jsonb(i) - 'keywords' AS image,
           (SELECT jsonb_agg(to_jsonb(k) ORDER BY k.keyword_id)
              FROM image_keywords k JOIN keywords_dim d ON d.keyword_id = k.keyword_id
             WHERE k.image_id = i.id AND d.keyword_norm NOT LIKE 'species:%') AS keywords
    FROM images i WHERE i.id = ?
"""


# --- files ---------------------------------------------------------------------------------------


def _sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _load_cohort(path) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))["images"]


def _load_predictions(path, cohort) -> tuple[dict, dict[int, dict]]:
    """``(header, {image_id: last prediction})``; a half-written last line is ignored."""
    lines = Path(path).read_text(encoding="utf-8").split("\n")
    if lines.pop():
        print("ignoring an incomplete last line", file=sys.stderr)
    records = [json.loads(line) for line in lines]
    header = records[0]
    if header["cohort_sha256"] != _sha256(cohort):
        raise SystemExit("predictions belong to a different image list")
    return header, {r["id"]: r for r in records[1:]}


# --- planning (no database) ----------------------------------------------------------------------


def new_csv(csv: str | None, keyword: str) -> str | None:
    """``images.keywords`` with its species entries replaced; unchanged when it holds none."""
    parts = [p.strip() for p in (csv or "").split(",") if p.strip()]
    first = next((i for i, p in enumerate(parts) if p.lower().startswith("species:")), None)
    if first is None:
        return csv
    kept = [p for p in parts if not p.lower().startswith("species:")]
    kept.insert(first, keyword)
    return ",".join(kept)


def plan(before: dict, prediction: dict | None) -> dict | None:
    """The new tag for one image, or ``None`` when nothing should be written."""
    if not prediction or prediction["outcome"] != "named":
        return None
    keyword = f"species:{prediction['species']}"
    if [r["name"] for r in before["rows"]] == [keyword.lower()]:
        return None
    return {"keyword": keyword, "confidence": prediction["confidence"],
            "source": "bioclip_region" if prediction["mode"] == "region" else "bioclip",
            "csv": new_csv(before["csv"], keyword)}


def is_before(state: dict, before: dict) -> bool:
    return state["rows"] == before["rows"] and state["csv"] == before["csv"]


def is_after(state: dict, before: dict, change: dict) -> bool:
    return (state["csv"] in (change["csv"], before["csv"])
            and [(r["name"], r["source"], r["confidence"]) for r in state["rows"]]
            == [(change["keyword"].lower(), change["source"], change["confidence"])])


def planned_changes(cohort: list[dict], predictions: dict[int, dict]) -> list[tuple[dict, dict]]:
    pairs = ((before, plan(before, predictions.get(before["id"]))) for before in cohort)
    return [(before, change) for before, change in pairs if change]


def report(cohort: list[dict], predictions: dict[int, dict]) -> dict:
    by_source: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    by_mode: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    routes: collections.Counter = collections.Counter()
    changes: collections.Counter = collections.Counter()
    review = collections.defaultdict(list)
    for before in cohort:
        prediction = predictions.get(before["id"])
        change = plan(before, prediction)
        outcome = "change" if change else (prediction or {}).get("outcome", "not_run")
        outcome = "same" if outcome == "named" else outcome
        by_source["+".join(sorted({r["source"] for r in before["rows"]}))][outcome] += 1
        if prediction and "mode" in prediction:
            by_mode[prediction["mode"]][outcome] += 1
            routes[str(prediction.get("route"))] += 1
        if change:
            old = " + ".join(sorted(r["name"][8:] for r in before["rows"]))
            changes[f"{old} -> {change['keyword'][8:].lower()}"] += 1
        elif outcome != "same":
            review[outcome].append(before["id"])
    return {"by_source": {k: dict(v) for k, v in by_source.items()},
            "by_mode": {k: dict(v) for k, v in by_mode.items()}, "decode_routes": dict(routes),
            "top_changes": changes.most_common(40), "not_changed": dict(review)}


# --- database ------------------------------------------------------------------------------------


def _states(query, ids: list[int]) -> dict[int, dict]:
    out = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        for row in query(_STATE_SQL.format(",".join("?" * len(chunk))), tuple(chunk)):
            state = json.loads(json.dumps(dict(row), default=str))
            state["rows"] = state["rows"] or []
            out[state["id"]] = state
    return out


def _read_only_connector():
    """A connector whose sessions cannot write; must run before this process opens its pool."""
    os.environ["PGOPTIONS"] = "-c default_transaction_read_only=on"
    from modules import db, db_postgres

    db_postgres.close_pool()
    conn = db.get_connector()
    if conn.query_one("SELECT current_setting('transaction_read_only') AS ro")["ro"] != "on":
        raise SystemExit("could not open a read-only database session")
    return conn


def _require_idle(conn) -> None:
    n = conn.query_one("SELECT COUNT(*) AS n FROM jobs WHERE status IN ('running', 'queued', 'pending')")["n"]
    if n:
        raise SystemExit(f"{n} job(s) running or queued; stop dispatch first")


def freeze(conn, out: Path, kind: str = "old", limit: int | None = None) -> dict:
    ids = [int(r["id"]) for r in conn.query(_OLD_SQL if kind == "old" else _CURRENT_SQL)]
    random.Random(0).shuffle(ids)  # the first --limit images are then a random sample
    ids = ids[:limit]
    states = _states(conn.query, ids)
    with out.open("x", encoding="utf-8") as stream:
        json.dump({"kind": kind, "images": [states[i] for i in ids]}, stream)
    return {"images": len(ids), "several_species": sum(len(states[i]["rows"]) > 1 for i in ids),
            "sha256": _sha256(out)}


def predict(before: dict, classifier, names: list[str], threshold: float) -> dict:
    """Classify one image as the species runner does, without its writes."""
    from modules import bird_species as bs
    from modules.bird_detection import embedded_detector_enabled

    # The runner falls back to a thumbnail; a refresh needs the original.
    if not os.path.exists(before["file_path"]):
        return {"outcome": "missing"}
    choice = bs.species_input_for_image(before["id"])
    if before["selection"] and choice["mode"] != "region":
        return {"outcome": "error", "detail": "the frozen selection is no longer usable"}
    if choice["mode"] == "legacy" and not embedded_detector_enabled():
        choice = bs.stored_box_input(before["id"], choice)
    found = classifier.classify(before["file_path"], names, threshold=threshold, top_k=1,
                                region=choice.get("region"), use_detector=choice["mode"] == "legacy")
    # An empty result without a vector means the model did not run; it is not an abstention.
    if classifier.last_error is not None or classifier.last_image_embedding is None:
        return {"outcome": "error", "detail": classifier.last_error or "no image vector"}
    out = {"mode": choice["mode"], "route": classifier.last_decode_route,
           "vector_f32": base64.b64encode(classifier.last_image_embedding.astype("<f4").tobytes()).decode()}
    no_box = bs.no_box_outcome(choice, classifier)
    if no_box:
        return {**out, "outcome": no_box}
    if not found:
        return {**out, "outcome": "abstain"}
    return {**out, "outcome": "named", "species": found[0][0], "confidence": float(found[0][1])}


def dry_run(cohort_path: Path, out: Path, classifier, header: dict, names: list[str]) -> dict:
    """Append one prediction per image; a rerun continues and retries failures."""
    cohort = _load_cohort(cohort_path)
    header = {"cohort_sha256": _sha256(cohort_path), **header}
    done: dict[int, dict] = {}
    if out.exists():
        old_header, done = _load_predictions(out, cohort_path)
        if old_header != header:
            raise SystemExit("settings changed since this predictions file was started")
        text = out.read_text(encoding="utf-8")
        if not text.endswith("\n"):
            out.write_text(text[:text.rfind("\n") + 1], encoding="utf-8", newline="\n")
    else:
        out.write_text(json.dumps(header) + "\n", encoding="utf-8", newline="\n")
    counts: collections.Counter = collections.Counter()
    missing = 0
    with out.open("a", encoding="utf-8", newline="\n") as stream:
        for before in cohort:
            if done.get(before["id"], {}).get("outcome") in FINAL_OUTCOMES:
                continue
            record = predict(before, classifier, names, header["threshold"])
            stream.write(json.dumps({"id": before["id"], **record}) + "\n")
            stream.flush()
            counts[record["outcome"]] += 1
            missing = missing + 1 if record["outcome"] == "missing" else 0
            if missing >= MAX_MISSING_IN_A_ROW:
                raise SystemExit(f"{missing} files missing in a row; is the photo drive mounted?")
    return dict(counts)


def parity(cohort: list[dict], predictions: dict[int, dict]) -> dict:
    """For a ``--kind current`` list: stored tags the dry run did not reproduce."""
    near_floor, different = [], []
    for before in cohort:
        old, new = before["rows"][0], predictions.get(before["id"], {})
        if f"species:{new.get('species')}".lower() == old["name"]:
            continue
        found = {"id": before["id"], "old": old["name"], "old_confidence": old["confidence"],
                 "outcome": new.get("outcome"), "new": new.get("species"), "new_confidence": new.get("confidence")}
        close = new.get("outcome") == "abstain" and old["confidence"] <= 0.5 + PARITY_MARGIN
        (near_floor if close else different).append(found)
    return {"images": len(cohort), "near_floor": near_floor, "different": different}


def exclude_species(changes: list[tuple[dict, dict]], names: list[str]) -> list[tuple[dict, dict]]:
    """Drop changes to these new species; a name no change uses is an error, not a silent no-op."""
    excluded = {f"species:{name}".lower() for name in names}
    unknown = excluded - {c["keyword"].lower() for _, c in changes}
    if unknown:
        raise SystemExit(f"no planned change uses: {', '.join(sorted(unknown))}")
    return [(b, c) for b, c in changes if c["keyword"].lower() not in excluded]


def _lock(tx, image_id: int) -> dict | None:
    if tx.query_one("SELECT id FROM images WHERE id = ? FOR UPDATE", (image_id,)) is None:
        return None
    return _states(tx.query, [image_id])[image_id]


def _replace_rows(tx, image_id: int, insert, csv: str | None, old_csv: str | None) -> None:
    """Swap the species rows and CSV; roll back if anything else on the image moved."""
    other = tx.query_one(_OTHER_SQL, (image_id,))
    tx.execute("DELETE FROM image_keywords WHERE image_id = ? AND keyword_id IN "
               "(SELECT keyword_id FROM keywords_dim WHERE keyword_norm LIKE 'species:%')", (image_id,))
    insert()
    if csv != old_csv:
        tx.execute("UPDATE images SET keywords = ? WHERE id = ?", (csv, image_id))
    if tx.query_one(_OTHER_SQL, (image_id,)) != other:
        raise RuntimeError(f"image {image_id}: something other than its species tags changed")


def apply_one(tx, before: dict, change: dict, write_csv: bool) -> str:
    iid = before["id"]
    state = _lock(tx, iid)
    if state is None:
        return "image_gone"
    if is_after(state, before, change):
        return "already_applied"
    if state != before:
        return "changed_since_freeze"
    if tx.query_one("SELECT (localization_species_input(?)->>'managed')::boolean AS m", (iid,))["m"]:
        return "managed"

    def insert():
        norm = change["keyword"].lower()
        row = tx.query_one("SELECT keyword_id FROM keywords_dim WHERE keyword_norm = ?", (norm,))
        if row is None:
            row = tx.execute_returning("INSERT INTO keywords_dim (keyword_norm, keyword_display) VALUES (?, ?) "
                                       "RETURNING keyword_id", (norm, change["keyword"]))[0]
        tx.execute("INSERT INTO image_keywords (image_id, keyword_id, source, confidence, relevance_weight) "
                   "VALUES (?, ?, ?, ?, 1.0)", (iid, row["keyword_id"], change["source"], change["confidence"]))

    _replace_rows(tx, iid, insert, change["csv"] if write_csv else before["csv"], before["csv"])
    return "applied"


def undo_one(tx, before: dict, change: dict) -> str:
    iid = before["id"]
    state = _lock(tx, iid)
    if state is None:
        return "image_gone"
    if is_before(state, before):
        return "already_old"
    if not is_after(state, before, change):
        return "changed_since_apply"

    def insert():
        for row in before["rows"]:
            tx.execute("INSERT INTO image_keywords SELECT * FROM "
                       "jsonb_populate_record(NULL::image_keywords, ?::jsonb)", (json.dumps(row),))

    _replace_rows(tx, iid, insert, before["csv"], state["csv"])
    if not is_before(_states(tx.query, [iid])[iid], before):
        raise RuntimeError(f"image {iid}: the old tags were not restored exactly")
    return "restored"


def _write_all(conn, work, one, log: Path) -> dict:
    """One transaction per image; the log line follows its commit."""
    counts: collections.Counter = collections.Counter()
    with log.open("a", encoding="utf-8") as stream:
        for before, change in work:
            result = conn.run_transaction(lambda tx, b=before, c=change: one(tx, b, c))
            stream.write(json.dumps({"id": before["id"], "result": result}) + "\n")
            stream.flush()
            counts[result] += 1
    return dict(counts)


def verify(conn, changes: list[tuple[dict, dict]]) -> dict:
    states = _states(conn.query, [b["id"] for b, _ in changes])
    counts: collections.Counter = collections.Counter()
    other = []
    for before, change in changes:
        state = states.get(before["id"])
        if state and is_after(state, before, change):
            counts["new"] += 1
        elif state and is_before(state, before):
            counts["old"] += 1
        else:
            other.append(before["id"])
    return {**counts, "neither": other}


# --- command line --------------------------------------------------------------------------------


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("freeze")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--kind", choices=("old", "current"), default="old",
                   help="current: already refreshed images, to check that the host reproduces their tags")
    p.add_argument("--sample", type=int)
    for name in ("dry-run", "report", "apply", "verify", "undo"):
        p = sub.add_parser(name)
        p.add_argument("--cohort", type=Path, required=True)
        p.add_argument("--predictions", type=Path, required=True)
        if name in ("apply", "undo"):
            p.add_argument("--log", type=Path, required=True)
        if name == "apply":
            p.add_argument("--backup", type=Path, required=True, help="the verified database dump")
            p.add_argument("--limit", type=int, required=True, help="total planned changes to reach, not extra ones")
            p.add_argument("--predictions-sha256", required=True, help="from the approved report")
            p.add_argument("--exclude-species", action="append", default=[], metavar="NAME",
                           help="new species to leave out, because its sample failed")
            p.add_argument("--source", action="append", choices=OLD_SOURCES,
                           help="only images whose old tags all come from these sources")
    args = parser.parse_args(argv)

    if args.command == "freeze":
        print(json.dumps(freeze(_read_only_connector(), args.out, args.kind, args.sample)))
        return 0
    if args.command == "dry-run":
        from modules import bird_species as bs
        from modules.bird_detection import embedded_detector_enabled

        if not bs.use_regions_enabled():
            raise SystemExit("bird_species.use_regions is off: this host would not classify the selected region")
        _require_idle(_read_only_connector())
        names = bs._load_default_species()
        classifier = bs.new_bioclip_classifier()
        header = {"species_sha256": hashlib.sha256("\n".join(names).encode()).hexdigest(), "species": len(names),
                  "threshold": bs.min_confidence(), "embedded_detector": embedded_detector_enabled(),
                  "model": bs.BioCLIPClassifier.MODEL_ID, "classifier": type(classifier).__name__}
        print(json.dumps({**header, "outcomes": dry_run(args.cohort, args.predictions, classifier, header, names)}))
        return 0

    cohort = _load_cohort(args.cohort)
    _, predictions = _load_predictions(args.predictions, args.cohort)
    if args.command == "report":
        if json.loads(args.cohort.read_text(encoding="utf-8"))["kind"] == "current":
            result = parity(cohort, predictions)
            print(json.dumps(result))
            return 1 if result["different"] else 0
        print(json.dumps({"predictions_sha256": _sha256(args.predictions), **report(cohort, predictions)}, indent=1))
        return 0

    changes = planned_changes(cohort, predictions)
    if args.command == "verify":
        result = verify(_read_only_connector(), changes)
        print(json.dumps(result))
        return 1 if result["neither"] else 0

    from modules import db

    conn = db.get_connector()
    _require_idle(conn)
    if args.command == "undo":
        print(json.dumps(_write_all(conn, changes, undo_one, args.log)))
        return 0
    if not args.backup.is_file() or args.backup.stat().st_size == 0:
        raise SystemExit("--backup must be the verified, non-empty database dump")
    if args.backup.stat().st_mtime < args.cohort.stat().st_mtime:
        raise SystemExit("the backup is older than the frozen image list")
    if _sha256(args.predictions) != args.predictions_sha256:
        raise SystemExit("the predictions file is not the one in the approved report")
    changes = exclude_species(changes, args.exclude_species)
    if args.source:
        changes = [(b, c) for b, c in changes if {r["source"] for r in b["rows"]} <= set(args.source)]
    from modules.db_legacy import _write_legacy_keywords_column

    write_csv = _write_legacy_keywords_column()
    result = _write_all(conn, changes[:max(args.limit, 0)],
                        lambda tx, b, c: apply_one(tx, b, c, write_csv), args.log)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
