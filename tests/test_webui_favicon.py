"""/favicon.ico serves the ICO (hand-tuned 16 px frame) and /favicon.png the PNG, each falling back to the other.

webui.py imports Gradio at module level, so the helper is extracted with ast instead of importing
the module; the test then runs in any environment.
"""

from __future__ import annotations

import ast
import asyncio
import os
from pathlib import Path

import pytest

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


def _favicon_routes(static_dir):
    """Run webui.py's own favicon route code against a stub app; return {path: handler}.

    The handlers are nested in the module's startup code, so they are found by their
    ``@app.get("/favicon...")`` decorator. A handler returns (file, media type).
    """
    tree = ast.parse(WEBUI.read_text(encoding="utf-8"))

    def is_favicon_route(node):
        return any(
            isinstance(d, ast.Call)
            and d.args
            and isinstance(d.args[0], ast.Constant)
            and str(d.args[0].value).startswith("/favicon")
            for d in node.decorator_list
        )

    nodes = [
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        and (n.name in ("_favicon_file", "_favicon_response") or is_favicon_route(n))
    ]
    routes: dict = {}

    class App:
        @staticmethod
        def get(path):
            return lambda fn: routes.setdefault(path, fn)

    class HTTPError(Exception):
        def __init__(self, status_code, detail=""):
            super().__init__(detail)
            self.status_code = status_code

    namespace: dict = {
        "os": os,
        "app": App,
        "_webui_static": static_dir,
        "HTTPException": HTTPError,
        "FileResponse": lambda path, media_type: (path, media_type),
    }
    code = compile(ast.Module(body=nodes, type_ignores=[]), str(WEBUI), "exec")
    exec(code, namespace)  # noqa: S102
    return routes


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


def test_registered_routes_serve_their_own_format(tmp_path):
    routes = _favicon_routes(_static(tmp_path, "favicon.ico", "favicon.png"))
    assert set(routes) == {"/favicon.ico", "/favicon.png"}
    assert asyncio.run(routes["/favicon.ico"]()) == (
        str(tmp_path / "favicon.ico"),
        "image/x-icon",
    )
    assert asyncio.run(routes["/favicon.png"]()) == (
        str(tmp_path / "favicon.png"),
        "image/png",
    )


def test_registered_routes_return_404_without_files(tmp_path):
    for handler in _favicon_routes(str(tmp_path)).values():
        with pytest.raises(Exception) as error:
            asyncio.run(handler())
        assert error.value.status_code == 404


def test_pages_link_the_ico():
    root = WEBUI.parent
    for page in ("frontend/index.html", "static/app/index.html"):
        html = (root / page).read_text(encoding="utf-8")
        assert 'rel="icon" href="/favicon.ico' in html
        assert "favicon.png" not in html
