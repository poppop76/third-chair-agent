# -*- coding: utf-8 -*-
"""观察模式：先不真的发出去，给人看过再放行。

这是什么：
    这个产品有几类**会自己跑出去**的动作——
        - 主动消息（AI 主动找用户说话）
        - 隐蔽提示（写给对方那边 AI 的那一句）
        - 转达（明着送到对方眼前）
    它们全都过得了机器闸门（审稿、隐私、门控），
    但**机器判断不了「现在这样合不合适」**：
        「你最近有点想他多陪陪」写成提示，审稿说没问题，
        可要是发在对方刚吵完架的第二天，那就很糟。

    所以要有观察模式：
        开着的时候，这些动作**照常生成、照常过审稿、照常记录**，
        只是**不真的投递**——它们进「观察箱」，等人看过。
        人说放行才放行，说丢弃就丢弃。

为什么不是「直接不发」：
    直接不发 = 阈值调太高，AI 什么都不说了。
    观察 = 「照常想，只是不动」。
    这样能同时看到「AI 想说什么」和「它为什么没发」，
    调参才有依据。

为什么这不是「让人一直盯着」：
    默认是**关**的。开着是要主动开的（/observe on），
    关着的时候观察箱是空的，行为跟以前一模一样。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ---------- 观察项的类型 ----------
KIND_PROACTIVE = "proactive"   # 主动消息
KIND_HINT = "hint"             # 隐蔽提示
KIND_RELAY = "relay"           # 转达

# ---------- 观察项的状态 ----------
OBSERVED = "observed"     # 在箱子里，等人看
APPROVED = "approved"     # 人放行了
DISCARDED = "discarded"   # 人丢了


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Observed:
    """一件「本来要发出去、现在被扣下了」的东西。"""

    id: str = ""
    kind: str = ""        # KIND_* 之一
    user: str = ""        # 谁的角度产生的（A / B）
    target: str = ""      # 本来要发给谁
    text: str = ""        # 本来要发的那句话
    basis: str = ""       # 依据（触发它的记忆 / 触发依据）
    created_at: str = ""
    state: str = OBSERVED
    note: str = ""        # 给人看的补充（不含私密原文）
    payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.id:
            self.id = "o_" + uuid.uuid4().hex[:12]
        if not self.created_at:
            self.created_at = _now()

    def to_json(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "user": self.user,
            "target": self.target, "text": self.text, "basis": self.basis,
            "created_at": self.created_at, "state": self.state,
            "note": self.note, "payload": dict(self.payload),
        }

    @staticmethod
    def from_json(d: dict) -> "Observed":
        return Observed(
            id=str(d.get("id", "")),
            kind=str(d.get("kind", "")),
            user=str(d.get("user", "")),
            target=str(d.get("target", "")),
            text=str(d.get("text", "")),
            basis=str(d.get("basis", "")),
            created_at=str(d.get("created_at", "")),
            state=str(d.get("state", OBSERVED)),
            note=str(d.get("note", "")),
            payload=dict(d.get("payload") or {}),
        )


class ObserveStore:
    """观察箱 + 开关。

    root=None 时全走内存（测试 / 一次性会话）。
    """

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root is not None else None
        self._mem: list[Observed] = []
        self._enabled: bool | None = None
        if self.root is not None:
            self.root.mkdir(parents=True, exist_ok=True)

    # ---------- 开关 ----------
    @property
    def _flag_path(self) -> Path:
        assert self.root is not None
        return self.root / "observe.json"

    @property
    def _items_path(self) -> Path:
        assert self.root is not None
        return self.root / "observed.json"

    @property
    def enabled(self) -> bool:
        """观察模式开着吗。默认**关**。"""
        if self._enabled is not None:
            return self._enabled
        if self.root is None:
            return False
        try:
            d = json.loads(self._flag_path.read_text(encoding="utf-8"))
            self._enabled = bool(d.get("enabled", False))
        except Exception:
            self._enabled = False
        return self._enabled

    @enabled.setter
    def enabled(self, v: bool) -> None:
        self._enabled = bool(v)
        if self.root is None:
            return
        self._flag_path.write_text(
            json.dumps({"enabled": self._enabled}, ensure_ascii=False),
            encoding="utf-8")

    def set_enabled(self, v: bool) -> bool:
        self.enabled = bool(v)
        return self.enabled

    # ---------- 观察项 ----------
    def _load(self) -> list[Observed]:
        if self.root is None:
            return list(self._mem)
        if not self._items_path.exists():
            return []
        try:
            d = json.loads(self._items_path.read_text(encoding="utf-8"))
        except Exception:
            return []
        out = []
        for x in (d.get("items") or []):
            try:
                out.append(Observed.from_json(x))
            except Exception:
                continue
        return out

    def _save(self, items: list[Observed]) -> None:
        if self.root is None:
            self._mem = list(items)
            return
        self._items_path.write_text(
            json.dumps({"version": 1,
                        "items": [i.to_json() for i in items]},
                       ensure_ascii=False),
            encoding="utf-8")

    def add(self, item: Observed) -> Observed:
        items = self._load()
        items.append(item)
        self._save(items)
        return item

    def list(self, *, state: str | None = None,
             kind: str | None = None) -> list[Observed]:
        items = self._load()
        if state:
            items = [i for i in items if i.state == state]
        if kind:
            items = [i for i in items if i.kind == kind]
        items.sort(key=lambda i: i.created_at)
        return items

    def get(self, item_id: str) -> Observed | None:
        for i in self._load():
            if i.id == item_id:
                return i
        return None

    def set_state(self, item_id: str, state: str) -> Observed | None:
        items = self._load()
        for i in items:
            if i.id == item_id:
                i.state = state
                self._save(items)
                return i
        return None

    def approve(self, item_id: str) -> Observed | None:
        return self.set_state(item_id, APPROVED)

    def discard(self, item_id: str) -> Observed | None:
        return self.set_state(item_id, DISCARDED)

    def clear(self, *, state: str | None = None) -> int:
        items = self._load()
        keep = [i for i in items if state is None or i.state != state]
        self._save(keep)
        return len(items) - len(keep)