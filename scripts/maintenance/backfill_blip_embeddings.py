#!/usr/bin/env python3
"""Backfill ``blip_vit_b16_image`` (768-d) for images missing that embedding space.

The keywords phase stores this vector only while it captions an image. This script runs
the BLIP vision tower alone, on the same input and through the same feature extraction as
``CaptionGenerator.generate``, so the vectors are interchangeable with the stored ones.
It writes nothing else: no captions, keywords, phase status or XMP.

The model always loads in this process; ``gpu_runner`` is not used. Postgres-only.
Run in ``image-scoring-gpu-shell``::

    python -m scripts.maintenance.backfill_blip_embeddings --dry-run
    python -m scripts.maintenance.backfill_blip_embeddings --folder-id 62
    python -m scripts.maintenance.backfill_blip_embeddings

Safe to interrupt: each chunk is committed, and a re-run selects only what is still missing.
Exits 1 if any selected image was not stored; each one is logged with its reason.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from modules.embedding_spaces import BLIP_IMAGE_SPACE_CODE

logger = logging.getLogger("backfill_blip_embeddings")

LOAD_WORKERS = 8


def embed_rows(rows: list, captioner, chunk_size: int = 128) -> tuple[int, list[int]]:
    """Embed and store ``rows``. Returns ``(persisted, ids not stored)``."""
    from modules import db
    from modules.embeddings_extract import extract_blip_image_features
    from modules.tagging_image_processor import _inference_path, _processing_path
    from modules.thumbnails import open_image_for_ml

    captioner.load_model()

    def load(row):
        path = _inference_path(row, _processing_path(row["file_path"]))
        try:
            image = open_image_for_ml(path).convert("RGB")
            return captioner.processor(image, return_tensors="pt")["pixel_values"]
        except Exception as exc:  # noqa: BLE001 — skip an unreadable file, keep the run going
            logger.warning("Cannot load image_id=%s path=%s: %s", row["id"], path, exc)
            return None

    persisted = 0
    failed: list[int] = []
    t0 = last_log = time.time()
    with ThreadPoolExecutor(max_workers=LOAD_WORKERS) as pool:
        for start in range(0, len(rows), chunk_size):
            chunk = rows[start : start + chunk_size]
            vectors = []
            for row, pixels in zip(chunk, pool.map(load, chunk)):
                vector = None
                if pixels is not None:
                    vector = extract_blip_image_features(captioner.model, pixels.to(captioner.device))
                    if vector is None:
                        logger.warning("No BLIP vector for image_id=%s", row["id"])
                if vector is None:
                    failed.append(int(row["id"]))
                else:
                    vectors.append((int(row["id"]), vector, captioner.model_name))
            stored = db.update_image_embeddings_batch_for_space(BLIP_IMAGE_SPACE_CODE, vectors)
            persisted += stored
            if stored < len(vectors):  # one transaction per chunk: an error stores none of it
                unsaved = [image_id for image_id, _, _ in vectors]
                logger.warning("Database write failed for image_ids=%s", unsaved)
                failed.extend(unsaved)

            done = start + len(chunk)
            now = time.time()
            if now - last_log >= 30 or done == len(rows):
                rate = done / max(now - t0, 1e-6)
                logger.info(
                    "%d/%d persisted=%d failed=%d %.1f img/s ETA %.0f min",
                    done, len(rows), persisted, len(failed), rate, (len(rows) - done) / rate / 60,
                )
                last_log = now
    return persisted, failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--folder-id", type=int, default=None, help="Restrict to one folder")
    parser.add_argument("--limit", type=int, default=None, help="Cap number of images")
    parser.add_argument("--device", default=None, help="cuda | cpu (default: auto)")
    parser.add_argument("--dry-run", action="store_true", help="Count missing images only")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    from modules import db, db_postgres, embedding_spaces, tagging

    if db._get_db_engine() != "postgres":  # noqa: SLF001
        logger.error("Backfill requires database.engine = 'postgres'.")
        return 2
    if embedding_spaces.get_embedding_space_id(BLIP_IMAGE_SPACE_CODE) is None:
        logger.error("Space %s is not registered, or the database is unreachable.", BLIP_IMAGE_SPACE_CODE)
        return 2

    # Without raise_on_error a failed query would look like "nothing missing" and exit 0.
    selection = {"limit": args.limit, "raise_on_error": True}
    if args.folder_id is not None:
        folder = db_postgres.execute_select_one("SELECT path FROM folders WHERE id = %s", (args.folder_id,))
        if not folder:
            logger.error("Unknown folder_id=%s", args.folder_id)
            return 2
        selection["folder_path"] = folder["path"]

    rows = db.get_images_missing_embedding_for_space(BLIP_IMAGE_SPACE_CODE, **selection)
    logger.info("Images missing %s: %d", BLIP_IMAGE_SPACE_CODE, len(rows))
    if args.dry_run or not rows:
        return 0

    persisted, failed = embed_rows(rows, tagging.CaptionGenerator(device=args.device))
    logger.info("Persisted %d/%d embeddings for %s", persisted, len(rows), BLIP_IMAGE_SPACE_CODE)
    if failed:
        logger.warning("Not stored: %d image(s): %s", len(failed), failed)

    # A failed COMMIT is swallowed by PGConnectionManager, so ``persisted`` can be too high: ask the database.
    selection["limit"] = None
    missing = {int(r["id"]) for r in db.get_images_missing_embedding_for_space(BLIP_IMAGE_SPACE_CODE, **selection)}
    lost = sorted(missing.intersection(int(r["id"]) for r in rows).difference(failed))
    if lost:
        logger.warning("Reported as stored but not in the database: %d image(s): %s", len(lost), lost)
    return 0 if persisted == len(rows) and not lost else 1


if __name__ == "__main__":
    sys.exit(main())
