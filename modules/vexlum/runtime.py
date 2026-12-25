"""How this vexlum process runs: from the repository, or standalone without the backend."""

from __future__ import annotations

import os


def is_standalone() -> bool:
    """True when vexlum must not rely on repository files, the backend modules or their config."""
    return (os.environ.get("VEXLUM_STANDALONE") or "").strip().lower() in ("1", "true", "yes")
