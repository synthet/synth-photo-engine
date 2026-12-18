"""/favicon.ico serves the ICO (hand-tuned 16 px frame) and /favicon.png the PNG, each falling back to the other.

webui.py imports Gradio at module level, so the helper is extracted with ast instead of importing
the module; the test then runs in any environment.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path

WEBUI = Path(__file__).resolve().parents[1] / "webui.py"


def _favicon_file_fn():
    tree = ast.parse(WEBUI.read_text(encoding="utf-8"))
    node = next(
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "_favicon_file"
    )
    namespace: dict = {"os": os}
    exec(
        compile(ast.Module(body=[node], type_ignores=[]), str(WEBUI), "exec"), namespace
    )  # noqa: S102
    return namespace["_favicon_file"]


def _static(tmp_path, *names):
    for name in names:
        (tmp_path / name).write_bytes(b"x")
    return str(tmp_path)


def test_ico_route_prefers_the_ico(tmp_path):
    found = _favicon_file_fn()(
        _static(tmp_path, "favicon.ico", "favicon.png"), "favicon.ico"
    )
    assert found == (str(tmp_path / "favicon.ico"), "image/x-icon")


def test_png_route_prefers_the_png(tmp_path):
    found = _favicon_file_fn()(
        _static(tmp_path, "favicon.ico", "favicon.png"), "favicon.png"
    )
    assert found == (str(tmp_path / "favicon.png"), "image/png")


def test_each_route_falls_back_to_the_other_format(tmp_path):
    fn = _favicon_file_fn()
    assert fn(_static(tmp_path, "favicon.png"), "favicon.ico") == (
        str(tmp_path / "favicon.png"),
        "image/png",
    )
    (tmp_path / "favicon.png").unlink()
    (tmp_path / "favicon.ico").write_bytes(b"x")
    assert fn(str(tmp_path), "favicon.png") == (
        str(tmp_path / "favicon.ico"),
        "image/x-icon",
    )


def test_missing_files_return_none(tmp_path):
    assert _favicon_file_fn()(str(tmp_path), "favicon.ico") is None


def test_pages_link_the_ico():
    root = WEBUI.parent
    for page in ("frontend/index.html", "static/app/index.html"):
        html = (root / page).read_text(encoding="utf-8")
        assert 'rel="icon" href="/favicon.ico' in html
        assert "favicon.png" not in html
