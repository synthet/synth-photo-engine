"""Complete EXIF and XMP of a photo as custom metadata entries (modules/image_metadata.py).

One read-only exiftool call reads the photo and its sidecar. All tags, with their group names, are stored as up to
three entries: ``exif`` (everything in the file except XMP), ``xmp/embedded`` and ``xmp/sidecar``. They are a
snapshot; ``image_exif`` and ``image_xmp`` stay the source for the pipeline.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from datetime import datetime, timezone
from typing import Any

from modules import image_metadata, utils, xmp
from modules.exif_extractor import get_exiftool_path, get_exiftool_timeout_seconds, get_exiftool_version

logger = logging.getLogger(__name__)

SOURCE = "exiftool"
#: Paths, file times and program details: they change without a change to the photo.
_SKIPPED_GROUPS = ("System", "ExifTool")


class FullMetadataError(RuntimeError):
    """The file couldn't be read."""


def _tags(raw: dict[str, Any]) -> dict[str, Any]:
    """Tags with a group name, without skipped groups and without embedded images and other binary data."""
    return {
        tag: value
        for tag, value in raw.items()
        if ":" in tag
        and tag.split(":", 1)[0] not in _SKIPPED_GROUPS
        and not (isinstance(value, str) and value.startswith("(Binary data "))
    }


def _xmp_problem(raw: dict[str, Any]) -> str | None:
    """Why the XMP in exiftool's answer is damaged. Exiftool calls that a warning and may still return some tags."""
    problem = raw.get("ExifTool:Error") or str(raw.get("ExifTool:Warning", ""))
    return problem if "ExifTool:Error" in raw or "XMP format error" in problem else None


def read_full_metadata(image_path: str) -> dict[tuple[str, str], dict[str, Any]]:
    """All tags by entry kind and name; ``{}`` when there are none. The key of damaged XMP is missing."""
    exiftool = get_exiftool_path()
    if not exiftool:
        raise FullMetadataError("exiftool not found")
    path = utils.convert_path_to_local(image_path)
    if not os.path.isfile(path):
        raise FullMetadataError(f"file not found: {image_path}")
    sidecar = xmp.get_xmp_path(image_path)
    files = [path] + ([sidecar] if os.path.isfile(sidecar) else [])
    try:
        result = subprocess.run(
            [exiftool, "-j", "-G1", "-n", "-struct", *files],
            capture_output=True, encoding="utf-8", errors="replace", timeout=get_exiftool_timeout_seconds(write=False),
        )
        raw = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        raise FullMetadataError(f"exiftool failed for {image_path}: {e}") from e
    if len(raw) != len(files) or "ExifTool:Error" in raw[0]:
        reason = raw[0].get("ExifTool:Error") if raw else None
        raise FullMetadataError(f"exiftool couldn't read {image_path}: {reason or result.stderr.strip()[:500]}")

    photo = _tags(raw[0])
    found = {
        ("exif", ""): {tag: value for tag, value in photo.items() if not tag.startswith("XMP")},
        ("xmp", "embedded"): {tag: value for tag, value in photo.items() if tag.startswith("XMP")},
        ("xmp", "sidecar"): {},
    }
    damaged = {"embedded": _xmp_problem(raw[0])}
    if len(raw) > 1:
        tags = {tag: value for tag, value in _tags(raw[1]).items() if tag.startswith("XMP")}
        found["xmp", "sidecar"] = tags
        # A file that was cut off early gives neither tags nor a warning.
        damaged["sidecar"] = _xmp_problem(raw[1]) or (None if tags else "no XMP found")
    for name, problem in damaged.items():
        if problem:
            logger.warning("The %s XMP of %s can't be read; a stored entry stays: %s", name, image_path, problem)
            del found["xmp", name]
    return found


def store_full_metadata(image_path: str, image_id: int) -> None:
    """Read the photo and replace its stored EXIF and XMP entries. An entry whose tags are gone is deleted.

    The ``exif`` entry is saved last: it marks the photo as done.
    """
    found = read_full_metadata(image_path)
    provenance = {
        "exiftool_version": get_exiftool_version(),
        "options": "-G1 -n -struct",
        "read_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    # The version stays empty, so that another exiftool version replaces the entry instead of adding one.
    for (kind, name), tags in sorted(found.items(), reverse=True):
        if not tags:
            continue
        try:
            image_metadata.upsert_entry(image_id, kind, SOURCE, name=name, data=tags, provenance=provenance)
        except ValueError as e:  # e.g. more than 1 MB; the photo's other entries are still worth having
            if kind == "exif":
                raise
            logger.warning("The %s XMP of %s wasn't stored: %s", name, image_path, e)
    for entry in image_metadata.list_entries(image_id, source=SOURCE):
        if found.get((entry["kind"], entry["name"])) == {}:
            image_metadata.delete_entry(entry["id"])


def try_store_full_metadata(image_path: str, image_id: int) -> None:
    """For the metadata step: a failure is logged and never fails the photo."""
    try:
        store_full_metadata(image_path, image_id)
    except image_metadata.PostgresRequired:
        logger.debug("Complete EXIF/XMP is only stored on PostgreSQL")
    except Exception as e:
        logger.warning("Complete EXIF/XMP wasn't stored for image_id=%s: %s", image_id, e)
