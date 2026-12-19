"""The /app page keeps its styles and polling script when mounted (Gradio 6 ignores both on Blocks)."""
import ast
from pathlib import Path

import pytest

gr = pytest.importorskip("gradio")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from modules.ui import status_gradio  # noqa: E402


def test_mounted_status_page_has_css_and_polling_script():
    demo = status_gradio.build_status_demo(None, None, None, None)
    app = gr.mount_gradio_app(FastAPI(), demo, path="/app", **status_gradio.MOUNT_OPTIONS)

    page = TestClient(app).get("/app/")

    assert page.status_code == 200
    assert "/api/status/data" in page.text
    assert "Lock every Gradio wrapper" in page.text


def test_webui_passes_the_page_options_to_the_mount():
    tree = ast.parse((Path(__file__).resolve().parents[1] / "webui.py").read_text(encoding="utf-8"))
    mounts = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "mount_gradio_app"]

    assert len(mounts) == 1
    assert any(k.arg is None and ast.unparse(k.value) == "status_gradio.MOUNT_OPTIONS" for k in mounts[0].keywords)
