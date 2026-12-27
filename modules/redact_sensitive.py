"""Shared JSON redaction for debug bundles, MCP get_config, and support exports."""

from __future__ import annotations

import re
from typing import Any

REDACTED = "<redacted>"

# Names of settings and values that hold a secret; the same list for keys and for text.
_NAMES = (
    r"(?:pass(?:word|wd|phrase|code)|(?<![a-z])pass(?![a-z])|pwd|secret|token|credential|authorization|cookie"
    r"|session[\W_]?id|api[\W_]{0,8}key(?!word|board|point|frame)|(?:private|access)[\W_]{0,3}key"
    r"|(?<![a-z])o?auth(?![a-z])"
    # Parts of longer names: dbPass, DBPass, dbPASS, authKey
    r"|(?-i:(?<=[A-Za-z0-9])(?:Pass|Auth)(?![a-z])|(?<=[a-z0-9])(?:PASS|AUTH)(?![A-Za-z])|(?<![a-z])[Aa]uth(?=[A-Z])))"
)
_NAME = re.compile(_NAMES, re.IGNORECASE)
# A name and the first thing after it that separates it from its value. "tokens: 512" is a count.
_NAMED = re.compile(
    rf"""(?!tokens["']?\s{{0,9}}[:=]\s{{0,9}}\d+(?!\w)){_NAMES}"""
    r"""(?:[^:=>]{0,40}?|[^\s:=>]{0,40}\s*)(?:[:=>]|%(?:25){0,3}3[ad]|["']\s{0,9},)""",
    re.IGNORECASE,
)
# After "api", every "key" is one: {"api": {"url": ..., "key": ...}}
_API = re.compile(r"(?<![a-z])api", re.IGNORECASE)
_KEY = re.compile(r"""(?<![a-z])keys?[\\"']{0,4}\s{0,9}(?:[:=>,]|%(?:25){0,3}3[ad])""", re.IGNORECASE)
_KEY_AT_END = re.compile(r"(?<![a-z])keys?\Z", re.IGNORECASE)
_OPTION = re.compile(r"--[\w-]+")
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY")
_SCHEME = re.compile(r"\b((?:bearer|basic|digest|negotiate)\s+)[\w.~+/=-]{8,}", re.IGNORECASE)
_WORD_WITH_ADDRESS = re.compile(r"\S+")
_LAST_WORD = re.compile(r"(?<!\S)\S+\Z")
# Keys that are known by their shape. Each part takes all it can get, so that a long line stays fast.
_SHAPE = re.compile(
    r"\b(?:(?:sk-|AIza|gh[pousr]_|github_pat_|glpat-|AKIA|xox[a-z]-|eyJ)[\w.-]{16,}|hf_[A-Za-z0-9]{20,})"
)


def is_sensitive_key(key: Any, above: str = "") -> bool:
    """Whether a setting holds a secret, by its name or together with the names ``above`` it (see ``names_above``)."""
    key = str(key)
    if _NAME.search(key):
        return True
    # Only "key" and "id" get their meaning from the names above. Without the prefix of an XML name.
    local = key.rpartition(":")[2][-40:].lower()
    if not above or not ("key" in local or "id" in local):
        return False
    return bool(_NAME.search(f"{above}.{local}") or (_KEY_AT_END.search(local) and _API.search(above)))


def names_above(key: Any, above: str = "") -> str:
    """What to pass as ``above`` for the settings in ``key``: its name, and "api" if that is anywhere above."""
    return ("api " if _API.search(above) else "") + str(key)[-40:]


def redact_text(text: str) -> str:
    """Mask passwords, keys and tokens in one line of free text.

    After the name of a secret, everything is masked: where its value ends can't be told for every kind of log. A
    secret without a name or a known shape stays.
    """
    options = (m for m in _OPTION.finditer(text) if text[m.end() : m.end() + 1].isspace())
    api = _API.search(text)
    names = [
        _NAMED.search(text),
        _PRIVATE_KEY.search(text),
        next((m for m in options if is_sensitive_key(m.group())), None),
        _KEY.search(text, api.end()) if api else None,
    ]
    end = min((_end_of_visible(text, m) for m in names if m), default=len(text))
    hidden = REDACTED if text[end:].strip() else ""
    text = _WORD_WITH_ADDRESS.sub(_without_userinfo, text[:end])
    text = _SCHEME.sub(rf"\1{REDACTED}", text)
    return _SHAPE.sub(REDACTED, text) + hidden


def _end_of_visible(text: str, name: re.Match[str]) -> int:
    """After the name of a secret, or before a password in an address that holds such a name itself."""
    before = _LAST_WORD.search(text[: name.start()])
    address = before.group().find("://") if before else -1
    if address >= 0 and "@" in _WORD_WITH_ADDRESS.match(text, name.start()).group():
        return before.start() + address + len("://")
    return name.end()


def _without_userinfo(match: re.Match[str]) -> str:
    scheme, separator, rest = match.group().partition("://")
    return f"{scheme}://{REDACTED}@{rest.rpartition('@')[2]}" if separator and "@" in rest else match.group()


def redact_all(obj: Any, above: str = "") -> Any:
    """``redact_json_obj``, and ``redact_text`` for every other text, names included."""
    if isinstance(obj, dict):
        return {
            redact_text(str(k)): REDACTED if is_sensitive_key(k, above) else redact_all(v, names_above(k, above))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [redact_all(v, above) for v in obj]
    return redact_text(obj) if isinstance(obj, str) else obj


def redact_json_obj(obj: Any, above: str = "") -> Any:
    """Deep-walk JSON-like structures; replace sensitive key values with <redacted>."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if is_sensitive_key(k, above):
                out[k] = REDACTED
            else:
                out[k] = redact_json_obj(v, names_above(k, above))
        return out
    if isinstance(obj, list):
        return [redact_json_obj(x, above) for x in obj]
    return obj
