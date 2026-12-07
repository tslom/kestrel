"""One backend per data dir: an exclusive flock taken before any background writer starts.

A quit-and-reopen let a new backend start while the old one was still finishing its refresh
threads (uvicorn frees the port before the process exits), and the two collided on app.db's write
lock. The kernel drops the lock when the holder dies. Design: DESIGN.md → `app/instance.py`.
"""

from __future__ import annotations

import fcntl
import os
import time
from pathlib import Path

from .config import DATA_DIR

LOCK_PATH = DATA_DIR / "backend.lock"
WAIT_S = 20.0           # long enough for an exiting backend's last refresh to finish
_held: int | None = None


def holder(path: Path = LOCK_PATH) -> str:
    try:
        return path.read_text().strip() or "unknown"
    except OSError:
        return "unknown"


def acquire(path: Path = LOCK_PATH, wait: float = WAIT_S, poll: float = 0.2) -> bool:
    """Take the lock, waiting up to `wait` for a backend that's on its way out. False if it stays held."""
    global _held
    if _held is not None:
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    deadline = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                os.close(fd)
                return False
            time.sleep(poll)
    os.ftruncate(fd, 0)
    os.write(fd, str(os.getpid()).encode())
    _held = fd
    return True


def release() -> None:
    global _held
    if _held is not None:
        fcntl.flock(_held, fcntl.LOCK_UN)
        os.close(_held)
        _held = None
