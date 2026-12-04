"""原子写。

写临时文件 -> flush + fsync -> os.replace 原子替换。
读者永远看不到半个文件；崩溃后只会留下一个 .tmp，启动时清理。
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any


def _replace_with_retry(src: Path, dst: Path, *, attempts: int = 10) -> None:
    """替换目标文件，遇到「被占用」就稍等再试。

    为什么需要重试（Windows 特有）：
        Python 的 open() 默认**不共享 FILE_SHARE_DELETE**，
        所以只要还有一个读者开着旧文件，
        os.replace 就会被系统拒绝（WinError 5 / 拒绝访问）。
        读一下就关，几毫秒的事——这是**瞬时**冲突，不是真失败。
        不重试的表现是：并发写同一个文件时，一半的写直接失败，
        计数会丢、数据会少（实测预算计数器 100 次并发写只落盘 16–50 次）。

    POSIX 上 os.replace 本来就不会因为读锁失败，所以这段是空转。
    """
    delay = 0.002
    last: OSError | None = None
    for _ in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError as e:
            last = e
            time.sleep(delay)
            delay = min(delay * 2, 0.05)
    if last is not None:
        raise last


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """原子写：写临时文件 -> flush + fsync -> os.replace。

    临时文件名必须**每个写者独有**。

    为什么不能是固定名（path.name + ".tmp"）：
        两个并发写者会撞在同一个临时文件上——
        一个 os.replace 之后，另一个 replace 就找不到文件了
        （Windows 上更早一步：文件被占用，直接 PermissionError）。
        实测（预算计数器，100 次并发写）：只有 9–32 次真的落盘，
        其余 50–60 次抛异常——**计数丢了，而超预算了都不知道**。
        这正是「并发写同一个计数文件」这类事要防的：
        锁是**每个实例一把**，两个实例指向同一个文件时彼此不排斥，
        固定临时名就成了那个洞。

        所以临时名带上进程号与随机串：写者之间永不撞名，
        os.replace 各自成功，谁也不覆盖谁。
        （读者看到的仍是完整的旧版本或完整的新版本。）
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(
        f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _replace_with_retry(tmp, path)
    finally:
        # replace 成功时临时文件已经不在了；
        # 失败时别把它留下来占地方（cleanup_tmp 也会兜底）。
        try:
            tmp.unlink()
        except OSError:
            pass


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    # safe_text：落单代理字符会让 encode 抛异常——
    # 一次坏输入不该把整个落盘流程打断。
    from ..util.text import safe_text
    atomic_write_bytes(path, safe_text(text).encode(encoding))


def atomic_write_json(path: Path, obj: Any) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))


def atomic_write_lines(path: Path, lines: list[str]) -> None:
    atomic_write_text(path, "".join(l if l.endswith("\n") else l + "\n" for l in lines))


def cleanup_tmp(root: Path) -> int:
    """清理崩溃遗留的 .tmp 文件。返回清理数量。"""
    n = 0
    for p in Path(root).rglob("*.tmp"):
        try:
            p.unlink()
            n += 1
        except OSError:
            pass
    return n
