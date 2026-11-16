"""MD 真相源。

MD 文件是唯一真相源；向量分片只是它的派生索引（4.5.3）。
格式（附录 B）：
    ---
    scope: shared
    owner: null
    created: ...
    updated: ...
    format_version: 2
    ---

    ## 2026-10-12 · 共同约定

    - [约定] 10 月 25 日一起去美术馆，票已买，双方确认

条目类型：约定 / 计划 / 纪念日 / 偏好 / 事件 / 情绪
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from ..infra.atomicio import atomic_write_text
from ..infra.filelock import FileLock
from ..util.text import content_hash
from .scope import scope_dir

FORMAT_VERSION = 2

FACT_TYPES = ("约定", "计划", "纪念日", "偏好", "事件", "情绪")

# 只有这三类可以作为主动消息的素材（附录 B.4）
PROACTIVE_TYPES = frozenset({"约定", "计划", "纪念日"})

_ENTRY_RE = re.compile(r"^- \[(?P<type>[^\]]+)\]\s*(?P<text>.+?)\s*$")
_SECTION_RE = re.compile(r"^##\s*(?P<date>[\d\-]+)\s*(?:·\s*(?P<title>.+))?$")


@dataclass
class MemoryItem:
    """一条记忆的统一视图。

    引擎层不关心它来自 MD 文件、向量分片还是宿主给的数据库——
    换存储实现时，接口不变。这是「可插拔存储」能成立的前提。
    """

    text: str
    fact_type: str
    content_hash: str
    scope: str = "shared"
    file: str = ""
    key: str = ""
    score: float = 0.0
    owner: str | None = None
    metadata: dict = field(default_factory=dict)


@dataclass
class Entry:
    text: str
    fact_type: str
    content_hash: str
    line_start: int
    scope: str = "shared"
    owner: str | None = None
    confirmed_by_both: bool = False

    @property
    def line_text(self) -> str:
        return f"- [{self.fact_type}] {self.text}"


class MemoryStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    # ---------- 路径 ----------
    def scope_path(self, scope: str) -> Path:
        return self.root / scope_dir(scope)

    def lock_path(self, scope: str) -> Path:
        return self.root / ".locks" / f"{scope_dir(scope)}.lock"

    def files(self, scope: str) -> list[Path]:
        d = self.scope_path(scope)
        if not d.exists():
            return []
        return sorted(p for p in d.glob("*.md") if p.is_file())

    def ensure_scope(self, scope: str) -> Path:
        d = self.scope_path(scope)
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ---------- 读取 ----------
    def read_entries(self, path: Path) -> list[Entry]:
        scope = self._scope_of(path)
        owner = None if scope == "shared" else scope[-1]
        entries: list[Entry] = []
        current_type = "事件"
        for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if raw.startswith("---"):
                continue
            m = _ENTRY_RE.match(raw)
            if m:
                text = m.group("text")
                entries.append(Entry(
                    text=text,
                    fact_type=m.group("type"),
                    content_hash=content_hash(text),
                    line_start=lineno,
                    scope=scope,
                    owner=owner,
                ))
        return entries

    def list_scope_entries(self, scope: str) -> list[Entry]:
        """读出某一层的全部条目。

        这是给「可插拔存储」留的口子：引擎层只认这一个方法，
        不再直接摸 files() + read_entries()（那把文件系统结构漏进了引擎）。
        """
        out: list[Entry] = []
        for f in self.files(scope):
            out.extend(self.read_entries(f))
        return out

    def list_scope_items(self, scope: str) -> list[MemoryItem]:
        """某一层的条目视图（带来源文件与稳定 key）。

        key 的格式是 "<相对路径>#<内容哈希>"：
        主动消息用它做去重，同一条记忆不会反复拿来触发。
        """
        out: list[MemoryItem] = []
        for f in self.files(scope):
            rel = f.relative_to(self.root).as_posix()
            for e in self.read_entries(f):
                out.append(MemoryItem(
                    text=e.text, fact_type=e.fact_type,
                    content_hash=e.content_hash, scope=scope, file=rel,
                    key=f"{rel}#{e.content_hash}",
                    owner=None if scope == "shared" else scope[-1],
                ))
        return out

    def all_entries(self, scopes: Iterable[str]) -> list[Entry]:
        out: list[Entry] = []
        for s in scopes:
            for f in self.files(s):
                out.extend(self.read_entries(f))
        return out

    # ---------- 写入 ----------
    def append(self, scope: str, fact_type: str, text: str,
               *, now: datetime | None = None,
               confirmed_by_both: bool = False) -> Entry:
        """在 scope 锁内追加一条记忆。只改 MD，索引由 index 层重算。"""
        now = now or datetime.now(timezone.utc)
        self.ensure_scope(scope)
        name = f"{now.strftime('%Y-%m-%d')}-{fact_type}-{content_hash(text, 6)}.md"
        path = self.scope_path(scope) / name
        owner = None if scope == "shared" else scope[-1]
        entry = Entry(text=text, fact_type=fact_type,
                      content_hash=content_hash(text),
                      line_start=0, scope=scope, owner=owner,
                      confirmed_by_both=confirmed_by_both)
        with FileLock(self.lock_path(scope)):
            if path.exists():
                body = path.read_text(encoding="utf-8")
                if not body.endswith("\n"):
                    body += "\n"
                body += f"{entry.line_text}\n"
                atomic_write_text(path, body)
                entry.line_start = len(body.splitlines())
            else:
                header = (
                    "---\n"
                    f"scope: {scope}\n"
                    f"owner: {owner if owner else 'null'}\n"
                    f"created: {now.isoformat()}\n"
                    f"updated: {now.isoformat()}\n"
                    f"format_version: {FORMAT_VERSION}\n"
                    "---\n\n"
                    f"## {now.strftime('%Y-%m-%d')} · 新记忆\n\n"
                )
                atomic_write_text(path, header + entry.line_text + "\n")
                entry.line_start = len(header.splitlines()) + 1
        return entry

    def remove(self, scope: str, target_hash: str) -> bool:
        """按 content_hash 删除一条记忆。只改 MD。"""
        removed = False
        with FileLock(self.lock_path(scope)):
            for path in self.files(scope):
                lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
                keep: list[str] = []
                for raw in lines:
                    m = _ENTRY_RE.match(raw.rstrip("\n"))
                    if m and content_hash(m.group("text")) == target_hash:
                        removed = True
                        continue
                    keep.append(raw)
                if removed:
                    atomic_write_text(path, "".join(keep))
                    break
        return removed

    # ---------- 内部 ----------
    def _scope_of(self, path: Path) -> str:
        name = path.parent.name
        if name == "shared":
            return "shared"
        if name in ("p_A", "p_B"):
            return name
        raise ValueError(f"无法从目录推断 scope: {path}")
