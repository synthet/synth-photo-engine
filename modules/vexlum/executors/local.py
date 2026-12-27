"""Read-only actions on local files: photo metadata, sidecar, configuration check, log search.

Every path goes through ``_readable_file``, and nothing here opens a file for writing.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from contextlib import suppress
from functools import lru_cache
from pathlib import Path
from typing import Any

from modules.config_rules import value_issues
from modules.mcp.actions.errors import McpActionError, PolicyError, ValidationError
from modules.redact_sensitive import (
    is_sensitive_key,
    names_above,
    redact_all,
    redact_text,
)

SETTING = "VEXLUM_LOCAL_ROOTS"
EXIFTOOL_TIMEOUT_SECONDS = 30
MAX_PARSED_BYTES = 5 * 1024 * 1024  # sidecar and configuration
MAX_LOG_BYTES = 20 * 1024 * 1024
MAX_LINE = 16 * 1024  # of a longer line, only the beginning is searched
MAX_SEARCH_SECONDS = 10.0
MAX_NAMES = 100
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
    folders = [Path(os.path.expanduser(e)) for e in entries]  # leaves an unknown ~name as it is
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
    if any(ord(c) < 32 or 0xD800 <= ord(c) < 0xE000 for c in value):
        raise ValidationError("path must not contain control characters or broken Unicode")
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
    except (LookupError, ValueError):
        raise LocalFileError(f"{path.name} names a text encoding that can't be read.") from None
    except RecursionError:
        raise LocalFileError(f"{path.name} is nested too deeply.") from None
    if not found:
        raise LocalFileError(f"{path.name} holds no XMP properties.")
    return {"path": str(path), "properties": _shown(found)}


# --------------------------------------------------------------------------- configuration


def _name(key: Any) -> str:
    return redact_text(_first_part(str(key), MAX_NAMES))


def _holds_a_value(value: Any, *, count: bool) -> bool:
    """Whether there is anything in ``value`` that could be a secret. A number after "tokens" is a ``count``."""
    if isinstance(value, dict | list):
        return any(_holds_a_value(v, count=count) for v in (value.values() if isinstance(value, dict) else value))
    return bool(value) and not isinstance(value, bool) and not (count and isinstance(value, int | float))


def _secret_keys(data: Any, found: list[str], path: tuple[str | int, ...] = (), above: str = "") -> None:
    if isinstance(data, list):
        for number, value in enumerate(data):
            if isinstance(value, dict | list):
                _secret_keys(value, found, (*path, number), above)
        return
    for key, value in data.items():
        if len(found) >= MAX_NAMES:
            return
        if is_sensitive_key(key, above):
            if _holds_a_value(value, count="tokens" in key.lower()):
                parts = (f"[{part}]" if isinstance(part, int) else f".{_name(part)}" for part in (*path, key))
                found.append("".join(parts).removeprefix("."))
        elif isinstance(value, dict | list):
            _secret_keys(value, found, (*path, key), names_above(key, above))


def _check_config_file(args: dict[str, Any]) -> dict[str, Any]:
    path = _readable_file(args["path"], _CONFIG, ".json files, except secrets.json")
    repeated: dict[str, None] = {}  # in order, each name once

    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in items:
            if key in out and len(repeated) < MAX_NAMES:
                repeated[key] = None
            out[key] = value
        return out

    issues: list[str] = []
    secrets: list[str] = []
    try:
        data = json.loads(_read_bytes(path).decode("utf-8"), object_pairs_hook=pairs)
        if isinstance(data, dict):
            engine = data["database"].get("engine") if isinstance(data.get("database"), dict) else None
            issues = value_issues(data, engine=str(engine).strip().lower() if engine else None)
            _secret_keys(data, secrets)
        else:
            issues = ["The file must hold a JSON object"]
    except UnicodeDecodeError:
        issues = ["The file is not UTF-8 text"]
    except json.JSONDecodeError as exc:  # its message holds a position, but nothing from the file
        issues = [f"The file is not valid JSON: {exc}"]
    except ValueError:
        issues = ["The file holds a number that is too long"]
    except RecursionError:
        issues = ["The file is nested too deeply"]
    issues += [f"The key {_name(key)!r} is there more than once in one object; the last one counts" for key in repeated]
    return {
        "path": str(path),
        "ok": not issues,
        "issues": _shorten([redact_text(issue) for issue in issues]),
        "settings_with_a_secret": _shorten(secrets),
    }


# --------------------------------------------------------------------------- log search

# Colours, control characters and invisible ones: they could split the name of a secret.
_CONTROL = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f\xad\u200b-\u200f\u2060\ufeff]")
_KEY_MARK = re.compile(r"-----(BEGIN|END) [A-Z0-9 ]{0,40}PRIVATE KEY")
MAX_KEY = 64 * 1024  # longer than any private key


def _log_text(path: Path) -> tuple[str, int, bool]:
    """The end of a log, where the part to search begins, and whether that is the whole file.

    What comes before the part to search only shows whether a private key began there.
    """
    size = path.stat().st_size
    start = max(0, size - MAX_LOG_BYTES)
    before = min(start, MAX_KEY)
    with path.open("rb") as f:
        f.seek(start - before)
        data = f.read(before + size - start)
    if b"\x00" in data:
        raise LocalFileError(f"{path.name} is not a UTF-8 text file.")
    first, rest = (_CONTROL.sub("", part.decode("utf-8", "replace")) for part in (data[:before], data[before:]))
    begin = rest.find("\n") + 1 if start else 0  # a line that started earlier is left out
    return first + rest, len(first) + begin, start == 0


def _private_keys(text: str) -> list[tuple[int, int]]:
    found: list[tuple[int, int]] = []
    begin = None
    for mark in _KEY_MARK.finditer(text):
        if begin is not None and mark.start() - begin > MAX_KEY:
            found.append((begin, begin + MAX_KEY))
            begin = None
        if mark.group(1) == "BEGIN":
            begin = mark.start() if begin is None else begin
        elif begin is not None:
            found.append((begin, mark.end()))
            begin = None
    return found if begin is None else [*found, (begin, begin + MAX_KEY)]


def _search_log_file(args: dict[str, Any]) -> dict[str, Any]:
    path = _readable_file(args["path"], _LOG, "log files (.log, .out, .err, .jsonl)")
    wanted, limit = _lower(args["text"]), args.get("limit") or 50
    if _CONTROL.search(wanted) or "\n" in wanted:
        raise ValidationError("text must be a part of one line, without control characters")
    text, begin, complete = _log_text(path)
    keys, lowered = _private_keys(text), _lower(text)
    number = text.count("\n") + 1
    matches: list[dict[str, Any]] = []
    deadline = time.monotonic() + MAX_SEARCH_SECONDS
    stopped, end = False, len(text)
    # From the end, because the last lines matter most.
    while len(matches) < limit and (at := lowered.rfind(wanted, begin, end)) >= 0:
        if time.monotonic() > deadline:
            stopped = True
            break
        start = text.rfind("\n", 0, at) + 1
        number -= text.count("\n", start, end)
        stop = text.find("\n", at)
        stop = len(text) if stop < 0 else stop
        end = start
        while keys and keys[-1][0] > stop:
            keys.pop()
        if keys and keys[-1][1] >= start:
            continue
        # Search what is left after masking. Otherwise a search could find out a secret piece by piece.
        line = redact_text(_first_part(text[start:stop]))
        found = _lower(line).find(wanted)
        if found >= 0:
            cut = max(0, found - MAX_TEXT // 2) if len(line) > MAX_TEXT else 0
            matches.append({**({"line": number} if complete else {}), "text": line[cut : cut + MAX_TEXT].rstrip()})
    return {
        "path": str(path),
        "matches": matches[::-1],
        "earlier_lines_not_searched": stopped or len(matches) == limit or not complete,
    }


def _lower(text: str) -> str:
    return text.replace("\u0130", "I").lower()  # the only character that gets longer in lower case


def _first_part(line: str, limit: int = MAX_LINE) -> str:
    """The first ``limit`` characters, but no half word: it could be half an address with a password."""
    if len(line) <= limit:
        return line
    line = line[:limit]
    whole, space, _half = line.rpartition(" ")
    if space:
        return whole
    address = line.find("://")
    return line if address < 0 else line[: address + len("://")]


# ---------------------------------------------------------------------------


def _first_parts(value: Any) -> Any:
    if isinstance(value, dict):
        return {_first_part(k): _first_parts(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_first_parts(v) for v in value]
    return _first_part(value) if isinstance(value, str) else value


def _shorten(value: Any, limit: int = MAX_TEXT) -> Any:
    if isinstance(value, dict):
        return {k[:limit]: _shorten(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [_shorten(v, limit) for v in value]
    return f"{value[:limit]}..." if isinstance(value, str) and len(value) > limit else value


def _shown(value: Any) -> Any:
    """Without secrets, and with short texts. The first cut only keeps the masking fast."""
    return _shorten(redact_all(_first_parts(value)))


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
