# -*- coding: utf-8 -*-
"""卡片：AI 提议 -> 用户改 -> 确认 -> 执行。

这个产品里「会改变状态」的动作只有两类：

    memory   记一件事
             -> 落盘到记忆层。层由门禁裁决，不由调用方指定。
    hint     给另一半的一句提醒
             -> 两件事同时发生：
                1) 写**自己这边**的转达账本（我传达了哪些提醒，我自己看得到）
                2) 投递到**对方的**提示池（对方那边收，对方本人不知道）

两类都要**人点头**才执行，所以它们共用一套卡机制：

    卡片 = 一组可编辑字段 + 一组动作
    用户改完点某个动作 -> 后端按卡片类型分发执行

为什么不做成每个功能一个端点：
    卡型会越来越多（记忆 / 提醒 / 日程 / 共享定位请求 / 约会邀请），
    端点跟着涨，宿主那边也要写 N 套渲染。
    做成「一张卡 + 字段列表」，新增卡型只加这里的定义，
    契约和宿主都不用动。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# 卡片类型
CARD_MEMORY = "memory"
CARD_HINT = "hint"

# 动作 id。后端只认这两个语义：
#   confirm  执行这张卡
#   decline  不执行（保留在本地草稿里 / 直接丢）
ACTION_CONFIRM = "confirm"
ACTION_DECLINE = "decline"


def new_card_id() -> str:
    return "card_" + uuid.uuid4().hex[:12]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class CardField:
    """卡片上的一个字段。

    key    程序用的名字（用户改完按这个名字回传）
    label  给用户看的名字（「谁能看到」而不是「level」）
    value  当前值（AI 的提议，或用户改过的）
    editable  用户能不能改
    options 有值 = 这是个选择器，值从里面选
    """

    key: str
    label: str
    value: str = ""
    editable: bool = True
    options: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "key": self.key,
            "label": self.label,
            "value": self.value,
            "editable": self.editable,
        }
        if self.options:
            out["options"] = list(self.options)
        return out


@dataclass
class CardAction:
    """卡片上的一个动作（按钮）。

    executes  True = 点下去会真的执行；False = 只是不执行。
    宿主照着这个渲染：primary 的高亮，executes=false 的做成次要样式。
    """

    id: str
    label: str
    primary: bool = False
    executes: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "primary": self.primary,
            "executes": self.executes,
        }


@dataclass
class Card:
    """一张待确认的卡。"""

    id: str = ""
    type: str = CARD_MEMORY
    title: str = ""
    summary: str = ""
    fields: list[CardField] = field(default_factory=list)
    actions: list[CardAction] = field(default_factory=list)
    # 给人看的补充说明，不进 AI 的上下文。
    #
    # 「原话留在你这边」这类承诺要显示在卡片上——
    # 它是这个功能的**核心**，不写出来用户不敢按。
    note: str = ""
    created_at: str = ""
    # 内部：这张卡对应的提议对象（PendingFact / HintDraft）。
    # 宿主不接触它，也不该接触它。
    _payload: Any = None

    def __post_init__(self) -> None:
        if not self.id:
            self.id = new_card_id()
        if not self.created_at:
            self.created_at = now_iso()

    def field(self, key: str) -> CardField | None:
        for f in self.fields:
            if f.key == key:
                return f
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "title": self.title,
            "summary": self.summary,
            "fields": [f.to_dict() for f in self.fields],
            "actions": [a.to_dict() for a in self.actions],
            "note": self.note,
            "created_at": self.created_at,
        }


# ---------------- 卡片定义 ----------------

# 记忆类型（契约里的 FactType）
FACT_TYPES = ("约定", "计划", "纪念日", "偏好", "事件", "情绪")
# 可见级别
LEVELS = ("private", "shared")


def memory_card(pending: Any, *, level: str | None = None,
                created_at: str = "", id: str = "") -> Card:
    """一张「记下这件事」的卡。

    字段：
        text       描述        （可改）
        fact_type  类型        （可改，六个里选）
        level      谁能看到     （可改，两个里选）
    """
    ftype = (str(getattr(pending, "fact_type", "") or "")
             or str(getattr(getattr(pending, "fact", None), "type", "") or "")
             or "事件")
    text = str(getattr(pending, "text", "") or "")
    return Card(
        id=id or str(getattr(pending, "id", "") or ""),
        type=CARD_MEMORY,
        title="记下这件事",
        summary=text,
        fields=[
            CardField("text", "描述", text),
            CardField("fact_type", "类型", ftype, options=FACT_TYPES),
            CardField("level", "谁能看到",
                      level or str(getattr(pending, "level", "") or "private"),
                      options=LEVELS),
        ],
        actions=[
            CardAction(ACTION_CONFIRM, "记下来", primary=True, executes=True),
            CardAction(ACTION_DECLINE, "算了"),
        ],
        note="只有你点「记下来」，它才会被记住。",
        created_at=created_at,
        _payload=pending,
    )


def hint_card(text: str, *, basis: str = "", to_user: str = "",
              kind: str = "", created_at: str = "") -> Card:
    """一张「给 TA 捎一句话」的卡。

    字段：
        text  提醒内容（可改）
        kind  这张卡属于**哪一类**：
              "soft"    = 暗示型（提醒）
              "explicit" = 显示提醒

    确认后的两件事：
        1) 记进**自己这边**的转达账本
        2) 投递到**对方那边**的提示池
    """
    if (kind or "").strip().lower() == "soft":
        title = "让 TA 知道一点"
        note = ("对方看到的是你们之间现在的样子，"
                "不是你的原话。确认之后才会递过去。")
    else:
        title = "给 TA 捎一句"
        note = "原话留在你这边，对方收到的是你改过的这一句。"
    return Card(
        type=CARD_HINT,
        title=title,
        summary=text,
        fields=[
            CardField("text", "提醒内容", text),
        ],
        actions=[
            CardAction(ACTION_CONFIRM, "温柔递出", primary=True, executes=True),
            CardAction(ACTION_DECLINE, "先留着"),
        ],
        note=note,
        created_at=created_at,
        _payload={"text": text, "basis": basis, "to_user": to_user,
                  "kind": (kind or "").strip().lower()},
    )


def card_to_pending_view(card: Card) -> dict[str, Any]:
    """兼容视图：把卡片摊平成老形状（PendingMemory 那套字段）。

    老宿主还在读 ChatReply.pending，先让它继续能读。
    """
    if card.type != CARD_MEMORY:
        return {}
    f = card.field("text")
    lv = card.field("level")
    ft = card.field("fact_type")
    # scope 用**提议的层**（门禁在未确认时的判断）。
    #
    # 卡片上不显示层——层是用户点确认时由门禁最终裁决的；
    # 但契约里 PendingMemory.scope 是必填且只能是 shared/private，
    # 空串会让响应校验直接失败。
    payload = card._payload
    scope = str(getattr(payload, "scope", "") or "") or "private"
    if scope not in ("shared", "private"):
        scope = "private"
    return {
        "id": card.id,
        "text": f.value if f else "",
        "detail": "",
        "scope": scope,
        "fact_type": ft.value if ft else "事件",
        "level": lv.value if lv else None,
        "relay_text": "",
        "created_at": card.created_at,
    }
