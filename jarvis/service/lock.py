"""One engine service per user: an OS-level lock in JARVIS_HOME.

`service.lock` holds an exclusive lock (msvcrt on Windows, fcntl elsewhere) for as long
as the service runs; the OS drops it if the process dies. `service.json` tells clients
where the service listens ({pid, host, port}); it holds no secret.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import IO, Any

from jarvis.kernel.config import jarvis_home

LOCK_FILE = "service.lock"
INFO_FILE = "service.json"


def _lock(handle: IO[str]) -> bool:
    handle.seek(0)
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(handle: IO[str]) -> None:
    handle.seek(0)
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def service_running(home: Path | None = None) -> bool:
    """True while some process holds the service lock."""
    path = (home or jarvis_home()) / LOCK_FILE
    if not path.exists():
        return False
    with open(path, "a+", encoding="utf-8") as handle:
        if _lock(handle):
            _unlock(handle)
            return False
        return True


def read_service_info(home: Path | None = None) -> dict[str, Any] | None:
    """Where the running service listens, or None if no service holds the lock.

    A `service.json` left behind by a killed service is ignored (the OS released its lock).
    """
    home = home or jarvis_home()
    if not service_running(home):
        return None
    try:
        return json.loads((home / INFO_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class ServiceLock:
    def __init__(self, home: Path | None = None) -> None:
        self.home = home or jarvis_home()
        self._file: IO[str] | None = None

    @property
    def held(self) -> bool:
        return self._file is not None

    def acquire(self, host: str, port: int) -> bool:
        """Take the lock and record where the service listens. False if another instance holds it."""
        self.home.mkdir(parents=True, exist_ok=True)
        handle = open(self.home / LOCK_FILE, "a+", encoding="utf-8")  # noqa: SIM115  (held while running)
        if not _lock(handle):
            handle.close()
            return False
        self._file = handle
        info = {"pid": os.getpid(), "host": host, "port": port}
        (self.home / INFO_FILE).write_text(json.dumps(info), encoding="utf-8")
        return True

    def release(self) -> None:
        if self._file is None:
            return
        try:
            (self.home / INFO_FILE).unlink(missing_ok=True)
            _unlock(self._file)
        finally:
            self._file.close()
            self._file = None

    def __enter__(self) -> ServiceLock:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()
