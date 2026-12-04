# -*- coding: utf-8 -*-
"""插件层的公开返回类型。

这些类型是**公共契约**的一部分：字段名与形状刻意贴近 langchain-core
（Document.page_content / metadata），将来若要换成框架，
宿主项目的改动接近零。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..core.protocol import (
    LEVEL_HINTS, LEVEL_LABELS, LEVEL_PRIVATE, LEVEL_SHARED, LEVELS,
)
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
    # 事件的经过（可选）。
    #
    # 契约里的 PendingMemory 有这一项，Python 侧原来没有——
    # 两边对不齐，照契约反序列化会直接 TypeError。
    detail: str = ""
    # 可见级别（卡片上的「级别」那一格）。
    #
    # None     = 用户还没选（用卡片上的默认提议）
    # "private" = 隐私：只有自己看得到 -> 写自己的私密层
    # "shared"  = 公开：双方都知道 -> 写共享层
    #
    # 为什么交给用户定：
    #     「对方知不知道这件事」只有用户知道。
    #     AI 猜不准「你昨天跟她说的这个安排，她知不知道」。
    level: str | None = None
    # 这条待确认项里的话属于**哪一类**（提醒 / 提醒 = soft / 转达 = explicit）。
    # ——卡片的标题与说明要按它走，所以它必须跟到卡片层。
    relay_kind: str = ""
    # 可送达对方的改写版（用户明确要求转达时才有）。
    # 确认后由 chair.confirm() 建转达账本。
    relay_text: str = ""
    _pending: Any = None       # 内部：门禁要用的原始对象
    # 这张卡片的稳定标识。
    #
    # 为什么需要：跨进程时宿主不该持有引擎的内部对象，
    # 只能拿着一个 id 回来回执。契约里的 /v1/confirm 就是这个形状。
    id: str = ""
    # 卡片产生的时间。契约里有这一项，Python 侧原来没有——
    # 两边对不齐会直接 TypeError。
    created_at: str = ""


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
    # **通用卡片**（memory / hint / 以后更多）。
    # 宿主按 fields[].editable 渲染，按 actions[].executes 决定按钮样式。
    cards: list[Any] = field(default_factory=list)
    # 兼容视图：只有记忆卡的老形状。宿主该读 cards。
    pending: list[PendingMemory] = field(default_factory=list)
    # 这一轮引用了哪几条记忆（App 端渲染「引用 N 段记忆 · 展开」用）。
    cited: list[MemoryItem] = field(default_factory=list)
    # 这一轮的调用链 id。宿主拿它去 GET /v1/trace/{trace_id} 看全过程。
    trace_id: str = ""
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
    # 这一轮触发了危机转介。
    # 宿主可以据此显示「获取帮助」之类的入口。
    crisis: bool = False
    crisis_kind: str = ""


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


