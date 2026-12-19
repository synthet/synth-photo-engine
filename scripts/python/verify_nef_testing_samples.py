#!/usr/bin/env python3
"""
Verify Nikon NEF samples under tests/fixtures/testing_samples (SHA-256, exifread, rawpy).

Exits 1 when a file differs from its SHA-256 in manifest.json, when its EXIF can't be read, or
when no file could be checked. A root without a manifest is checked against the repo's.

Optional --exiftool prints Make/Model/BitsPerSample/NEFCompression/Compression/ImageSize
when the exiftool binary is on PATH.

See NEF_TESTING_SAMPLES_URLS.md; use build_nef_testing_manifest.py for manifest.json.

  python scripts/python/verify_nef_testing_samples.py
  python scripts/python/verify_nef_testing_samples.py --exiftool
  python scripts/python/verify_nef_testing_samples.py "<repo>\\tests\\fixtures\\testing_samples"
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import exifread
import rawpy

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from modules.testing_samples_paths import default_testing_samples_root  # noqa: E402

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from nef_testing_manifest import collect_nef_paths, load_manifest, sha256_file


def verify_nef_exiftool(file_path: str) -> None:
    from nef_testing_manifest import exiftool_available, read_exiftool_tags

    if not exiftool_available():
        print("  [exiftool] not on PATH (install ExifTool for full Nikon RAW tags)")
        return
    tags = read_exiftool_tags(Path(file_path))
    if "ExifToolError" in tags:
        print(f"  [exiftool] {tags['ExifToolError']}")
        return
    for key in ("Make", "Model", "ImageSize", "BitsPerSample", "NEFCompression", "Compression"):
        if key in tags:
            print(f"  [exiftool] {key}: {tags[key]}")


def recorded_hashes(root: Path) -> dict[str, str]:
    manifest = load_manifest(root) or load_manifest(Path(default_testing_samples_root()))
    return {entry["path"]: entry["sha256"] for entry in manifest["files"]} if manifest else {}


def verify_nef(file_path: str, *, with_exiftool: bool) -> bool:
    """Prints what the file holds. False when its EXIF can't be read."""
    print(f"--- Verifying: {file_path} ---")
    try:
        with open(file_path, "rb") as f:
            tags = exifread.process_file(f, details=False)
            model = tags.get("Image Model", "Unknown")
            software = tags.get("Image Software", "Unknown")
            print(f"  Camera Model (EXIF): {model}")
            print(f"  Software: {software}")
    except Exception as e:
        print(f"  EXIF error: {e}")
        print()
        return False

    try:
        with rawpy.imread(file_path) as raw:
            print(f"  Dimensions: {raw.sizes.width}x{raw.sizes.height}")
            print(f"  RAW Type: {raw.raw_type}")
            cfa = raw.color_desc
            print(f"  Color Filter Array: {cfa.decode() if isinstance(cfa, bytes) else cfa}")
    except Exception as e:
        print(f"  rawpy: {e} (common for Z8 High Efficiency until LibRaw/rawpy catch up)")

    if with_exiftool:
        verify_nef_exiftool(file_path)
    print()
    return True


def default_root() -> str:
    return os.environ.get("NEF_TEST_SAMPLES_ROOT", default_testing_samples_root())


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify NEF samples (exifread, rawpy, optional exiftool).")
    parser.add_argument("root", nargs="?", default=None, help="Testing samples root (default: repo tests/fixtures/testing_samples)")
    parser.add_argument("--exiftool", action="store_true", help="Also print ExifTool Nikon RAW tags")
    args = parser.parse_args()

    root_dir = args.root if args.root else default_root()
    if not os.path.isdir(root_dir):
        print(f"Directory not found: {root_dir}", file=sys.stderr)
        return 1

    root = Path(root_dir)
    paths = collect_nef_paths(root)
    if not paths:
        print(f"No .NEF files under {root_dir}. Run download_nef_testing_samples.py first.", file=sys.stderr)
        return 1

    recorded = recorded_hashes(root)
    matched = 0
    unlisted = 0
    problems: list[str] = []
    for path in paths:
        rel = path.relative_to(root).as_posix()
        if not verify_nef(str(path), with_exiftool=args.exiftool):
            problems.append(f"{rel}: EXIF can't be read")
        if rel not in recorded:
            unlisted += 1
        elif sha256_file(path) == recorded[rel]:
            matched += 1
        else:
            problems.append(f"{rel}: SHA-256 differs from manifest.json")

    print(f"{len(paths)} file(s): {matched} match manifest.json, {unlisted} not listed in it")
    if unlisted == len(paths):
        problems.append("No hash was checked. Pass the folder that holds public/.")
    for problem in problems:
        print(f"  {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
