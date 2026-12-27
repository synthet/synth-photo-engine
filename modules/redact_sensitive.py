"""Shared JSON redaction for debug bundles, MCP get_config, and support exports."""

from __future__ import annotations

import re
from typing import Any

REDACTED = "<redacted>"

# Names of settings and values that hold a secret; the same list for keys and for text.
_NAMES = (
    r"(?:pass(?:word|wd|phrase|code)|(?<![a-z])pass(?![a-z])|pwd|secret|token|credential|authorization|cookie"
    r"|session[\W_]?id|api[\W_]{0,8}key|private[\W_]{0,3}key)"
)
_NAME = re.compile(_NAMES, re.IGNORECASE)
# A name and what separates it from its value. "tokens: 512" is a count.
_NAMED = re.compile(
    rf"""(?!tokens["']?\s{{0,9}}[:=]\s{{0,9}}\d+(?!\w)){_NAMES}"""
    r"""(?:(?:[^:=>]{0,40}|[^\s:=>]{0,40}\s*)[:=>]|[\w-]{0,40}["']\s{0,9},)""",
    re.IGNORECASE,
)
_OPTION = re.compile(r"--[\w-]+")
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY")
_SCHEME = re.compile(r"\b((?:bearer|basic|digest|negotiate)\s+)[\w.~+/=-]{8,}", re.IGNORECASE)
_WORD_WITH_ADDRESS = re.compile(r"\S+")
# Keys that are known by their shape. Each part takes all it can get, so that a long line stays fast.
_SHAPE = re.compile(
    r"\b(?:(?:sk-|AIza|gh[pousr]_|github_pat_|glpat-|AKIA|xox[a-z]-|eyJ)[\w.-]{16,}|hf_[A-Za-z0-9]{20,})"
)


def is_sensitive_key(key: Any) -> bool:
    return bool(_NAME.search(str(key)))


def redact_text(text: str) -> str:
    """Mask passwords, keys and tokens in one line of free text.

    After the name of a secret, everything is masked: where its value ends can't be told for every kind of log. A
    secret without a name or a known shape stays.
    """
    ends = [m.end() for m in (_NAMED.search(text), _PRIVATE_KEY.search(text)) if m]
    options = (m for m in _OPTION.finditer(text) if text[m.end() : m.end() + 1].isspace())
    ends += [next((m.end() for m in options if is_sensitive_key(m.group())), len(text))]
    end = min(ends)
    hidden = REDACTED if text[end:].strip() else ""
    text = _WORD_WITH_ADDRESS.sub(_without_userinfo, text[:end])
    text = _SCHEME.sub(rf"\1{REDACTED}", text)
    return _SHAPE.sub(REDACTED, text) + hidden


def _without_userinfo(match: re.Match[str]) -> str:
    scheme, separator, rest = match.group().partition("://")
    return f"{scheme}://{REDACTED}@{rest.rpartition('@')[2]}" if separator and "@" in rest else match.group()


def redact_all(obj: Any) -> Any:
    """``redact_json_obj``, and ``redact_text`` for every other text, names included."""
    if isinstance(obj, dict):
        return {redact_text(str(k)): REDACTED if is_sensitive_key(k) else redact_all(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_all(v) for v in obj]
    return redact_text(obj) if isinstance(obj, str) else obj


def redact_json_obj(obj: Any) -> Any:
    """Deep-walk JSON-like structures; replace sensitive key values with <redacted>."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if is_sensitive_key(k):
                out[k] = REDACTED
            else:
                out[k] = redact_json_obj(v)
        return out
    if isinstance(obj, list):
        return [redact_json_obj(x) for x in obj]
    return obj
