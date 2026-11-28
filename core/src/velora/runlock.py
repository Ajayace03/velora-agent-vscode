"""One Velora change at a time per project.

Applying a plan, syncing, updating the docs, verifying and undoing all take a lock in the
project's work folder. A second one (another editor window, an AI agent, a terminal using
the same work folder) is refused with a clear message instead of both colliding. The lock
is an operating-system file lock, so it is released when the process ends, even if it is
killed: a crashed run never leaves the project locked.
"""
from __future__ import annotations

import functools
import os
import time
from contextlib import contextmanager
from pathlib import Path

LOCK_NAME = "velora.lock"
LOCK_WAIT = 5.0      # seconds to wait for the lock before reporting another run
BUSY_MESSAGE = ("Another Velora run is working on this project right now (another window, an AI agent or a "
                "terminal). Wait for it to finish, then try again.")


class ProjectBusy(ValueError):
    """Another run holds the project's lock."""


def _lock(handle) -> None:
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(handle) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


@contextmanager
def project_lock(work_dir: Path):
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    handle = open(work_dir / LOCK_NAME, "a+b")
    deadline = time.monotonic() + LOCK_WAIT
    while True:
        try:
            _lock(handle)
            break
        except OSError:
            # Windows releases a killed process's lock a moment after it exits; wait briefly
            # before deciding that another run really holds the project.
            if time.monotonic() >= deadline:
                handle.close()
                raise ProjectBusy(BUSY_MESSAGE) from None
            time.sleep(0.1)
    try:
        yield
    finally:
        _unlock(handle)
        handle.close()


def locked(work_dir_of):
    """Decorator: run the function holding the lock of the work folder `work_dir_of(*args, **kwargs)` returns."""
    def wrap(func):
        @functools.wraps(func)
        def run(*args, **kwargs):
            with project_lock(work_dir_of(*args, **kwargs)):
                return func(*args, **kwargs)
        return run
    return wrap
