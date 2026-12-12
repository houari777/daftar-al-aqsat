"""Single-instance guard so two app copies never write to one database."""
from pathlib import Path

from PySide6.QtCore import QLockFile


class SingleInstanceLock:
    """Hold an OS file lock for the lifetime of the process.

    ``QLockFile`` detects stale locks left by a crashed process on the same
    machine, so a crash does not permanently block the next launch.
    """

    def __init__(self, data_directory: str | Path):
        directory = Path(data_directory)
        directory.mkdir(parents=True, exist_ok=True)
        self._lock = QLockFile(str(directory / ".daftar-al-aqsat.lock"))
        self._acquired = False

    def acquire(self) -> bool:
        self._acquired = bool(self._lock.tryLock(100))
        return self._acquired

    def release(self) -> None:
        if self._acquired:
            self._lock.unlock()
            self._acquired = False
