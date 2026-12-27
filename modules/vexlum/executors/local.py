"""Read-only actions on local files: photo metadata, sidecar, configuration check, log search.

Every path goes through ``_readable_file``, and nothing here opens a file for writing.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections import deque
from contextlib import suppress
from functools import lru_cache
from pathlib import Path
from typing import Any

from modules.config_rules import value_issues
from modules.mcp.actions.errors import McpActionError, PolicyError, ValidationError
from modules.redact_sensitive import REDACTED, is_sensitive_key, redact_all, redact_text

SETTING = "VEXLUM_LOCAL_ROOTS"
EXIFTOOL_TIMEOUT_SECONDS = 30
MAX_PARSED_BYTES = 5 * 1024 * 1024  # sidecar and configuration
MAX_LOG_BYTES = 20 * 1024 * 1024
MAX_LINE_BYTES = 16 * 1024
MAX_TEXT = 1000

_PHOTO = re.compile(
    r"\.(jpe?g|png|tiff?|webp|hei[cf]|avif|gif|bmp|dng|nef|nrw|cr2|cr3|crw|arw|sr2|srf|raf|orf|rw2|pef|srw|raw)$", re.IGNORECASE
)
_SIDECAR = re.compile(r"\.xmp$", re.IGNORECASE)
_CONFIG = re.compile(r"\.json$", re.IGNORECASE)
_LOG = re.compile(r"\.(log|out|err|jsonl)([.-]\d[\d-]*)?$", re.IGNORECASE)
_NEVER = re.compile(r"^(\.|secrets\.json$)", re.IGNORECASE)  # hidden files, and the one that holds the secrets


class LocalFileError(McpActionError):
    code = "local_file_error"


class LocalSettingError(McpActionError):
    code = "local_setting_error"


# --------------------------------------------------------------------------- which files may be read


@lru_cache(maxsize=1)
def _start_folder() -> str:
    return os.getcwd()


def allowed_folders() -> list[Path]:
    entries = [e.strip() for e in (os.environ.get(SETTING) or "").split(os.pathsep) if e.strip()]
    if not entries:
        start = Path(_start_folder())
        if start.parent == start:
            raise LocalSettingError(
                f"The server was started in {start}, which is a whole drive. Set {SETTING} to the folders that local "
                "actions may read."
            )
        return [start]
    folders = [Path(e).expanduser() for e in entries]
    for number, folder in enumerate(folders, 1):
        if not folder.is_absolute():
            raise LocalSettingError(
                f"Folder {number} in {SETTING} is not a full path on the machine that runs the server. Separate folders "
                f"with {os.pathsep!r}."
            )
    return folders


def _inside(path: Path, folders: list[Path]) -> bool:
    return any(path.is_relative_to(folder) for folder in folders)


def _allowed_path(value: str) -> Path:
    """The real path behind ``value``, if it is in an allowed folder. It doesn't have to exist."""
    if any(ord(c) < 32 for c in value):
        raise ValidationError("path must not contain control characters")
    folders = allowed_folders()
    real_folders = [Path(os.path.realpath(f)) for f in folders]
    # First by its text alone, so that nothing outside is touched: on Windows, a look at a network path signs in there.
    path = Path(os.path.abspath(os.path.join(_start_folder(), value)))
    if _inside(path, [Path(os.path.abspath(f)) for f in folders] + real_folders):
        real = Path(os.path.realpath(path))
        if _inside(real, real_folders):
            if os.name == "nt" and ":" in str(real)[2:]:
                raise ValidationError("path must not name an alternate data stream")
            return real
    raise PolicyError(
        f"The path is outside the folders that local actions may read. {SETTING} sets them.",
        details={"policy": "outside_allowed_folders", "allowed_folders": [str(f) for f in folders]},
    )


def _readable_file(value: str, kind: re.Pattern[str], what: str) -> Path:
    path = _allowed_path(value)
    if _NEVER.search(path.name) or not kind.search(path.name):
        raise PolicyError(f"This action reads only {what}, and no hidden files.", details={"policy": "file_type", "file": path.name})
    if not path.is_file():
        raise LocalFileError(f"There is no such file: {path}")
    return path


def _read_bytes(path: Path) -> bytes:
    with path.open("rb") as f:
        data = f.read(MAX_PARSED_BYTES + 1)
    if len(data) > MAX_PARSED_BYTES:
        raise LocalFileError(f"{path.name} is larger than {MAX_PARSED_BYTES // 1024 // 1024} MB.")
    return data


# --------------------------------------------------------------------------- photo metadata


def _exiftool() -> str:
    found = shutil.which("exiftool")
    # On Windows the current folder comes first, and an allowed folder could hold any program under that name.
    if not found or not os.path.isabs(found):
        raise LocalFileError("exiftool is not installed, or not on the PATH of the server. Get it from exiftool.org.")
    return found


def _run_exiftool(path: Path) -> bytes:
    # The path goes in over stdin: on Windows, exiftool can't read every character from its command line.
    command = [_exiftool(), "-config", "", "-json", "-G", "-charset", "filename=utf8", "-@", "-"]
    hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    process = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **hidden
    )
    try:
        return process.communicate(f"{path}\n".encode(), timeout=EXIFTOOL_TIMEOUT_SECONDS)[0]
    except subprocess.TimeoutExpired:
        process.kill()
        with suppress(subprocess.TimeoutExpired):  # a program that exiftool started can still hold the output
            process.communicate(timeout=5)
        raise LocalFileError(f"exiftool took longer than {EXIFTOOL_TIMEOUT_SECONDS} seconds.") from None


def _photo_metadata(args: dict[str, Any]) -> dict[str, Any]:
    path = _readable_file(args["path"], _PHOTO, "photo files")
    try:
        found = json.loads(_run_exiftool(path).decode("utf-8", "replace"))[0]
    except (ValueError, LookupError):
        raise LocalFileError(f"exiftool found no metadata in {path.name}.") from None
    if found.get("ExifTool:Error"):
        raise LocalFileError(f"exiftool can't read {path.name}: {redact_text(str(found['ExifTool:Error']))}")
    found.pop("SourceFile", None)
    wanted = {str(t).lower() for t in args.get("tags") or []}
    if wanted:
        found = {k: v for k, v in found.items() if k.lower() in wanted or k.split(":")[-1].lower() in wanted}
    return {"path": str(path), "metadata": _shown(found)}


# --------------------------------------------------------------------------- sidecar

_RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
_PREFIXES = {
    "http://ns.adobe.com/xap/1.0/": "xmp",
    "http://ns.adobe.com/xap/1.0/mm/": "xmpMM",
    "http://purl.org/dc/elements/1.1/": "dc",
    "http://ns.adobe.com/photoshop/1.0/": "photoshop",
    "http://ns.adobe.com/xmp/1.0/DynamicMedia/": "xmpDM",
    "http://ns.microsoft.com/photo/1.0/": "MicrosoftPhoto",
    "http://iptc.org/std/Iptc4xmpCore/1.0/": "iptcCore",
}


class _Builder(ET.TreeBuilder):
    def __init__(self) -> None:
        super().__init__()
        self.prefixes = dict(_PREFIXES)

    def start_ns(self, prefix: str, uri: str) -> None:
        self.prefixes.setdefault(uri, prefix)

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise LocalFileError("The sidecar has a DOCTYPE, which XMP doesn't use. It was not read.")


def _value(element: ET.Element, name: Any) -> Any:
    children = [c for c in element if isinstance(c.tag, str)]
    if len(children) == 1 and children[0].tag in (f"{_RDF}Bag", f"{_RDF}Seq"):
        return [_value(item, name) for item in children[0]]
    if len(children) == 1 and children[0].tag == f"{_RDF}Alt":
        texts = {item.get(_LANG, "x-default"): _value(item, name) for item in children[0]}
        return texts["x-default"] if list(texts) == ["x-default"] else texts
    if len(children) == 1 and children[0].tag == f"{_RDF}Description":
        return _properties(children[0], name)
    if children or any(not a.startswith("{http://www.w3.org/") for a in element.attrib):
        return _properties(element, name)
    return (element.text or "").strip() or element.get(f"{_RDF}resource", "")


def _properties(element: ET.Element, name: Any) -> dict[str, Any]:
    found = {name(k): v for k, v in element.attrib.items() if not k.startswith("{http://www.w3.org/")}
    for child in element:
        if isinstance(child.tag, str):
            found.setdefault(name(child.tag), _value(child, name))
    return found


def _photo_sidecar(args: dict[str, Any]) -> dict[str, Any]:
    asked = _allowed_path(args["path"])
    if _PHOTO.search(asked.name):
        # Beside the path as it was given: a link to a photo elsewhere in the allowed folders has its own sidecar.
        given = Path(os.path.abspath(os.path.join(_start_folder(), args["path"])))
        names = [given.with_suffix(".xmp"), given.with_suffix(".XMP"), Path(f"{given}.xmp"), Path(f"{given}.XMP")]
        sidecar = next((n for n in names if os.path.lexists(n)), None)
        if sidecar is None:
            raise LocalFileError(f"{given.name} has no sidecar ({names[0].name} or {names[2].name}).")
    else:
        sidecar = Path(args["path"])
    path = _readable_file(str(sidecar), _SIDECAR, "photo files and their .xmp files")
    builder = _Builder()
    parser = ET.XMLParser(target=builder)
    try:
        parser.feed(_read_bytes(path))
        root = parser.close()

        def name(tag: str) -> str:
            uri, _, local = tag.removeprefix("{").rpartition("}")
            return f"{builder.prefixes.get(uri) or uri}:{local}" if uri else local

        found: dict[str, Any] = {}
        for rdf in root.iter(f"{_RDF}RDF"):
            for description in rdf.findall(f"{_RDF}Description"):
                for key, value in _properties(description, name).items():
                    found.setdefault(key, value)
    except ET.ParseError as exc:
        raise LocalFileError(f"{path.name} is not valid XML (line {exc.position[0]}).") from None
    except RecursionError:
        raise LocalFileError(f"{path.name} is nested too deeply.") from None
    if not found:
        raise LocalFileError(f"{path.name} holds no XMP properties.")
    return {"path": str(path), "properties": _shown(found)}


# --------------------------------------------------------------------------- configuration


def _secret_keys(data: Any, prefix: str = "") -> list[str]:
    if isinstance(data, list):
        return [k for i, item in enumerate(data) for k in _secret_keys(item, f"{prefix}[{i}]")]
    if not isinstance(data, dict):
        return []
    found = []
    for key, value in data.items():
        name = f"{prefix}.{key}" if prefix else str(key)
        if is_sensitive_key(key) and isinstance(value, str) and value:
            found.append(name)
        else:
            found += _secret_keys(value, name)
    return found


def _check_config_file(args: dict[str, Any]) -> dict[str, Any]:
    path = _readable_file(args["path"], _CONFIG, ".json files, except secrets.json")
    repeated: list[str] = []

    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in items:
            if key in out:
                repeated.append(key)
            out[key] = value
        return out

    issues, secrets = [], []
    try:
        data = json.loads(_read_bytes(path).decode("utf-8"), object_pairs_hook=pairs)
        if isinstance(data, dict):
            engine = data["database"].get("engine") if isinstance(data.get("database"), dict) else None
            issues = value_issues(data, engine=str(engine).strip().lower() if engine else None)
            secrets = _secret_keys(data)
        else:
            issues = ["The file must hold a JSON object"]
    except UnicodeDecodeError:
        issues = ["The file is not UTF-8 text"]
    except json.JSONDecodeError as exc:  # its message holds a position, but nothing from the file
        issues = [f"The file is not valid JSON: {exc}"]
    except RecursionError:
        issues = ["The file is nested too deeply"]
    issues += [f"The key {key!r} is there more than once in one object; the last one counts" for key in repeated]
    return {
        "path": str(path),
        "ok": not issues,
        "issues": _shorten([redact_text(issue) for issue in issues]),
        "settings_with_a_secret": _shorten(secrets),
    }


# --------------------------------------------------------------------------- log search

_CONTROL = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f]")


def _log_lines(path: Path) -> tuple[bool, Any]:
    size = path.stat().st_size
    start = max(0, size - MAX_LOG_BYTES)

    def lines() -> Any:
        with path.open("rb") as f:
            f.seek(start)
            if start:
                f.readline()  # the rest of a line that started earlier
            while f.tell() < size:
                line = f.readline(MAX_LINE_BYTES)
                if b"\x00" in line:
                    raise LocalFileError(f"{path.name} is not a UTF-8 text file.")
                rest = line
                while rest and not rest.endswith(b"\n"):  # what follows in a very long line is not searched
                    rest = f.readline(MAX_LINE_BYTES)
                yield _CONTROL.sub("", line.decode("utf-8", "replace")).rstrip()

    return start == 0, lines()


def _search_log_file(args: dict[str, Any]) -> dict[str, Any]:
    path = _readable_file(args["path"], _LOG, "log files (.log, .out, .err, .jsonl)")
    text = args["text"].lower()
    complete, lines = _log_lines(path)
    matches: deque[dict[str, Any]] = deque(maxlen=args.get("limit") or 50)
    total, in_key = 0, False
    for number, line in enumerate(lines, 1):
        if "PRIVATE KEY-----" in line:
            in_key = "-----BEGIN" in line.rpartition("-----END")[2]
            line = REDACTED
        elif in_key:
            line = REDACTED
        if text not in line.lower():
            continue
        # Search what is left after masking. Otherwise a search could find out a secret piece by piece.
        line = redact_text(line)
        at = line.lower().find(text)
        if at < 0:
            continue
        total += 1
        begin = max(0, at - MAX_TEXT // 2) if len(line) > MAX_TEXT else 0
        shown = line[begin : begin + MAX_TEXT]
        matches.append({**({"line": number} if complete else {}), "text": shown})
    return {
        "path": str(path),
        "matches": list(matches),
        "total_matches": total,
        "whole_file_searched": complete,
    }


# ---------------------------------------------------------------------------


def _shorten(value: Any, limit: int = MAX_TEXT) -> Any:
    if isinstance(value, dict):
        return {k: _shorten(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [_shorten(v, limit) for v in value]
    return f"{value[:limit]}..." if isinstance(value, str) and len(value) > limit else value


def _shown(value: Any) -> Any:
    """Without secrets, and with short texts. The first cut only keeps the masking fast."""
    return _shorten(redact_all(_shorten(value, MAX_LINE_BYTES)))


_OPS = {
    "photo_metadata": _photo_metadata,
    "photo_sidecar": _photo_sidecar,
    "check_config_file": _check_config_file,
    "search_log_file": _search_log_file,
}


def run_local(record: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    try:
        return _OPS[record["executor"]["op"]](args)
    except OSError as exc:
        raise LocalFileError(f"The file can't be read ({type(exc).__name__}).") from exc
