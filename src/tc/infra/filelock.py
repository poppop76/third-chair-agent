"""跨平台文件锁。

Windows 用 msvcrt.locking，POSIX 用 fcntl.flock。语义：
    - 永远只持有一把锁（按 scope），因此不存在锁顺序问题，也没有死锁；
    - 崩溃时文件句柄随进程退出由操作系统释放，不产生死锁残留；
    - 超时抛 LockTimeout，不无限等待。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import TracebackType

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None  # type: ignore[assignment]
try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]


class LockTimeout(RuntimeError):
    """获取文件锁超时。"""


class FileLock:
    def __init__(self, path: Path, timeout: float = 10.0) -> None:
        self.path = Path(path)
        self.timeout = timeout
        self._fh = None

    def __enter__(self) -> "FileLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "a+b")
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                if os.name == "nt":
                    assert msvcrt is not None
                    self._fh.seek(0)
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    assert fcntl is not None
                    fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.monotonic() > deadline:
                    self._fh.close()
                    self._fh = None
                    raise LockTimeout(f"获取锁超时: {self.path}")
                time.sleep(0.05)

    def __exit__(self, exc_type: type[BaseException] | None,
                 exc: BaseException | None,
                 tb: TracebackType | None) -> None:
        if self._fh is None:
            return
        try:
            if os.name == "nt":
                assert msvcrt is not None
                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                assert fcntl is not None
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        finally:
            self._fh.close()
            self._fh = None
