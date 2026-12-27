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


def read_full_metadata(image_path: str) -> dict[tuple[str, str], dict[str, Any]]:
    """All tags by entry kind and name; ``{}`` when there are none. The sidecar's key is missing if it can't be read."""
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
    if len(raw) > 1:
        if "ExifTool:Error" in raw[1]:
            logger.warning("exiftool couldn't read the sidecar of %s: %s", image_path, raw[1]["ExifTool:Error"])
            del found["xmp", "sidecar"]
        else:
            found["xmp", "sidecar"] = {t: value for t, value in _tags(raw[1]).items() if t.startswith("XMP")}
    return found


def store_full_metadata(image_path: str, image_id: int) -> None:
    """Read the photo and replace its stored EXIF and XMP entries. An entry whose tags are gone is deleted."""
    found = read_full_metadata(image_path)
    provenance = {
        "exiftool_version": get_exiftool_version(),
        "options": "-G1 -n -struct",
        "read_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    # The version stays empty, so that another exiftool version replaces the entry instead of adding one.
    image_metadata.upsert_entries(
        {"image_id": image_id, "kind": kind, "source": SOURCE, "name": name, "data": tags, "provenance": provenance}
        for (kind, name), tags in found.items() if tags
    )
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
