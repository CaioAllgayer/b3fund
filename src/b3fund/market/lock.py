"""Simple exclusive file lock for market update (single-host)."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path


class UpdateLockError(RuntimeError):
    """Raised when another market update is already running."""


class UpdateLock:
    """
    Create-exclusive lock file with PID.

    Not distributed; enough to prevent concurrent local CLI runs.
    """

    def __init__(self, lock_path: Path) -> None:
        self.lock_path = Path(lock_path)
        self._fd: int | None = None

    def __enter__(self) -> UpdateLock:
        self.acquire()
        return self

    def __exit__(self, *args: object) -> None:
        self.release()

    def acquire(self) -> None:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        if self.lock_path.exists():
            self._handle_stale()
        try:
            self._fd = os.open(
                str(self.lock_path),
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            )
            os.write(self._fd, f"{os.getpid()}\n".encode())
        except FileExistsError as exc:
            raise UpdateLockError(
                f"Another market update appears to be running (lock: {self.lock_path}). "
                "If this is stale, delete the lock file and retry."
            ) from exc

    def release(self) -> None:
        if self._fd is not None:
            with contextlib.suppress(OSError):
                os.close(self._fd)
            self._fd = None
        with contextlib.suppress(OSError):
            if self.lock_path.exists():
                self.lock_path.unlink()

    def _handle_stale(self) -> None:
        try:
            pid_txt = self.lock_path.read_text(encoding="utf-8").strip()
            pid = int(pid_txt)
        except (OSError, ValueError):
            self.lock_path.unlink(missing_ok=True)
            return
        if not _pid_alive(pid):
            self.lock_path.unlink(missing_ok=True)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # process exists but we cannot signal it
        return True
    except OSError:
        return False
    return True
