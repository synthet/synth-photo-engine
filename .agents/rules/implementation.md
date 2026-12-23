---
trigger: glob
description: Implementation discipline — match codebase style and minimize diff noise
globs: "**/modules/**,**/tests/**,**/scripts/**,**/migrations/**,webui.py,launch.py"
---

# Implementation

## Style

- **Match** naming, formatting, imports, and abstractions already used in the touched files.
- **Reuse** existing helpers and patterns instead of introducing parallel utilities.

## Changes

- Every line in the diff should **serve the request**; avoid cosmetic reformatting of unrelated code.
- Preserve existing comments unless they are wrong or the behavior changed.

## Quality bar

- Add or update tests when behavior changes in non-trivial ways (follow project conventions in AGENTS.md).
- Handle errors in a way consistent with surrounding code (no silent swallowing unless intentional).
