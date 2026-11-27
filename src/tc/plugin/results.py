# -*- coding: utf-8 -*-
"""插件层的公开返回类型。

这些类型是**公共契约**的一部分：字段名与形状刻意贴近 langchain-core
（Document.page_content / metadata），将来若要换成框架，
宿主项目的改动接近零。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..memory.store import MemoryItem


@dataclass
class PendingMemory:
    """一条「要不要记住」的待确认记忆。

    宿主项目拿到它之后，把用户的选择交给 chair.confirm(...)，
    由**代码**决定写到哪一层（模型只能建议）。
    """

    text: str
    scope: str
    fact_type: str = "事件"
    # 可送达对方的改写版（用户明确要求转达时才有）。
    # 确认后由 chair.confirm() 建转达账本。
    relay_text: str = ""
    _pending: Any = None       # 内部：门禁要用的原始对象


@dataclass
class ChatReply:
    """一次陪伴对话的结果。"""

    text: str = ""
    addressed: bool = True     # 这次是被 @ 唤起的，还是宿主直接问的
    mention_name: str = ""     # 唤起时用的名字（主名或别名）
    state: str = "neutral"          # neutral | escalated | withdrawn
    wants_continue: bool = True
    addressing_partner: bool = False
    tools_used: list[str] = field(default_factory=list)
    wrote: list[MemoryItem] = field(default_factory=list)
    pending: list[PendingMemory] = field(default_factory=list)
    degraded: bool = False
    elapsed_ms: float = 0.0
    # 锋芒闸门拦下了这一条（见 docs/plugin-api.md 4.2c）。
    # 宿主要知道「这句不是模型原话，是安全兜底」，
    # 否则会把它当成模型的态度去调教。
    guarded: bool = False
    guard_reason: str = ""
    # 技术故障的分类（空 = 不是技术故障，只是对话状态）。
    #
    # 宿主拿它决定要不要给用户一条技术提示：
    # 网络断了、额度用完了、内容不能出网——这些用户需要知道
    # 「不是我说错了什么」。
    error_code: str = ""
    error_detail: str = ""
    # 这一轮被用户取消了（不是失败，text 是空的）。
    cancelled: bool = False


@dataclass
class TranslationResult:
    """一次冲突翻译的结果。"""

    text_for_a: str = ""            # 给 A 看的（转述 B 那句话）
    text_for_b: str = ""            # 给 B 看的（转述 A 那句话）
    degraded: bool = False
    reason: str = ""
    attempts: int = 1
    critique: Any = None

    def for_user(self, user: str) -> str:
        return self.text_for_a if user == "A" else self.text_for_b

    def as_dict(self) -> dict:
        return {
            "text_for_a": self.text_for_a,
            "text_for_b": self.text_for_b,
            "degraded": self.degraded,
            "reason": self.reason,
            "attempts": self.attempts,
        }


@dataclass
class CritiqueResult:
    """一次审稿的结论。"""

    passes: bool = True
    ok: bool = False
    summary: str = ""
    issues: list[dict] = field(default_factory=list)

    @property
    def blocking(self) -> list[dict]:
        return [i for i in self.issues if i.get("severity") == "blocking"]


@dataclass
class SessionInfo:
    """一个调解会话的对外视图。"""

    session_id: str
    phase: str
    members: list[str] = field(default_factory=list)
    submitted: dict[str, bool] = field(default_factory=dict)
    statements: dict[str, str | None] = field(default_factory=dict)
    translation: dict | None = None

    @property
    def ready(self) -> bool:
        """双方陈述是否已收齐（翻译的前置硬门）。"""
        return bool(self.members) and all(self.submitted.get(m) for m in self.members)


@dataclass
class ProactiveMessage:
    """一条主动消息。"""

    body: str = ""
    basis: str = ""      # 触发依据（每条主动消息都必须带）
    key: str = ""
    ok: bool = False
    degraded: bool = False   # 正文被审稿拦下，已退回纯客观模板


@dataclass
class CarryRecord:
    """一条转达的结果。

    text   实际可送达的版本（**不是**原话）
    reason 没成的原因：改写不出来 / 审稿没过 / 字面重合过高
    """

    ok: bool = False
    id: str = ""
    text: str = ""
    sender: str = ""
    recipient: str = ""
    state: str = "pending"
    reason: str = ""
    leak_ratio: float = 0.0


@dataclass
class CommandResult:
    """一次 @ 唤起的结果。

    kind:
        chat          闲聊（走了完整的 agent 回合）
        memory        显式写入一条记忆
        forget        显式删除一条记忆
        translate     翻译当前调解会话
        not_addressed 没有被 @ 到——**不该插话**
    """

    ok: bool = False
    kind: str = "chat"
    message: str = ""          # 给用户看的一句话
    data: Any = None
    addressed: bool = True


@dataclass
class ProactivePlan:
    """一次主动消息的完整计划。

    ok=False 时 reason 说明为什么不说；candidates 始终给出，
    方便宿主展示「本来能说什么」。
    """

    ok: bool = False
    reason: str = ""
    candidates: list[dict] = field(default_factory=list)
    weight: float = 0.0     # 待说出的分量（0–100）
    threshold: float = 30.0
