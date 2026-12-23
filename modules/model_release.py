"""Release a phase's models when the phase ends, so phases do not stack up in GPU memory (af-vgjkd)."""

from __future__ import annotations

import gc
import logging
import sys
import threading
import traceback
from collections.abc import Callable
from contextlib import contextmanager, nullcontext

logger = logging.getLogger(__name__)


class ModelLease:
    """Counts the users of a runner's models and drops the models once nobody needs them.

    A batch asks for a release when it ends. A single-image request may be using the same
    models on another thread, so the drop then waits for the last user to finish.
    """

    def __init__(self, drop: Callable[[], None]) -> None:
        self._drop = drop
        self._lock = threading.Lock()
        self._users = 0
        self._release_pending = False

    @contextmanager
    def use(self, *, release_after: bool = False):
        with self._lock:
            self._users += 1
        try:
            yield
        finally:
            dropped = False
            with self._lock:
                self._users -= 1
                self._release_pending = self._release_pending or release_after
                if self._release_pending and self._users == 0:
                    self._release_pending = False
                    dropped = True
                    try:
                        self._drop()
                    except Exception:  # noqa: BLE001 - must not change the outcome of the work
                        logger.exception("Dropping models failed")
            if dropped and not release_after:
                free_gpu_memory("a single-image request")

    def release(self) -> None:
        """Drop the models now, or as soon as the last current user finishes."""
        with self._lock:
            if self._users:
                self._release_pending = True
            else:
                self._drop()


def free_gpu_memory(after: str) -> None:
    """Return unused GPU memory to the device. Never imports torch or starts CUDA."""
    try:
        gc.collect()
        torch = sys.modules.get("torch")
        if torch is None or not torch.cuda.is_initialized():
            return
        before = torch.cuda.memory_reserved()
        torch.cuda.empty_cache()
        logger.info(
            "GPU memory after %s: reserved %d -> %d MB, still allocated %d MB",
            after, before >> 20, torch.cuda.memory_reserved() >> 20, torch.cuda.memory_allocated() >> 20,
        )
    except Exception:  # noqa: BLE001 - best-effort
        logger.warning("Freeing GPU memory after %s failed", after, exc_info=True)


def _release_embedded_models() -> None:
    client = sys.modules.get("modules.remote_gpu.client")
    if client is None:
        return
    try:
        client.release_embedded_models()
    except Exception:  # noqa: BLE001 - best-effort
        logger.warning("Dropping the embedded GPU fallback's models failed", exc_info=True)


@contextmanager
def release_models_after(runner):
    """Run one batch of ``runner``, then drop the models it loaded.

    Runners that keep models between batches expose them through a ``model_lease``.
    """
    lease = getattr(runner, "model_lease", None)
    hold = lease.use(release_after=True) if isinstance(lease, ModelLease) else nullcontext()
    try:
        with hold:
            yield
    except BaseException as exc:
        # The frames of a failed batch would otherwise keep its models alive.
        traceback.clear_frames(exc.__traceback__)
        raise
    finally:
        _release_embedded_models()
        free_gpu_memory(type(runner).__name__)
