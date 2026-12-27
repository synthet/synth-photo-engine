"""
One writer at a time per file, across threads, processes and the containers that share this checkout.

exiftool replaces a photo by unlinking the original and renaming its temporary file, so two of them
on one photo can lose it. The lock can't be on the photo itself: after the rename, a waiting writer
would hold a lock on the replaced file.
"""

import errno
import hashlib
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager

from modules.config import BASE_DIR

if os.name == "nt":
    import msvcrt
else:
    import fcntl

# In the checkout, because each container has its own /tmp. The lock files are empty and are never
# deleted: another process could be waiting on one. Two photos can share a file; they then take turns.
LOCK_DIR = BASE_DIR / ".write-locks"
LOCK_FILES = 256
POLL_SECONDS = 0.05


class WriteTargetMissingError(RuntimeError):
    """The file that was being written is gone. The step that wrote it must report the photo as failed."""


def _lock_path(target: str) -> str:
    # The photo drive ignores case, also where Linux sees it through a mount.
    key = os.path.realpath(target).casefold()
    digest = hashlib.sha256(key.encode("utf-8", "surrogatepass")).digest()
    return str(LOCK_DIR / f"{int.from_bytes(digest[:4], 'big') % LOCK_FILES:03d}.lock")


def _try_lock(fd: int) -> bool:
    try:
        if os.name == "nt":
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # not lockf, which ignores other threads
    except OSError as e:
        if e.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return False
        raise
    return True


@contextmanager
def file_write_lock(target: str, timeout: float) -> Iterator[int]:
    """
    Hold the write lock of ``target``. Raises TimeoutError if it isn't free within ``timeout`` seconds.

    Yields the descriptor of the lock file. On Linux a child process that inherits it keeps the lock
    until it ends, even if this process dies first.
    """
    LOCK_DIR.mkdir(exist_ok=True)
    fd = os.open(_lock_path(target), os.O_CREAT | os.O_RDWR, 0o666)
    locked = False
    try:
        deadline = time.monotonic() + timeout
        while not (locked := _try_lock(fd)):
            if time.monotonic() >= deadline:
                raise TimeoutError(f"another write to {target} did not end within {timeout:g} s")
            time.sleep(POLL_SECONDS)
        yield fd
    finally:
        if locked and os.name == "nt":
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        os.close(fd)  # no LOCK_UN: it would also release the lock of a child that still runs
