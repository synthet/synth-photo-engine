"""Dry run: star ratings and labels a pyiqa MUSIQ re-score would change, per folder (af-gtiww T-3).

Spec: docs/specs/single-cuda-stack-impl/spec.md AC-3. Ticket: af-zsvwv (mirrors af-w8w6w).

For every image in the given folder(s) it re-scores MUSIQ SPAQ and AVA with pyiqa on the
production 512 px rendition, keeps the image's other stored model scores (LIQE, TOPIQ,
ARNIQA, ...) fixed, recomputes composites, rating and label with
``modules.score_normalization.compute_all``, and compares them with the rating and label
stored on ``images``.

Nothing is written: the database is read on a read-only session that is rolled back, no scores are saved and no XMP is touched. The report goes to --out
(default .agent/scratch/pyiqa_rating_dry_run, git-ignored; it holds file paths).

Run in image-scoring-gpu-shell while nothing else is scoring:

    python scripts/maintenance/pyiqa_rating_dry_run.py --folder <db folder path> [--recursive] [--limit N]

``baseline_drift`` counts images whose stored rating already differs from a recompute of
their stored scores (thresholds or anchors changed since they were scored); their rating
changes are not caused by the engine swap and are reported separately.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

MUSIQ = ("spaq", "ava")

FOLDER_IMAGES_SQL = """
    SELECT i.id, i.file_path, f.path, i.rating, i.label,
           COALESCE((SELECT json_object_agg(m.model_name, m.normalized)
                     FROM image_model_scores m
                     WHERE m.image_id = i.id AND m.status = 'success' AND NOT m.is_shadow
                       AND m.normalized IS NOT NULL), '{}'::json)
    FROM images i JOIN folders f ON f.id = i.folder_id
    WHERE f.path = %s OR (%s AND (f.path LIKE %s OR f.path LIKE %s))
    ORDER BY f.path, i.id
"""


def _like_prefix(folder: str, sep: str) -> str:
    escaped = folder.rstrip("/\\").replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
    return escaped + ("\\\\" if sep == "\\" else sep) + "%"


def fetch_folder_images(conn, folders: list[str], recursive: bool) -> list[dict]:
    """Stored rating, label and per-model normalized scores, read on a read-only session.

    The pooled connection's session mode is restored before it goes back to the pool.
    """
    conn.rollback()  # set_session cannot run inside a transaction
    previous = conn.readonly
    conn.set_session(readonly=True)
    try:
        cur = conn.cursor()
        rows = []
        for folder in folders:
            cur.execute(FOLDER_IMAGES_SQL, (folder, recursive, _like_prefix(folder, "/"),
                                            _like_prefix(folder, "\\")))
            for image_id, file_path, folder_path, rating, label, scores in cur.fetchall():
                scores = json.loads(scores) if isinstance(scores, str) else dict(scores or {})
                rows.append({"id": image_id, "file_path": file_path, "folder": folder_path,
                             "rating": rating, "label": label, "scores": scores})
        return rows
    finally:
        conn.rollback()
        conn.readonly = previous


def musiq_normalizers() -> dict:
    """Production raw -> [0, 1] for SPAQ and AVA (the registry wrapper's score_range)."""
    from modules.engines.musiq_model import MusiqModelWrapper

    return {m: MusiqModelWrapper(m, backend=None).normalize for m in MUSIQ}


def project(row: dict, pyiqa_raw: dict[str, float], normalize: dict) -> dict:
    """Composites, rating and label with pyiqa SPAQ/AVA in place of the stored ones."""
    from modules.score_normalization import compute_all

    scores = dict(row["scores"])
    scores.update({m: round(normalize[m](float(pyiqa_raw[m])), 3) for m in MUSIQ})
    return compute_all(scores)


def skip_reason(row: dict) -> str | None:
    if row["rating"] is None:
        return "no_stored_rating"
    if not all(m in row["scores"] for m in MUSIQ):
        return "no_stored_musiq"
    return None


def summarize(rows: list[dict], results: dict[int, dict]) -> dict:
    """Per-folder counts. ``results`` maps image id -> {"new": compute_all output} or {"skip": reason}."""
    from modules.score_normalization import compute_all

    folders: dict[str, dict] = {}
    changes = []
    for row in rows:
        s = folders.setdefault(row["folder"], {
            "images": 0, "compared": 0, "rating_changed": 0, "up": 0, "down": 0,
            "label_changed": 0, "baseline_drift": 0, "transitions": Counter(), "skipped": Counter()})
        s["images"] += 1
        res = results.get(row["id"], {"skip": "not_scored"})
        if "skip" in res:
            s["skipped"][res["skip"]] += 1
            continue
        new = res["new"]
        s["compared"] += 1
        if compute_all(row["scores"])["rating"] != row["rating"]:
            s["baseline_drift"] += 1
        rating_moved = new["rating"] != row["rating"]
        label_moved = new["label"] != row["label"]
        if rating_moved:
            s["rating_changed"] += 1
            s["up" if new["rating"] > row["rating"] else "down"] += 1
            s["transitions"][f"{row['rating']}->{new['rating']}"] += 1
        if label_moved:
            s["label_changed"] += 1
        if rating_moved or label_moved:
            changes.append({"id": row["id"], "folder": row["folder"], "file_path": row["file_path"],
                            "rating": [row["rating"], new["rating"]], "label": [row["label"], new["label"]],
                            "general": new["general"]})
    for s in folders.values():
        s["transitions"] = dict(s["transitions"])
        s["skipped"] = dict(s["skipped"])
    return {"folders": folders, "changes": changes}


def score_images(rows: list[dict]) -> dict[int, dict]:
    """Re-score SPAQ/AVA with pyiqa on the production 512 px rendition. No TensorFlow is imported."""
    from modules.engines.musiq_pyiqa import PyiqaMusiqScorer
    from modules.utils import convert_path_to_local
    from scripts.python.run_all_musiq_models import MultiModelMUSIQ

    renderer = MultiModelMUSIQ(musiq_engine="pyiqa")  # the config default would load TensorFlow
    scorers = {m: PyiqaMusiqScorer(m) for m in MUSIQ}
    if not all(s.available for s in scorers.values()):
        raise RuntimeError("pyiqa MUSIQ SPAQ/AVA failed to load")
    normalize = musiq_normalizers()
    results: dict[int, dict] = {}
    tmp = Path(tempfile.mkdtemp(prefix="pyiqa_dry_run_"))
    try:
        for k, row in enumerate(rows):
            reason = skip_reason(row)
            if reason:
                results[row["id"]] = {"skip": reason}
                continue
            src = convert_path_to_local(row["file_path"])
            if not os.path.exists(src):
                results[row["id"]] = {"skip": "file_missing"}
                continue
            work = tmp / str(row["id"])
            try:
                rend = renderer.preprocess_image(src, output_dir=str(work), resolution_override=512)
            except Exception:  # noqa: BLE001 - an unreadable file is a skip, not a crash
                rend = None
            if not rend:
                results[row["id"]] = {"skip": "rendition_failed"}
                continue
            out = {m: s.predict(rend) for m, s in scorers.items()}
            shutil.rmtree(work, ignore_errors=True)
            if any(o.get("status") != "success" for o in out.values()):
                results[row["id"]] = {"skip": "pyiqa_failed"}
                continue
            results[row["id"]] = {"new": project(row, {m: o["score"] for m, o in out.items()}, normalize)}
            if k % 100 == 0:
                print(f"scored {k}/{len(rows)}", flush=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return results


def markdown(summary: dict) -> str:
    lines = ["| Folder | Images | Compared | Rating changed | Up | Down | Label changed | Baseline drift | Skipped |",
             "|---|---|---|---|---|---|---|---|---|"]
    for folder, s in summary["folders"].items():
        pct = f" ({s['rating_changed'] / s['compared']:.1%})" if s["compared"] else ""
        skipped = ", ".join(f"{k} {v}" for k, v in s["skipped"].items()) or "0"
        lines.append(f"| {folder} | {s['images']} | {s['compared']} | {s['rating_changed']}{pct} | {s['up']} "
                     f"| {s['down']} | {s['label_changed']} | {s['baseline_drift']} | {skipped} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--folder", action="append", required=True, help="folder path as stored in folders.path")
    ap.add_argument("--recursive", action="store_true", help="include subfolders")
    ap.add_argument("--limit", type=int, help="score at most N images (smoke runs)")
    ap.add_argument("--out", type=Path, default=Path(".agent/scratch/pyiqa_rating_dry_run"))
    args = ap.parse_args(argv)

    from modules.db_postgres import get_pg_connection, release_pg_connection

    conn = get_pg_connection()
    try:
        rows = fetch_folder_images(conn, args.folder, args.recursive)
    finally:
        release_pg_connection(conn)
    if args.limit:
        rows = rows[: args.limit]
    if not rows:
        print(f"No images found for {args.folder} (paths must match folders.path exactly)")
        return 1
    summary = summarize(rows, score_images(rows))
    summary["tensorflow_imported"] = "tensorflow" in sys.modules
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    table = markdown(summary)
    (args.out / "report.md").write_text(table + "\n", encoding="utf-8")
    print(table)
    print(f"tensorflow imported: {summary['tensorflow_imported']}; report: {args.out / 'report.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
