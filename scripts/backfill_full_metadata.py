#!/usr/bin/env python3
"""Store the complete EXIF and XMP of photos that don't have it yet (see modules/full_metadata.py).

Only reads the photo files. Skips photos that are done, so it can be stopped with Ctrl+C and started again.
Waits while a pipeline job is queued or running. Reports speed and size after the first 200 photos.

    scripts\\batch\\docker_gpu_run.bat scripts/backfill_full_metadata.py --limit 200
    scripts\\batch\\docker_gpu_run.bat scripts/backfill_full_metadata.py --folder /mnt/d/Photos/2026
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

from modules import config, db_postgres  # noqa: E402
from modules.full_metadata import SOURCE, store_full_metadata  # noqa: E402

logger = logging.getLogger("backfill_full_metadata")

PAGE = 500
REPORT_AFTER = 200
MAX_FAILURES_IN_A_ROW = 25
JOB_CHECK_SECONDS = 10

_TODO = """
    FROM images i
    WHERE i.id > %(after)s AND i.file_path IS NOT NULL
      AND (%(folder)s::text IS NULL OR starts_with(i.file_path, %(folder)s))
      AND (%(force)s OR NOT EXISTS (
          SELECT 1 FROM image_metadata_entries e WHERE e.image_id = i.id AND e.kind = 'exif' AND e.source = %(source)s))
"""


def _wait_for_jobs() -> None:
    waiting = False
    while db_postgres.execute_select_one("SELECT 1 FROM jobs WHERE status IN ('queued', 'running') LIMIT 1"):
        if not waiting:
            logger.info("A pipeline job is queued or running; waiting until it is done.")
            waiting = True
        time.sleep(JOB_CHECK_SECONDS)


def _stored_bytes(image_ids: list[int]) -> int:
    row = db_postgres.execute_select_one(
        "SELECT coalesce(sum(pg_column_size(data)), 0) AS bytes FROM image_metadata_entries "
        "WHERE source = %s AND image_id = ANY(%s)", (SOURCE, image_ids))
    return int(row["bytes"])


def run(folder: str | None, limit: int | None, force: bool, dry_run: bool) -> int:
    params = {"after": 0, "force": force, "source": SOURCE, "folder": folder.rstrip("/\\") + "/" if folder else None}
    total = int(db_postgres.execute_select_one("SELECT count(*) AS n" + _TODO, params)["n"])
    planned = min(total, limit) if limit else total
    logger.info("%d photos to read, %d in this run.", total, planned)
    if dry_run:
        return 0

    done: list[int] = []
    failed = failed_in_a_row = 0
    checked_jobs = float("-inf")
    busy = 0.0
    while len(done) + failed < planned:
        rows = db_postgres.execute_select(
            "SELECT i.id, i.file_path" + _TODO + " ORDER BY i.id LIMIT %(page)s",
            {**params, "page": min(PAGE, planned - len(done) - failed)})
        if not rows:
            break
        for row in rows:
            if time.monotonic() - checked_jobs >= JOB_CHECK_SECONDS:
                _wait_for_jobs()
                checked_jobs = time.monotonic()
            started = time.monotonic()
            try:
                store_full_metadata(row["file_path"], row["id"])
                done.append(row["id"])
                failed_in_a_row = 0
            except Exception as e:
                failed += 1
                failed_in_a_row += 1
                logger.warning("image_id=%s: %s", row["id"], e)
                if failed_in_a_row >= MAX_FAILURES_IN_A_ROW:
                    logger.error("%d photos in a row failed. Is the photo drive available? Stopping.", failed_in_a_row)
                    return 1
            busy += time.monotonic() - started
            count = len(done) + failed
            if count == REPORT_AFTER and done:
                size = _stored_bytes(done) / len(done)
                logger.info("Per photo: %.2f s, %.1f KB. The other %d photos: about %.1f hours and %.2f GB.",
                            busy / count, size / 1024, total - count, busy / count * (total - count) / 3600,
                            size * (total - count) / 1024**3)
            elif count % PAGE == 0:
                logger.info("%d of %d photos, %d failed.", count, planned, failed)
        params["after"] = rows[-1]["id"]
    logger.info("Done: %d photos stored, %d failed. Failed photos are tried again in the next run.", len(done), failed)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--folder", help="Only photos in this folder and below, as the path is stored in the database")
    parser.add_argument("--limit", type=int, help="At most this many photos")
    parser.add_argument("--force", action="store_true", help="Read photos again that are done")
    parser.add_argument("--dry-run", action="store_true", help="Only count")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if config.get_database_engine() != "postgres":
        logger.error("This needs PostgreSQL.")
        return 2
    try:
        return run(args.folder, args.limit, args.force, args.dry_run)
    except KeyboardInterrupt:
        logger.info("Stopped. Start it again to continue.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
