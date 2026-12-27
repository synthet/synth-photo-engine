"""Entry point of the installed package (packaging/synth-photo-engine-mcp), which never has the repository."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    os.environ["VEXLUM_STANDALONE"] = "1"
    from modules.vexlum.cli import main as cli_main

    return cli_main(argv, prog=Path(sys.argv[0]).stem)  # the package has two command names
