"""原子写。

写临时文件 -> flush + fsync -> os.replace 原子替换。
读者永远看不到半个文件；崩溃后只会留下一个 .tmp，启动时清理。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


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
