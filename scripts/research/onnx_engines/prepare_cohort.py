"""Pinned real-photo cohort for the ONNX engine study (af-cbrl3, #904 T-4).

Runs in image-scoring-gpu-shell, only while nothing is scoring. Three stages, each in its own
process so TensorFlow and torch never share one:

    python scripts/research/onnx_engines/prepare_cohort.py --stage renditions
    python scripts/research/onnx_engines/prepare_cohort.py --stage torch
    python scripts/research/onnx_engines/prepare_cohort.py --stage tf

renditions  draws the cohort (seeded, read-only SQL) and writes, per image, the production
            scoring input (the 512 px padded JPEG from MultiModelMUSIQ.preprocess_image, as
            pipeline._prepare_registry_inputs makes it) and the production MobileNetV2 input
            (thumbnail first, open_image_for_ml, 224 LANCZOS, keras preprocess_input).
torch       scores every rendition with the production LIQE / TOPIQ / ARNIQA wrappers. This is
            the control arm: it shows whether this environment reproduces the stored scores.
tf          embeds the MobileNetV2 inputs with the production Keras model (control arm against
            the stored embeddings).

Outputs go to --out (default .agent/scratch/onnx_engines/cohort, git-ignored). The id list and
sha256 of every input are in manifest.json; the report quotes the manifest sha256.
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
from pathlib import Path

import numpy as np

IQA_MODELS = ("liqe", "topiq", "arniqa")
MNV2_SPACE = "mobilenet_v2_imagenet_gap"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _draw(n: int, seed: int, ids: list[int] | None = None) -> list[dict]:
    """Seeded draw of images with all three stored IQA scores and a default-space embedding.

    With ids (from a committed cohort.json) the same images are taken in the same order, since
    the seeded draw shifts as new images are imported."""
    from modules.db_postgres import get_pg_connection, release_pg_connection
    from modules.thumbnails import _resolve_thumbnail_filesystem_path
    from modules.utils import convert_path_to_local

    conn = get_pg_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT i.id, i.file_path, i.thumbnail_path, i.thumbnail_path_win
            FROM images i
            JOIN public.image_embeddings e ON e.image_id = i.id
            JOIN embedding_spaces s ON s.id = e.embedding_space_id AND s.code = %s
            WHERE (SELECT count(DISTINCT m.model_name) FROM image_model_scores m
                   WHERE m.image_id = i.id AND m.status = 'success' AND NOT m.is_shadow
                     AND m.model_name IN ('liqe', 'topiq', 'arniqa')) = 3
              AND (%s::int[] IS NULL OR i.id = ANY(%s::int[]))
            ORDER BY md5(i.id::text || %s)
            LIMIT %s
            """,
            (MNV2_SPACE, ids, ids, str(seed), n * 2),
        )
        rows = cur.fetchall()
        if ids:
            order = {image_id: k for k, image_id in enumerate(ids)}
            rows.sort(key=lambda r: order[r[0]])
    finally:
        release_pg_connection(conn)

    picked = []
    for image_id, file_path, thumb, thumb_win in rows:
        src = convert_path_to_local(file_path)
        th = _resolve_thumbnail_filesystem_path(thumb, thumb_win)
        if not (src and os.path.exists(src)):
            continue
        picked.append({"id": image_id, "file_path": file_path, "source": src,
                       "mnv2_path": th if th and os.path.exists(th) else src,
                       "mnv2_from_thumbnail": bool(th and os.path.exists(th))})
        if len(picked) == n:
            break
    return picked


def _stored(ids: list[int]) -> tuple[dict, np.ndarray]:
    from modules.db_postgres import get_pg_connection, release_pg_connection

    conn = get_pg_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT image_id, model_name, raw_score, model_version, scored_at FROM image_model_scores"
            " WHERE image_id = ANY(%s) AND model_name = ANY(%s) AND status = 'success'"
            " AND NOT is_shadow",
            (ids, list(IQA_MODELS)),
        )
        scores: dict = {}
        for image_id, model, raw, version, at in cur.fetchall():
            scores.setdefault(str(image_id), {})[model] = {
                "raw": raw, "version": version, "scored_at": at.isoformat() if at else None}
        cur.execute(
            "SELECT e.image_id, e.embedding FROM public.image_embeddings e"
            " JOIN embedding_spaces s ON s.id = e.embedding_space_id AND s.code = %s"
            " WHERE e.image_id = ANY(%s)",
            (MNV2_SPACE, ids),
        )
        emb = {image_id: np.asarray(getattr(vec, "to_numpy", lambda: vec)(), dtype=np.float32)
               for image_id, vec in cur.fetchall()}
    finally:
        release_pg_connection(conn)
    return scores, np.stack([emb[i] for i in ids])


def stage_renditions(out: Path, n: int, seed: int, ids: list[int] | None = None) -> None:
    from PIL import Image
    from tensorflow.keras.applications.mobilenet_v2 import preprocess_input

    from modules.thumbnails import open_image_for_ml
    from scripts.python.run_all_musiq_models import MultiModelMUSIQ

    rend_dir = out / "renditions"
    rend_dir.mkdir(parents=True, exist_ok=True)
    backend = MultiModelMUSIQ()
    cohort = _draw(n, seed, ids)
    # A rerun reuses inputs already written for the same draw (decoding RAWs is the slow part).
    x_path = out / "mnv2_input.npy"
    reuse_x = x_path.exists() and np.load(x_path, mmap_mode="r").shape[0] == len(cohort)
    mnv2 = []
    tmp = Path(tempfile.mkdtemp(prefix="onnx_cohort_"))
    try:
        for row in cohort:
            dest = rend_dir / f"{row['id']}.jpg"
            if not dest.exists():
                work = tmp / str(row["id"])
                path = backend.preprocess_image(row["source"], output_dir=str(work),
                                                resolution_override=512)
                if not path:
                    raise RuntimeError(f"preprocess_image failed for {row['id']}")
                shutil.copyfile(path, dest)
            row["rendition"] = dest.name
            row["rendition_sha256"] = _sha256(dest)
            if not reuse_x:
                img = open_image_for_ml(row["mnv2_path"]).convert("RGB").resize((224, 224), Image.LANCZOS)
                mnv2.append(preprocess_input(np.array(img, dtype=np.float32)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    ids = [r["id"] for r in cohort]
    if not reuse_x:
        np.save(x_path, np.stack(mnv2).astype(np.float32))
    scores, stored_emb = _stored(ids)
    np.save(out / "stored_mnv2.npy", stored_emb)
    (out / "stored_scores.json").write_text(json.dumps(scores, indent=1))
    manifest = {
        "seed": seed, "n": len(cohort), "ids": ids, "images": cohort,
        "mnv2_input_sha256": _sha256(out / "mnv2_input.npy"),
        "python": platform.python_version(),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print(json.dumps({"n": len(cohort), "from_thumbnail": sum(r["mnv2_from_thumbnail"] for r in cohort),
                      "manifest_sha256": _sha256(out / "manifest.json")}))


def stage_torch(out: Path) -> None:
    import torch
    import pyiqa

    from modules.arniqa import ArniqaScorer
    from modules.liqe import LiqeScorer
    from modules.topiq import TopiqScorer

    manifest = json.loads((out / "manifest.json").read_text())
    scorers = {"liqe": LiqeScorer(device="cuda"), "topiq": TopiqScorer(device="cuda"),
               "arniqa": ArniqaScorer(device="cuda")}
    result = {}
    for row in manifest["images"]:
        path = str(out / "renditions" / row["rendition"])
        result[str(row["id"])] = {m: s.predict(path).get("score") for m, s in scorers.items()}
    (out / "gpushell_torch_scores.json").write_text(json.dumps({
        "env": {"torch": torch.__version__, "pyiqa": pyiqa.__version__, "python": platform.python_version()},
        "scores": result}, indent=1))
    print("torch scores", len(result))


def stage_tf(out: Path) -> None:
    import tensorflow as tf
    from tensorflow.keras.applications import MobileNetV2

    model = MobileNetV2(weights="imagenet", include_top=False, pooling="avg", input_shape=(224, 224, 3))
    x = np.load(out / "mnv2_input.npy")
    emb = model.predict(x, batch_size=32, verbose=0).astype(np.float32)
    np.save(out / "gpushell_tf_mnv2.npy", emb)
    (out / "gpushell_tf_env.json").write_text(json.dumps({"tensorflow": tf.__version__}))
    print("tf embeddings", emb.shape)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--stage", choices=("renditions", "torch", "tf"), required=True)
    ap.add_argument("--out", default=".agent/scratch/onnx_engines/cohort")
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=904)
    ap.add_argument("--ids-from", type=Path,
                    help="cohort.json from the report; reuse its image ids instead of a new draw")
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.stage == "renditions":
        ids = None
        if args.ids_from:
            ids = [row["id"] for row in json.loads(args.ids_from.read_text())["images"]]
        stage_renditions(out, len(ids) if ids else args.n, args.seed, ids)
    elif args.stage == "torch":
        stage_torch(out)
    else:
        stage_tf(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
