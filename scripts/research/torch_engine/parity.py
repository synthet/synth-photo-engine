"""pyiqa MUSIQ vs TF Hub MUSIQ on a pinned cohort (af-ihsm8, #904 T-2).

Runs in image-scoring-gpu-shell, only while nothing is scoring. Five stages, each in its own
process so TensorFlow and torch never share one; every stage resumes where it stopped:

    python scripts/research/torch_engine/parity.py --stage draw
    python scripts/research/torch_engine/parity.py --stage renditions
    python scripts/research/torch_engine/parity.py --stage verify
    python scripts/research/torch_engine/parity.py --stage tf
    python scripts/research/torch_engine/parity.py --stage torch

draw        the cohort: the 170 images of the timing baseline (seed 416,
            docs/reports/timing-baseline-2026-10-18/cohort.json) plus --n-random images with a
            stored SPAQ and AVA score, in a seeded order (read-only SQL). Images whose file is
            gone are recorded as dropouts, not replaced. --ids-from reuses a committed
            cohort.json instead of drawing.
renditions  the production scoring input per image, made as the pipeline makes it: a RAW goes
            through convert_raw_to_jpeg (the embedded JPEG) first, then
            preprocess_image(resolution_override=512) pads it. Every model in both arms reads this
            file. Runs before af-57xk6 passed the RAW to preprocess_image (rawpy_half).
verify      compares the renditions with the input hashes the pipeline recorded when it scored
            the same photos (job_image_actions, read-only SQL).
tf          production TF Hub MUSIQ SPAQ and AVA (MultiModelMUSIQ.predict_quality), then a second
            pass over the timing stratum (the run-to-run noise floor).
torch       pyiqa musiq-spaq and musiq-ava, the production LIQE / TOPIQ / ARNIQA scorers (held
            fixed in the composites), and a second pyiqa pass over the timing stratum.

Outputs go to --out (default .agent/scratch/torch_engine/cohort_pipeline, git-ignored); analyze.py
reads them. Stages resume, so never point --out at a folder made before af-57xk6. cohort.json holds ids and strata only; manifest.json (private) holds the paths.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

TIMING_COHORT = Path("docs/reports/timing-baseline-2026-10-18/cohort.json")
PYIQA = {"spaq": "musiq-spaq", "ava": "musiq-ava"}
FIXED = ("liqe", "topiq", "arniqa")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _jsonl(path: Path) -> dict:
    """Rows already written by an earlier (possibly interrupted) run, keyed by "id/pass"."""
    done = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                done[f"{row['id']}/{row['pass']}"] = row
    return done


# --------------------------------------------------------------------------- draw

def _query(sql: str, params: tuple) -> list:
    from modules.db_postgres import get_pg_connection, release_pg_connection

    conn = get_pg_connection()
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        return cur.fetchall()
    finally:
        release_pg_connection(conn)


def stage_draw(out: Path, n_random: int, seed: int, ids_from: Path | None) -> None:
    from modules.utils import convert_path_to_local

    if ids_from:
        pinned = json.loads(ids_from.read_text())["images"]
        wanted = [(r["id"], r["stratum"]) for r in pinned]
    else:
        timing = json.loads(TIMING_COHORT.read_text())["images"]
        wanted = [(r["image_id"], f"timing_{r['stratum']}") for r in timing]
        timing_ids = [i for i, _ in wanted]
        rows = _query(
            """
            SELECT i.id FROM images i
            WHERE (SELECT count(DISTINCT m.model_name) FROM image_model_scores m
                   WHERE m.image_id = i.id AND m.status = 'success' AND NOT m.is_shadow
                     AND m.model_name IN ('spaq', 'ava')) = 2
              AND NOT (i.id = ANY(%s::int[]))
            ORDER BY md5(i.id::text || %s)
            LIMIT %s
            """,
            (timing_ids, str(seed), n_random * 3),
        )
        wanted += [(r[0], "random") for r in rows]

    ids = [i for i, _ in wanted]
    paths = dict(_query("SELECT id, file_path FROM images WHERE id = ANY(%s::int[])", (ids,)))
    images, dropouts, n_rand = [], [], 0
    for image_id, stratum in wanted:
        if stratum == "random" and not ids_from and n_rand == n_random:
            break
        fp = paths.get(image_id)
        src = convert_path_to_local(fp) if fp else None
        if not fp or not (src and os.path.exists(src)):
            if stratum != "random" or ids_from:  # random fills from the seeded order instead
                dropouts.append({"id": image_id, "stratum": stratum,
                                 "reason": "not_in_db" if not fp else "file_missing"})
            continue
        images.append({"id": image_id, "stratum": stratum, "ext": Path(fp).suffix.lower(),
                       "source": src})
        n_rand += stratum == "random"
    out.mkdir(parents=True, exist_ok=True)
    public = {"seed": seed, "timing_cohort": str(TIMING_COHORT), "n_random": n_random,
              "images": [{k: r[k] for k in ("id", "stratum", "ext")} for r in images],
              "dropouts": dropouts}
    (out / "cohort.json").write_text(json.dumps(public, indent=1))
    (out / "manifest.json").write_text(json.dumps({"images": images}, indent=1))
    strata = {}
    for r in images:
        strata[r["stratum"]] = strata.get(r["stratum"], 0) + 1
    print(json.dumps({"n": len(images), "strata": strata, "dropouts": len(dropouts)}))


# --------------------------------------------------------------------------- renditions

_backend = None  # one per worker process


def _render(job: tuple[str, str]) -> dict:
    """Write one production scoring input; returns its decode route, or the error text."""
    global _backend
    source, dest = job
    if os.path.exists(dest):
        return {}
    if _backend is None:
        from scripts.python.run_all_musiq_models import MultiModelMUSIQ
        _backend = MultiModelMUSIQ(skip_gpu=True)
    work = tempfile.mkdtemp(prefix="torch_engine_")
    try:
        path, route = source, "raster"
        if _backend.is_raw_file(source):  # as pipeline.PrepWorker does
            _backend.temp_dir = work
            path = _backend.convert_raw_to_jpeg(source)
            route = _backend.last_raw_conversion_route  # a fallback to rawpy would show here
        path = path and _backend.preprocess_image(path, output_dir=os.path.join(work, "out"), resolution_override=512)
        if not path:
            return {"error": "no rendition"}
        shutil.copyfile(path, f"{dest}.part")
        os.replace(f"{dest}.part", dest)  # an interrupted copy must not count as done
    except Exception as exc:  # noqa: BLE001 - a failed rendition is a result
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {"decode_route": route}


def stage_renditions(out: Path, workers: int) -> None:
    manifest = json.loads((out / "manifest.json").read_text())
    rend_dir = out / "renditions"
    rend_dir.mkdir(parents=True, exist_ok=True)
    failed = []
    jobs = [(row["source"], str(rend_dir / f"{row['id']}.jpg")) for row in manifest["images"]]
    with ProcessPoolExecutor(workers) as pool:
        for k, (row, result) in enumerate(zip(manifest["images"], pool.map(_render, jobs), strict=True)):
            row.pop("error", None)
            row.update(result)
            if "error" in result:
                failed.append(row["id"])
            else:
                row["rendition_sha256"] = _sha256(rend_dir / f"{row['id']}.jpg")
            if k % 100 == 0:
                print(f"renditions {k}/{len(jobs)}", flush=True)
    manifest["rendition_failures"] = failed
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    routes = Counter(r.get("decode_route", "unknown") for r in manifest["images"] if r["id"] not in failed)
    print(json.dumps({"renditions": len(list(rend_dir.glob('*.jpg'))), "failed": failed, "routes": routes}))


def stage_verify(out: Path) -> None:
    mine = {r["id"]: r["rendition_sha256"] for r in json.loads((out / "manifest.json").read_text())["images"]
            if "rendition_sha256" in r}
    recorded = _query(
        """
        SELECT DISTINCT ON (image_id) image_id, after_snapshot->'scoring_inputs'->'liqe'->>'sha256'
        FROM job_image_actions
        WHERE phase_code = 'scoring' AND after_snapshot ? 'scoring_inputs' AND image_id = ANY(%s::int[])
        ORDER BY image_id, created_at DESC
        """,
        (list(mine),),
    )
    differ = [i for i, sha in recorded if sha != mine[i]]
    result = {"renditions": len(mine), "recorded": len(recorded), "identical": len(recorded) - len(differ), "differ": differ}
    (out / "verify.json").write_text(json.dumps(result))
    print(json.dumps(result))
    if differ:
        raise SystemExit("renditions differ from what the pipeline scored; do not score them")


def _rows(out: Path) -> list[dict]:
    manifest = json.loads((out / "manifest.json").read_text())
    return [r for r in manifest["images"] if (out / "renditions" / f"{r['id']}.jpg").exists()]


def _passes(rows: list[dict]) -> list[tuple[dict, str]]:
    """Every image once, then the timing stratum again (the noise floor)."""
    return [(r, "main") for r in rows] + [(r, "repeat") for r in rows if r["stratum"].startswith("timing")]


def _score_all(out: Path, name: str, rows: list[dict], score) -> None:
    path = out / f"{name}_scores.jsonl"
    done = _jsonl(path)
    with open(path, "a", encoding="utf-8") as fh:
        for k, (row, pss) in enumerate(_passes(rows)):
            if f"{row['id']}/{pss}" in done:
                continue
            rend = str(out / "renditions" / f"{row['id']}.jpg")
            t0 = time.perf_counter()
            fh.write(json.dumps({"id": row["id"], "pass": pss, **score(rend),
                                 "seconds": round(time.perf_counter() - t0, 4)}) + "\n")
            fh.flush()
            if k % 200 == 0:
                print(f"{name} {k}", flush=True)


# --------------------------------------------------------------------------- tf / torch

def stage_tf(out: Path) -> None:
    import tensorflow as tf

    from scripts.python.run_all_musiq_models import MultiModelMUSIQ

    backend = MultiModelMUSIQ(musiq_engine="tensorflow")  # the reference arm, whatever the config says
    for m in PYIQA:
        if not backend.load_model(m):
            raise RuntimeError(f"TF Hub {m} failed to load")

    def score(rend: str) -> dict:
        return {m: backend.predict_quality(rend, m) for m in PYIQA}

    _score_all(out, "tf", _rows(out), score)
    (out / "tf_env.json").write_text(json.dumps({"tensorflow": tf.__version__,
                                                 "python": platform.python_version()}))


def stage_torch(out: Path) -> None:
    import pyiqa
    import torch

    from modules.arniqa import ArniqaScorer
    from modules.liqe import LiqeScorer
    from modules.topiq import TopiqScorer

    device = torch.device("cuda")
    musiq = {m: pyiqa.create_metric(arch, device=device, as_loss=False) for m, arch in PYIQA.items()}
    fixed = {"liqe": LiqeScorer(device="cuda"), "topiq": TopiqScorer(device="cuda"),
             "arniqa": ArniqaScorer(device="cuda")}

    def score(rend: str) -> dict:
        with torch.no_grad():
            row = {f"pyiqa_{m}": float(metric(rend).reshape(-1)[0]) for m, metric in musiq.items()}
        row.update({m: s.predict(rend).get("score") for m, s in fixed.items()})
        return row

    _score_all(out, "torch", _rows(out), score)
    (out / "torch_env.json").write_text(json.dumps({"torch": torch.__version__, "pyiqa": pyiqa.__version__,
                                                    "python": platform.python_version()}))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--stage", choices=("draw", "renditions", "verify", "tf", "torch"), required=True)
    ap.add_argument("--out", type=Path, default=Path(".agent/scratch/torch_engine/cohort_pipeline"))
    ap.add_argument("--n-random", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=904)
    ap.add_argument("--ids-from", type=Path, help="committed cohort.json; reuse its ids instead of drawing")
    ap.add_argument("--workers", type=int, default=3, help="decode processes for the renditions stage")
    args = ap.parse_args(argv)
    if args.stage == "draw":
        stage_draw(args.out, args.n_random, args.seed, args.ids_from)
    elif args.stage == "renditions":
        stage_renditions(args.out, args.workers)
    elif args.stage == "verify":
        stage_verify(args.out)
    elif args.stage == "tf":
        stage_tf(args.out)
    else:
        stage_torch(args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
