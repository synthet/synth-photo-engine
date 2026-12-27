"""Actions on files of this machine. They need neither the app nor a database, and never write."""

from __future__ import annotations

from typing import Any

_PATH = "Full path, or relative to the folder the server was started in. It must be in an allowed folder."
_NOTE = (
    "Paths belong to the machine or container that runs the server. VEXLUM_LOCAL_ROOTS sets the allowed folders; "
    "without it, only the folder the server was started in is allowed."
)


def _action(op: str, title: str, description: str, *, path: str, more: dict[str, Any] | None = None,
            required: tuple[str, ...] = (), **search: list[str]) -> dict[str, Any]:
    return {
        "action_id": f"local.{op}",
        "source": "local",
        "title": title,
        "description": description,
        "category": "local",
        **search,
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string", "minLength": 1, "description": f"{path} {_PATH}"}, **(more or {})},
            "required": ["path", *required],
            "additionalProperties": False,
        },
        "tier": "read",
        "native_dry_run": False,
        "executor": {"kind": "local", "op": op},
        "canonical_docs": ["docs/technical/VEXLUM_MCP.md"],
        "legacy_tool_name": None,
        "notes": [_NOTE],
    }


def load_local_actions() -> list[dict[str, Any]]:
    return [
        _action(
            "photo_metadata",
            "Read the metadata of a photo file (EXIF, IPTC, XMP)",
            "Reads the file itself with exiftool, which must be installed. Works without the app and the database.",
            path="The photo.",
            more={
                "tags": {
                    "type": ["array", "null"],
                    "items": {"type": "string"},
                    "description": "Only these tags, such as Model or EXIF:ISO. Default: all.",
                }
            },
            tags=["local", "photo", "file", "exif", "iptc", "metadata", "exiftool", "camera"],
            aliases=["read exif", "photo metadata", "exiftool"],
            intent_examples=["what camera took this file", "read exif of a photo file"],
        ),
        _action(
            "photo_sidecar",
            "Read the XMP sidecar of a photo file",
            "Rating, label, keywords and every other property in the .xmp file beside a photo.",
            path="The photo or its .xmp file.",
            tags=["local", "photo", "file", "xmp", "sidecar", "rating", "keywords"],
            aliases=["read xmp", "photo sidecar", "xmp sidecar"],
            intent_examples=["read the xmp file of a photo", "which rating is in the sidecar"],
        ),
        _action(
            "check_config_file",
            "Check a config.json or environment.json file",
            "Finds broken JSON, repeated keys and wrong values in one file. It names settings that hold a secret and "
            "shows no secret value. Settings from other files or the environment are not taken into account.",
            path="The .json file.",
            tags=["local", "file", "config", "json", "validate", "settings"],
            aliases=["check config file", "validate config file"],
            intent_examples=["is this config.json file valid", "check my environment.json file"],
        ),
        _action(
            "search_log_file",
            "Search a log file for a text",
            "Returns the last lines that hold the text, ignoring case. After the name of a secret, such as password or "
            "token, the rest of a line is masked, and the search doesn't find what is masked. Of a file over 20 MB, only "
            "the end is searched.",
            path="The log file (.log, .out, .err or .jsonl, also with a number after it).",
            more={
                "text": {"type": "string", "minLength": 1, "maxLength": 200, "description": "Plain text, no pattern"},
                "limit": {"type": "integer", "default": 50, "minimum": 1, "maximum": 500},
            },
            required=("text",),
            tags=["local", "file", "log", "search", "grep", "errors"],
            aliases=["search log file", "grep log file"],
            intent_examples=["find a text in a log file", "search a local log for an error"],
        ),
    ]
