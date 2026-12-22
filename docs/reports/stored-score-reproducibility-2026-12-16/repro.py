"""Do stored IQA scores and MobileNetV2 embeddings reproduce from current inputs? (af-x5yty)

Read-only. Runs in image-scoring-gpu-shell with PGOPTIONS='-c default_transaction_read_only=on'.

    python repro.py decode --cohort <af-cbrl3 cohort dir> --out <dir>   # CPU: draws photos, writes inputs
    python repro.py score --out <dir>                                   # GPU: LIQE, TOPIQ, ARNIQA
    python repro.py embed --cohort <dir> --out <dir>                    # GPU: the torch MobileNetV2
    python repro.py portraits --out <dir>                               # GPU: 80 portraits
    python repro.py thumbs --cohort <dir> --out <dir>                   # GPU: backfill rows, thumbnail as input
    python repro.py counts --out <dir>                                  # CPU: library counts, recorded inputs

Score inputs, per photo:
  production  what PrepWorker and ScoringWorker do: convert_raw_to_jpeg, then preprocess_image on that JPEG
  direct      what af-cbrl3 did: preprocess_image on the RAW itself, which honours raw_conversion.method
"""
import argparse
import hashlib
import json
import os
import shutil
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

MODELS = ("liqe", "topiq", "arniqa")
_backend = None


def rows(sql, params=()):
    from modules.db_postgres import execute_select
    return [dict(r) for r in execute_select(sql, params)]


def draw(cohort: Path, new: int) -> list[dict]:
    """Every 5.x photo of the af-cbrl3 cohort, 32 of its older ones, and `new` further 5.2.0 photos."""
    stored = json.loads((cohort / "stored_scores.json").read_text())
    ids = [r["id"] for r in json.loads((cohort / "manifest.json").read_text())["images"]]
    recent = [i for i in ids if stored[str(i)]["liqe"]["version"].startswith("5.")]
    older = [i for i in ids if i not in recent][:32]
    extra = [r["image_id"] for r in rows(
        "SELECT image_id FROM image_model_scores WHERE model_name='liqe' AND model_version='5.2.0'"
        " AND status='success' AND NOT is_shadow AND NOT image_id = ANY(%s)"
        " ORDER BY md5(image_id::text || '904') LIMIT %s", (ids, new))]
    chosen = recent + older + extra
    meta = {r["id"]: r for r in rows(
        "SELECT i.id, i.file_path, e.model, e.orientation FROM images i LEFT JOIN image_exif e ON e.image_id=i.id"
        " WHERE i.id = ANY(%s)", (chosen,))}
    for s in rows("SELECT image_id, model_name, raw_score, model_version, scored_at FROM image_model_scores"
                  " WHERE image_id = ANY(%s) AND model_name = ANY(%s) AND status='success' AND NOT is_shadow",
                  (chosen, list(MODELS))):
        meta[s["image_id"]].setdefault("stored", {})[s["model_name"]] = {
            "raw": s["raw_score"], "version": s["model_version"], "scored_at": str(s["scored_at"])}
    return [dict(meta[i], group="cohort" if i in ids else "extra") for i in chosen if i in meta]


def decode_one(job):
    global _backend
    row, out = job
    from modules.utils import convert_path_to_local
    if _backend is None:
        from scripts.python.run_all_musiq_models import MultiModelMUSIQ
        _backend = MultiModelMUSIQ(skip_gpu=True)
    src = convert_path_to_local(row["file_path"])
    res = {"id": row["id"], "exists": bool(src and os.path.exists(src))}
    if not res["exists"]:
        return res
    tmp = tempfile.mkdtemp(prefix="x5yty_")
    try:
        raw = _backend.is_raw_file(src)
        process = src
        if raw:
            _backend.temp_dir = tmp
            process = _backend.convert_raw_to_jpeg(src)
            res["route"] = _backend.last_raw_conversion_route
            res["rawpy_safe"] = bool(_backend._is_safe_for_rawpy(src))
        for arm, path in (("production", process), ("direct", src)):
            made = path and _backend.preprocess_image(path, output_dir=os.path.join(tmp, arm), resolution_override=512)
            if made:
                shutil.copyfile(made, Path(out) / arm / f"{row['id']}.jpg")
            res[arm] = bool(made)
    except Exception as exc:  # recorded per photo, the run goes on
        res["error"] = f"{type(exc).__name__}: {exc}"[:200]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return res


def decode(args):
    for arm in ("production", "direct"):
        (args.out / arm).mkdir(parents=True, exist_ok=True)
    cohort = draw(args.cohort, args.new)
    with ProcessPoolExecutor(args.workers) as pool:
        done = list(pool.map(decode_one, [(r, str(args.out)) for r in cohort]))
    for row, res in zip(cohort, done, strict=True):
        row["decode"] = res
    (args.out / "photos.json").write_text(json.dumps(cohort, indent=1, default=str))
    print("photos", len(cohort), "errors", [r for r in done if r.get("error") or not r["exists"]][:10])


def score(args):
    import torch
    from modules.arniqa import ArniqaScorer
    from modules.liqe import LiqeScorer
    from modules.topiq import TopiqScorer
    scorers = {"liqe": LiqeScorer(device="cuda"), "topiq": TopiqScorer(device="cuda"), "arniqa": ArniqaScorer(device="cuda")}
    photos = json.loads((args.out / "photos.json").read_text())
    for row in photos:
        for arm in ("production", "direct"):
            path = args.out / arm / f"{row['id']}.jpg"
            if path.exists():
                row.setdefault("recomputed", {})[arm] = {m: s.predict(str(path)).get("score") for m, s in scorers.items()}
    (args.out / "scores.json").write_text(json.dumps(photos, indent=1))
    print("scored", sum("recomputed" in r for r in photos), "peak MiB", torch.cuda.max_memory_allocated() // 2**20)


def portraits(args):
    """Which stored portrait embeddings were computed sideways? Seeded sample of 80."""
    from PIL import Image
    from modules import thumbnails
    from modules.engines.mobilenet_v2_torch import TorchMobileNetV2Embedder, preprocess_input
    net = TorchMobileNetV2Embedder(device=args.device)
    out = []
    for r in rows("SELECT e.image_id, e.updated_at, x.orientation, i.thumbnail_path, e.embedding::text AS v"
                  " FROM public.image_embeddings e JOIN embedding_spaces s ON s.id=e.embedding_space_id"
                  " JOIN image_exif x ON x.image_id=e.image_id JOIN images i ON i.id=e.image_id"
                  " WHERE s.code='mobilenet_v2_imagenet_gap' AND x.orientation IN (6,8)"
                  " ORDER BY md5(e.image_id::text || '904') LIMIT 80"):
        thumb = "/app/thumbnails/" + str(r["thumbnail_path"]).split("/thumbnails/")[-1]
        if not thumb or not os.path.exists(thumb):
            continue
        stored = np.array(json.loads(r["v"]), dtype=np.float32)
        with Image.open(thumb) as im:
            plain = im.convert("RGB")
        item = {"id": r["image_id"], "stored_at": str(r["updated_at"]), "exif_orientation": r["orientation"],
                "thumbnail_newer": os.path.getmtime(thumb) > r["updated_at"].timestamp(), "cosine": {}}
        for base, img in (("sideways", plain), ("upright", thumbnails.open_image_for_ml(thumb).convert("RGB"))):
            for name, how in (("lanczos", Image.LANCZOS), ("nearest", Image.NEAREST)):
                x = np.array(img.resize((224, 224), how), dtype=np.float32)
                v = net.predict(preprocess_input(x[None]))[0]
                item["cosine"][f"{base}_{name}"] = float(v @ stored / (np.linalg.norm(v) * np.linalg.norm(stored)))
        for turn in (90, 180, 270):
            x = np.array(plain.rotate(turn, expand=True).resize((224, 224), Image.LANCZOS), dtype=np.float32)
            v = net.predict(preprocess_input(x[None]))[0]
            item["cosine"][f"thumbnail_rot{turn}"] = float(v @ stored / (np.linalg.norm(v) * np.linalg.norm(stored)))
        out.append(item)
    (args.out / "portraits.json").write_text(json.dumps(out, indent=1))
    print("portraits", len(out))


def thumbs(args):
    """Do the TOPIQ/ARNIQA backfill rows reproduce when the thumbnail is the model input?"""
    from modules.arniqa import ArniqaScorer
    from modules.topiq import TopiqScorer
    scorers = {"topiq": TopiqScorer(device="cuda"), "arniqa": ArniqaScorer(device="cuda")}
    path = {r["id"]: r["mnv2_path"] for r in json.loads((args.cohort / "manifest.json").read_text())["images"]}
    out = []
    for row in json.loads((args.out / "photos.json").read_text()):
        old = [m for m in scorers if not row["stored"].get(m, {"version": "5."})["version"].startswith("5.")]
        if old and row["id"] in path:
            out.append({"id": row["id"], **{m: {"stored": row["stored"][m]["raw"], "version": row["stored"][m]["version"],
                        "thumbnail": scorers[m].predict(path[row["id"]]).get("score")} for m in old}})
    (args.out / "thumbs.json").write_text(json.dumps(out, indent=1))
    print("thumbs", len(out))


def counts(args):
    """Library-wide counts quoted in the report. SQL and file times only, no model."""
    space = ("FROM public.image_embeddings e JOIN embedding_spaces s ON s.id=e.embedding_space_id"
             " WHERE s.code='mobilenet_v2_imagenet_gap'")
    out = {
        "vectors": rows("SELECT count(*) AS n " + space)[0]["n"],
        "migrated_batch": rows("SELECT count(*) AS n, count(e.model_version) AS with_version " + space
                               + " AND date_trunc('minute', e.updated_at) = '2026-05-25 02:35+00'")[0],
        "without_model_version": rows("SELECT count(*) AS n " + space + " AND e.model_version IS NULL")[0]["n"],
        "updated_at": rows("SELECT pg_typeof(e.updated_at)::text AS type, current_setting('TimeZone') AS tz " + space + " LIMIT 1")[0],
        "score_rows": rows("SELECT model_name, model_version, count(*) AS n FROM image_model_scores WHERE model_name = ANY(%s)"
                           " AND status='success' AND NOT is_shadow GROUP BY 1, 2 ORDER BY 1, 3 DESC", (list(MODELS),)),
    }
    # What the pipeline itself recorded about the model input when it scored the photo
    key = "after_snapshot->'scoring_inputs'->'liqe'->>"
    where = " FROM job_image_actions WHERE phase_code='scoring' AND after_snapshot ? 'scoring_inputs' AND created_at > '2026-10-06'"
    out["recorded_decode_routes"] = rows(f"SELECT {key}'decode_route' AS route, count(DISTINCT image_id) AS images{where} GROUP BY 1")
    mine = {int(p.stem): hashlib.sha256(p.read_bytes()).hexdigest() for p in (args.out / "production").glob("*.jpg")}
    latest = {r["image_id"]: r["sha"] for r in rows(
        f"SELECT DISTINCT ON (image_id) image_id, {key}'sha256' AS sha{where} AND image_id = ANY(%s)"
        " ORDER BY image_id, created_at DESC", (list(mine),))}
    out["recorded_input_hashes"] = {"photos": len(latest), "identical_to_recompute": sum(mine[i] == s for i, s in latest.items())}
    portraits = rows("SELECT e.image_id, e.updated_at, i.thumbnail_path FROM public.image_embeddings e"
                     " JOIN embedding_spaces s ON s.id=e.embedding_space_id JOIN images i ON i.id=e.image_id"
                     " JOIN image_exif x ON x.image_id=e.image_id"
                     " WHERE s.code='mobilenet_v2_imagenet_gap' AND x.orientation IN (6,8)")
    tally = {"older": 0, "newer": 0, "missing": 0}
    for r in portraits:
        thumb = "/app/thumbnails/" + str(r["thumbnail_path"]).split("/thumbnails/")[-1]
        key = "missing" if not os.path.exists(thumb) else (
            "newer" if os.path.getmtime(thumb) > r["updated_at"].timestamp() else "older")
        tally[key] += 1
    out["portrait_thumbnail_vs_vector"] = {"portraits": len(portraits), **tally}
    (args.out / "counts.json").write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps(out, default=str))


def embed(args):
    from PIL import Image
    from modules import thumbnails
    from modules.engines.mobilenet_v2_torch import TorchMobileNetV2Embedder, preprocess_input
    images = json.loads((args.cohort / "manifest.json").read_text())["images"]
    ids = [r["id"] for r in images]
    stored = np.load(args.cohort / "stored_mnv2.npy")
    when = {r["image_id"]: str(r["updated_at"]) for r in rows(
        "SELECT e.image_id, e.updated_at FROM public.image_embeddings e JOIN embedding_spaces s ON s.id=e.embedding_space_id"
        " WHERE s.code='mobilenet_v2_imagenet_gap' AND e.image_id = ANY(%s)", (ids,))}
    orient = {r["image_id"]: r["orientation"] for r in rows(
        "SELECT image_id, orientation FROM image_exif WHERE image_id = ANY(%s)", (ids,))}
    net = TorchMobileNetV2Embedder(device=args.device)

    def vec(img):
        x = np.array(img.convert("RGB").resize((224, 224), Image.LANCZOS), dtype=np.float32)
        return net.predict(preprocess_input(x[None]))[0]

    def cos(a, b):
        return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))

    out = []
    for k, r in enumerate(images):
        arms = {}
        thumb = r["mnv2_path"]
        with Image.open(thumb) as im:
            plain = im.convert("RGB")
            tag = im.getexif().get(274, 1)
        arms["thumbnail_nearest"] = plain.resize((224, 224), Image.NEAREST)  # Keras load_img default
        arms["thumbnail_now"] = thumbnails.open_image_for_ml(thumb)
        for turn in (0, 90, 180, 270):
            arms[f"thumbnail_rot{turn}"] = plain.rotate(turn, expand=True)
        item = {"id": r["id"], "stored_at": when.get(r["id"]), "exif_orientation": orient.get(r["id"]),
                "thumb_tag": tag, "thumb_size": plain.size, "thumb_mtime": os.path.getmtime(thumb)}
        item["cosine"] = {name: cos(stored[k], vec(img)) for name, img in arms.items()}
        if item["cosine"]["thumbnail_now"] < 0.999:
            for name, fn in (("original_now", lambda: thumbnails.open_image_for_ml(r["source"])),
                             ("original_as_stored", lambda: thumbnails.open_rendition_for_ml(r["source"]))):
                try:
                    img = fn()
                    img = img[0] if isinstance(img, tuple) else getattr(img, "image", img)
                    item["cosine"][name] = cos(stored[k], vec(img))
                except Exception as exc:
                    item.setdefault("errors", {})[name] = f"{type(exc).__name__}: {exc}"[:160]
        out.append(item)
    (args.out / "embeddings.json").write_text(json.dumps(out, indent=1))
    print("embedded", len(out), "below 0.999 now:", sum(i["cosine"]["thumbnail_now"] < 0.999 for i in out))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="af-x5yty reproducibility check")
    ap.add_argument("stage", choices=("decode", "score", "embed", "portraits", "thumbs", "counts"))
    ap.add_argument("--cohort", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--new", type=int, default=100)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--device", default="cuda")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    {"decode": decode, "score": score, "embed": embed, "portraits": portraits, "thumbs": thumbs, "counts": counts}[a.stage](a)
