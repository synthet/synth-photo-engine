"""Entry point of the installed ``vexlum`` package (packaging/vexlum), which never has the repository."""

from __future__ import annotations

import os


def main(argv: list[str] | None = None) -> int:
    os.environ["VEXLUM_STANDALONE"] = "1"
    from modules.vexlum.cli import main as cli_main

    return cli_main(argv)
