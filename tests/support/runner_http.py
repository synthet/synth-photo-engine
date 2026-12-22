"""``TestClient`` for ``GpuRunnerClient``, which sends an ``httpx.Timeout`` with every request."""

from __future__ import annotations

import httpx
from fastapi.testclient import TestClient


class RunnerTestClient(TestClient):
    """Hand the same four limits over as a tuple, which httpx and httpx2 both accept.

    Starlette builds ``TestClient`` on httpx2 when it is installed, and httpx2 rejects ``httpx`` objects.
    The app itself always talks to a runner through a real ``httpx.Client``.
    """

    def request(self, method, url, **kwargs):
        timeout = kwargs.get("timeout")
        if isinstance(timeout, httpx.Timeout):
            kwargs["timeout"] = (timeout.connect, timeout.read, timeout.write, timeout.pool)
        return super().request(method, url, **kwargs)
