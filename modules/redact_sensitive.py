"""Shared JSON redaction for debug bundles, MCP get_config, and support exports."""

from __future__ import annotations

import re
from typing import Any

REDACTED = "<redacted>"

# Substrings (case-insensitive) on dict keys → redact values
_REDACT_KEY_SUBSTR = (
    "password",
    "secret",
    "token",
    "authorization",
    "api_key",
    "apikey",
    "private_key",
    "client_secret",
    "refresh_token",
    "access_token",
)


# Names of values in free text: the ones above, but "tokens" is usually a count.
_NAME = r"(?:passw(?:or)?d|passphrase|pwd|secret|token(?!s\b)|authorization|api[_-]?key|private[_-]?key|credential)"
_TEXT_RULES = (
    # name=value, name: value, "name": "value", also with escaped quotes
    (
        re.compile(
            _NAME + r"""([\w-]{0,40}(?:\\?["'])?\s{0,5}[:=]\s{0,5})"""
            r"""(?:\\".*?(?:\\"|$)|\\'.*?(?:\\'|$)|"(?:\\.|[^"\\])*"?|'(?:\\.|[^'\\])*'?"""
            r"""|(?:bearer|basic|digest|token)\s+\S+|\S+)""",
            re.IGNORECASE,
        ),
        None,
    ),
    (re.compile(r"(--[\w-]{0,40}" + _NAME + r"[\w-]{0,40}\s+)\S+", re.IGNORECASE), rf"\1{REDACTED}"),
    (re.compile(r"\b((?:set-)?cookie\s*[:=]\s*).*", re.IGNORECASE), rf"\1{REDACTED}"),
    (re.compile(r"\b((?:bearer|basic)\s+)[\w.~+/=-]{8,}", re.IGNORECASE), rf"\1{REDACTED}"),
    (re.compile(r"""(://)[^\s/?#"'<>]*@"""), rf"\1{REDACTED}@"),
    (re.compile(r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----.*", re.DOTALL), REDACTED),
    # Keys that are known by their shape
    (
        re.compile(
            r"\b(?:sk-[\w-]{16,}|AIza[\w-]{30,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|hf_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}"
            r"|xox[a-z]-[\w-]{10,}|eyJ[\w-]{10,4000}\.[\w-]{10,4000}(?:\.[\w-]{0,4000})?)"
        ),
        REDACTED,
    ),
)


def is_sensitive_key(key: Any) -> bool:
    name = str(key).lower()
    return any(s in name for s in _REDACT_KEY_SUBSTR)


def redact_text(text: str) -> str:
    """Mask passwords, keys and tokens in one line of free text. It masks too much rather than too little."""
    for pattern, replacement in _TEXT_RULES:
        if replacement is None:
            text = pattern.sub(_keep_name, text)
        else:
            text = pattern.sub(replacement, text)
    return text


def _keep_name(match: re.Match[str]) -> str:
    return match.group(0)[: match.end(1) - match.start()] + REDACTED


def redact_all(obj: Any) -> Any:
    """``redact_json_obj``, and ``redact_text`` for every other text."""
    if isinstance(obj, dict):
        return {k: REDACTED if is_sensitive_key(k) else redact_all(v) for k, v in obj.items()}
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
