# -*- coding: utf-8 -*-
"""转达账本。

「转达」= 两个人之间由 AI 悄悄带过去的东西。

两种，泄露面逐层收紧：

**一、推一把（默认，不需要逐次同意）**
    A 私下表达了对某件**共同记忆**里的事的在意，
    AI 用那件事去提醒 B——提醒的内容**只来自共享层**，
    所以结构上不可能泄露 A 说的话。
    账本记的是「我这件事让 AI 推了 TA 一下」。

**二、带一句（需要 A 明确同意）**
    A 说「这个要让她知道」，AI 把它改写成可送达的版本送给 B。
    改写版要过审稿（不照抄原话 / 不指明来源 / 不施压 / 不评判）。
    账本记的是「我这句话送出去了，送出去的版本长这样」。

为什么必须有账本：
    没有账本，这套机制就是「AI 在背着我传话」——
    那种信任一旦坏掉，产品就没了。
    账本让「AI 拿我的话做了什么」随时可查、可撤。

为什么不进记忆层：
    转达不是「记忆」，它是**投递队列 + 账本**。
    放进 MD 层要改格式（v2 已冻结），而且可见性规则完全不同
    （对方不该在自己的记忆里看到「这是 A 转来的」）。
    所以它是独立的一份 JSON。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..infra.atomicio import atomic_write_json

# 投递状态
PENDING = "pending"        # 已记账，还没送达
DELIVERED = "delivered"    # 已送到对方
REJECTED = "rejected"      # 审稿没过，拒收
WITHDRAWN = "withdrawn"    # 发送方撤回了

KIND_NUDGE = "nudge"        # 推一把（只用共享层的事实）
KIND_RELAY = "relay"        # 带一句（经同意的转达）


@dataclass
class Carry:
    """一条转达记录。"""

    id: str = ""
    kind: str = KIND_RELAY
    sender: str = "A"
    recipient: str = "B"
    text: str = ""            # 可送达的文本（审稿通过的那一版）
    shared_key: str = ""      # 推一把时指向共享层条目；带一句时为空
    source_hash: str = ""     # 来源私密条目的哈希——只存哈希，不存原文
    created_at: str = ""
    delivered_at: str | None = None
    state: str = PENDING
    note: str = ""            # 给人看的说明（不含私密原文）

    @property
    def is_pending(self) -> bool:
        return self.state == PENDING

    def to_json(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_json(d: dict) -> "Carry":
        return Carry(
            id=str(d.get("id", "")),
            kind=str(d.get("kind", KIND_RELAY)),
            sender=str(d.get("sender", "A")),
            recipient=str(d.get("recipient", "B")),
            text=str(d.get("text", "")),
            shared_key=str(d.get("shared_key", "")),
            source_hash=str(d.get("source_hash", "")),
            created_at=str(d.get("created_at", "")),
            delivered_at=d.get("delivered_at"),
            state=str(d.get("state", PENDING)),
            note=str(d.get("note", "")),
        )


# 转达文本与私密原话的最大允许重合度。
#
# 这道检查只拦**近乎照抄**（整句搬过去）。
# 为什么阈值这么高：机械的重合度分不清「照抄情绪」与「保留事实」——
# 「下周三我想跟他去那家新开的餐厅」改写成
# 「下周三想去那家新开的餐厅，要一起去吗？」，
# 保留了日期和地方（这是**要传达的东西本身**），
# 实测重合 64%。按 0.5 判会把合法的转达全部拒掉。
#
# 真正的主防线是语义审稿（critique_relay）：
# 它能分清「把情绪和抱怨原样搬过去」与「保留必要的事实细节」。
# 这道机械检查是给语义审稿兜底的——
# 语义判断会漏，而泄露不可逆。
LEAK_RATIO_LIMIT = 0.85


def relay_leak_ratio(raw: str, relay: str) -> float:
    """转达文本与私密原话的字面重合度（0 – 1）。

    用字符 2-gram：中文短句不引入分词器也能测出「几乎照抄」。
    """
    from ..util.text import char_bigrams
    a = char_bigrams(raw or "")
    b = char_bigrams(relay or "")
    if not b:
        return 0.0
    return len(a & b) / len(b)


class CarryLedger:
    """转达账本（文件版）。

    单独一份 JSON，不进记忆层——理由见模块注释。
    原子替换写入，跟状态文件一个路子。
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._items: dict[str, Carry] = {}
        self._load()

    # ---------- 读写 ----------

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        for d in data.get("items", []) or []:
            c = Carry.from_json(d)
            if c.id:
                self._items[c.id] = c

    def _save(self) -> None:
        atomic_write_json(self.path, {"version": 1,
                                      "items": [c.to_json() for c in self._items.values()]})

    # ---------- 对外 ----------

    def add(self, carry: Carry) -> Carry:
        if not carry.id:
            carry.id = uuid.uuid4().hex[:12]
        self._items[carry.id] = carry
        self._save()
        return carry

    def get(self, carry_id: str) -> Carry | None:
        return self._items.get(carry_id)

    def list(self, *, sender: str | None = None, recipient: str | None = None,
             state: str | None = None, kind: str | None = None) -> list[Carry]:
        out = []
        for c in self._items.values():
            if sender is not None and c.sender != sender:
                continue
            if recipient is not None and c.recipient != recipient:
                continue
            if state is not None and c.state != state:
                continue
            if kind is not None and c.kind != kind:
                continue
            out.append(c)
        out.sort(key=lambda c: c.created_at)
        return out

    def update(self, carry_id: str, **fields: Any) -> Carry | None:
        c = self._items.get(carry_id)
        if c is None:
            return None
        for k, v in fields.items():
            if hasattr(c, k):
                setattr(c, k, v)
        self._save()
        return c

    def withdraw(self, carry_id: str) -> bool:
        """撤回一条还没送达的转达。"""
        c = self._items.get(carry_id)
        if c is None or c.state != PENDING:
            return False
        c.state = WITHDRAWN
        self._save()
        return True


class InMemoryCarryLedger:
    """内存版账本（测试 / 一次性会话）。"""

    def __init__(self) -> None:
        self._items: dict[str, Carry] = {}

    def add(self, carry: Carry) -> Carry:
        if not carry.id:
            carry.id = uuid.uuid4().hex[:12]
        self._items[carry.id] = carry
        return carry

    def get(self, carry_id: str) -> Carry | None:
        return self._items.get(carry_id)

    def list(self, *, sender: str | None = None, recipient: str | None = None,
             state: str | None = None, kind: str | None = None) -> list[Carry]:
        out = []
        for c in self._items.values():
            if sender is not None and c.sender != sender:
                continue
            if recipient is not None and c.recipient != recipient:
                continue
            if state is not None and c.state != state:
                continue
            if kind is not None and c.kind != kind:
                continue
            out.append(c)
        out.sort(key=lambda c: c.created_at)
        return out

    def update(self, carry_id: str, **fields: Any) -> Carry | None:
        c = self._items.get(carry_id)
        if c is None:
            return None
        for k, v in fields.items():
            if hasattr(c, k):
                setattr(c, k, v)
        return c

    def withdraw(self, carry_id: str) -> bool:
        c = self._items.get(carry_id)
        if c is None or c.state != PENDING:
            return False
        c.state = WITHDRAWN
        return True
