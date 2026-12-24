#!/usr/bin/env python3
"""Sync assistant trees from `.cursor/` to `.claude/` and `.agents/rules/`.

image-scoring-pipeline uses **`.cursor/` as canonical** (default direction: cursor-to-claude).
synthet-code-framework uses `.claude/` as canonical (direction: claude-to-cursor).

Mappings (cursor-to-claude):
  .cursor/commands/*.md        -> .claude/commands/*.md       (verbatim)
  .cursor/skills/<n>/**        -> .claude/skills/<n>/**       (verbatim, whole dir)
  .cursor/agents/*.md          -> .claude/agents/*.md         (verbatim)
  .cursor/rules/<n>.mdc        -> .claude/rules/<n>.md        (frontmatter translated)
  .cursor/rules/<n>.mdc        -> .agents/rules/<n>.md        (Antigravity frontmatter)

Rule frontmatter is translated for `.claude/rules/`, because Claude Code ignores Cursor's
keys and would load every mirrored rule on every turn:
  alwaysApply: true            -> always-on (no ``paths``)
  globs: "a,b"                 -> ``paths:`` list (loaded when matching files are read)
  alwaysApply: false, no globs -> not mirrored; intent-only rules are served per
                                  request by the Jev harness UserPromptSubmit hook
                                  (scripts/agent_harness), not loaded every turn.
Rules in CURSOR_ONLY_RULES are never mirrored to `.claude/rules/`.

For `.agents/rules/` (Antigravity), all `.cursor/rules/*.mdc` rules are mirrored with
explicit ``trigger:`` frontmatter:
  alwaysApply: true            -> ``trigger: always_on``
  globs: "a,b"                 -> ``trigger: glob`` + ``globs: "a,b"``
  alwaysApply: false, no globs -> ``trigger: model_decision``

Rule frontmatter must be one-line ``key: value`` pairs with unquoted keys. A multi-line
value, a YAML list, map, tag or anchor, an ``alwaysApply`` other than true or false, or a
comment after ``globs`` stops the sync and --check with an error that names the file.

Anything else in `.claude/rules/` or `.agents/rules/` (including stale ``*.mdc`` copies)
is removed on sync and reported by --check.

Hand-authored files (mcp.example.json, Cursor-only skills, `.agents/skills/`,
`.agents/agents/`) are left untouched.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Cursor-specific rules (they describe Cursor's own tool calling).
CURSOR_ONLY_RULES = {"mcp-schema-check"}

SUBDIRS = [
    ("commands", "commands", "files"),
    ("skills", "skills", "tree"),
    ("agents", "agents", "files"),
    ("rules", "rules", "rules"),
]


class RuleFormatError(ValueError):
    """A rule's frontmatter uses YAML that this script does not translate."""


def _split_globs(value: str) -> list[str]:
    """Split a Cursor ``globs`` value on commas that are not inside ``{...}``."""
    out: list[str] = []
    depth = 0
    current = ""
    for ch in value:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            out.append(current)
            current = ""
        else:
            current += ch
    out.append(current)
    return [g.strip().strip("\"'") for g in out if g.strip().strip("\"'")]


def _parse_frontmatter(mdc_text: str) -> tuple[dict[str, str], str] | None:
    """Split leading YAML frontmatter into ``(meta, body)``, or ``None`` if absent.

    Raises ``RuleFormatError`` for the forms that the module docstring lists as unsupported.
    """
    if not mdc_text.startswith("---"):
        return None
    end = mdc_text.find("\n---", 3)
    if end == -1:
        return None
    meta: dict[str, str] = {}
    for line in mdc_text[3:end].splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        key, sep, val = line.partition(":")
        key, val = key.strip(), val.strip()
        if (
            not sep
            or line.startswith((" ", "\t", "-", '"', "'"))
            or val.startswith(("|", ">", "[", "{", "!", "&"))
            or (key == "alwaysApply" and val.lower() not in ("", "true", "false"))
            or (key == "globs" and " #" in val)
        ):
            raise RuleFormatError(
                "unsupported frontmatter, write one-line `key: value` pairs without YAML lists, maps or"
                f" comments, and quote a value that starts with a special character: {line.strip()!r}"
            )
        meta[key] = val
    return meta, mdc_text[end + 4 :]


def claude_rule_text(mdc_text: str) -> str | None:
    """Translate a Cursor rule into a Claude Code rule; ``None`` = do not mirror."""
    parsed = _parse_frontmatter(mdc_text)
    if parsed is None:
        return mdc_text
    meta, body = parsed
    always = meta.get("alwaysApply", "").lower() == "true"
    globs = _split_globs(meta.get("globs", "").strip().strip("\"'"))
    header = ["---"]
    if meta.get("description"):
        header.append(f"description: {meta['description']}")
    if always:
        pass
    elif globs:
        header.append("paths:")
        header.extend(f'  - "{g}"' for g in globs)
    else:
        return None
    header.append("---")
    return "\n".join(header) + body


def agents_rule_text(mdc_text: str) -> str:
    """Translate a Cursor rule into an Antigravity ``.agents/rules/*.md`` rule."""
    parsed = _parse_frontmatter(mdc_text)
    if parsed is None:
        return mdc_text
    meta, body = parsed
    always = meta.get("alwaysApply", "").lower() == "true"
    globs = _split_globs(meta.get("globs", "").strip().strip("\"'"))
    if always:
        trigger = "always_on"
    elif globs:
        trigger = "glob"
    else:
        trigger = "model_decision"
    header = ["---", f"trigger: {trigger}"]
    if meta.get("description"):
        header.append(f"description: {meta['description']}")
    if trigger == "glob":
        header.append(f'globs: "{",".join(globs)}"')
    header.append("---")
    return "\n".join(header) + body


def _translate(mdc: Path, translate: Callable[[str], str | None]) -> str | None:
    try:
        return translate(mdc.read_text(encoding="utf-8-sig"))  # a BOM would hide the frontmatter
    except RuleFormatError as exc:
        raise RuleFormatError(f"{mdc.parent.parent.name}/{mdc.parent.name}/{mdc.name}: {exc}") from None


def _expected_claude_rules(src: Path) -> dict[str, str]:
    expected: dict[str, str] = {}
    for mdc in sorted(src.glob("*.mdc")):
        if mdc.stem in CURSOR_ONLY_RULES:
            continue
        text = _translate(mdc, claude_rule_text)
        if text is not None:
            expected[f"{mdc.stem}.md"] = text
    return expected


def _expected_agents_rules(src: Path) -> dict[str, str]:
    expected: dict[str, str] = {}
    for mdc in sorted(src.glob("*.mdc")):
        text = _translate(mdc, agents_rule_text)
        if text is not None:
            expected[f"{mdc.stem}.md"] = text
    return expected


def _sync_rules_dir(
    dst: Path,
    expected: dict[str, str],
    label: str,
    check: bool,
    changes: list[str],
) -> None:
    existing = {p.name for p in dst.iterdir() if p.is_file()} if dst.is_dir() else set()
    if check:
        for name, text in expected.items():
            target = dst / name
            if not target.exists():
                changes.append(f"missing in {label}: rules/{name}")
            elif target.read_text(encoding="utf-8") != text:
                changes.append(f"differs in {label}: rules/{name}")
        for name in sorted(existing - set(expected)):
            changes.append(f"stale in {label}: rules/{name}")
        return
    dst.mkdir(parents=True, exist_ok=True)
    for name in sorted(existing - set(expected)):
        (dst / name).unlink()
    for name, text in expected.items():
        (dst / name).write_text(text, encoding="utf-8")
    print(f"synced rules ({len(expected)} mirrored) -> {label}/rules")


def _reset_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def _copy_tree(src: Path, dst: Path) -> None:
    for child in sorted(src.iterdir()):
        if child.is_dir():
            shutil.copytree(child, dst / child.name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
        else:
            shutil.copy2(child, dst / child.name)


def sync_cursor_to_claude(check: bool = False, root: Path = ROOT) -> int:
    changes: list[str] = []
    src_root = root / ".cursor"
    dst_root = root / ".claude"
    agents_root = root / ".agents"

    # Translate the rules first, so an unsupported rule stops the sync before any file changes.
    rules_src = src_root / "rules"
    claude_rules = _expected_claude_rules(rules_src)
    agents_rules = _expected_agents_rules(rules_src)

    for src_name, dst_name, mode in SUBDIRS:
        src = src_root / src_name
        dst = dst_root / dst_name
        if not src.is_dir():
            continue

        if mode == "rules":
            _sync_rules_dir(dst, claude_rules, ".claude", check, changes)
            _sync_rules_dir(agents_root / "rules", agents_rules, ".agents", check, changes)
            continue

        if check:
            changes.extend(_diff(src, dst, mode, dst_name))
            continue

        _reset_dir(dst)
        if mode == "tree":
            _copy_tree(src, dst)
        else:
            for md in sorted(src.glob("*.md")):
                shutil.copy2(md, dst / md.name)
        print(f"synced {src_name} -> .claude/{dst_name}")

    if check:
        if changes:
            print("OUT OF SYNC (.cursor/ canonical vs .claude/ and .agents/rules/ mirrors):")
            for c in changes:
                print(f"  {c}")
            return 1
        print("assistant trees in sync")
        return 0
    return 0


def sync_claude_to_cursor(check: bool = False) -> int:
    """Framework-original direction: .claude/ -> .cursor/."""
    changes: list[str] = []
    src_root = ROOT / ".claude"
    dst_root = ROOT / ".cursor"

    for src_name, dst_name, mode in SUBDIRS:
        src = src_root / src_name
        dst = dst_root / dst_name
        if not src.is_dir():
            continue

        if mode == "rules":
            if check:
                for md in sorted(src.glob("*.md")):
                    target = dst / f"{md.stem}.mdc"
                    if not target.exists():
                        changes.append(f"missing in .cursor: rules/{target.name}")
                    elif target.read_text(encoding="utf-8") != md.read_text(encoding="utf-8"):
                        changes.append(f"differs: rules/{target.name}")
                continue
            dst.mkdir(parents=True, exist_ok=True)
            for md in sorted(src.glob("*.md")):
                (dst / f"{md.stem}.mdc").write_text(
                    md.read_text(encoding="utf-8"), encoding="utf-8"
                )
            print("synced rules -> .cursor/rules")
            continue

        if check:
            changes.extend(_diff(src, dst, mode, dst_name, rules_ext=".mdc"))
            continue

        _reset_dir(dst)
        if mode == "tree":
            _copy_tree(src, dst)
        else:
            for md in sorted(src.glob("*.md")):
                shutil.copy2(md, dst / md.name)
        print(f"synced {src_name} -> .cursor/{dst_name}")

    if check:
        if changes:
            print("OUT OF SYNC:")
            for c in changes:
                print(f"  {c}")
            return 1
        print("in sync")
    return 0


def _expected_name(p: Path, mode: str, rules_ext: str = ".md") -> str:
    if mode == "rules":
        return f"{p.stem}{rules_ext}"
    return p.name


def _diff(src: Path, dst: Path, mode: str, dst_label: str, rules_ext: str = ".md") -> list[str]:
    out: list[str] = []
    if mode == "tree":
        src_names = {c.name for c in src.iterdir()}
        dst_names = {c.name for c in dst.iterdir()} if dst.is_dir() else set()
        for name in sorted(src_names - dst_names):
            out.append(f"missing in mirror: {dst_label}/{name}")
        for name in sorted(dst_names - src_names):
            out.append(f"stale in mirror: {dst_label}/{name}")
        for name in sorted(src_names & dst_names):
            s = src / name
            d = dst / name
            if s.is_dir() and d.is_dir():
                for sub in sorted(s.rglob("*")):
                    if sub.is_file() and "__pycache__" not in sub.parts and sub.suffix not in {".pyc", ".pyo"}:
                        rel = sub.relative_to(s)
                        mirror = d / rel
                        if not mirror.exists():
                            out.append(f"missing in mirror: {dst_label}/{name}/{rel}")
                        elif mirror.read_text(encoding="utf-8") != sub.read_text(encoding="utf-8"):
                            out.append(f"differs: {dst_label}/{name}/{rel}")
        return out
    pat = "*.md"
    for f in sorted(src.glob(pat)):
        target = dst / _expected_name(f, mode, rules_ext)
        if not target.exists():
            out.append(f"missing in mirror: {dst_label}/{target.name}")
        elif target.read_text(encoding="utf-8") != f.read_text(encoding="utf-8"):
            out.append(f"differs: {dst_label}/{target.name}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Sync .cursor/ assistant trees to .claude/ and .agents/rules/")
    ap.add_argument(
        "--direction",
        choices=("cursor-to-claude", "claude-to-cursor"),
        default="cursor-to-claude",
        help="Sync direction (default: cursor-to-claude for this repo)",
    )
    ap.add_argument("--check", action="store_true", help="Report drift without writing (CI gate)")
    args = ap.parse_args()

    if args.direction == "cursor-to-claude":
        try:
            return sync_cursor_to_claude(check=args.check)
        except RuleFormatError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    return sync_claude_to_cursor(check=args.check)


if __name__ == "__main__":
    raise SystemExit(main())
