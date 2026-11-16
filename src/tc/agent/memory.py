# -*- coding: utf-8 -*-
"""要不要记住：让模型判断，而不是靠噪声词表。

旧版怎么做的：
    用一条正则把「你好 / 嗯 / 哦 / 好的 / 谢谢 / 没事 / 哈哈 / 早 / 晚安」这类
    寒暄挡掉，再按类型加几条长度门槛。

为什么换掉：
    1. 挡不住。「今天被领导骂了，挺难受的」——不是寒暄，是值得记的情绪；
       但「哈哈今天天气不错」——看着像情绪，实际不记。这两条正则分不开。
    2. 误伤。「好的」在「好的，我十点来接你」里是重要信息的一部分，
       整句被当寒暄挡掉，就丢了。
    3. 长度门槛更粗。「累」「烦」「不想」三个字是真实的情绪，
       但按类型门槛会被丢掉。

现在的做法：
    让模型判断三件事：
      - 值不值得长期记住（而不是「这句话是不是寒暄」）；
      - 是什么类型的事实；
      - 是关于谁、是不是双方都需要知道。

    scope 仍然由代码裁决——模型只能「建议」，不能「指定」（4.5.6）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .channel import Channel, as_tool


FACT_SCHEMA = {
    "type": "object",
    "properties": {
        "worth": {
            "type": "boolean",
            "description": "这条信息是否值得长期记住。"
                           "寒暄、闲聊、临时情绪、一次性的抱怨都不值得。",
        },
        "type": {
            "type": "string",
            "enum": ["约定", "计划", "纪念日", "偏好", "事件", "情绪"],
            "description": "事实的类型",
        },
        "content": {
            "type": "string",
            "description": "事实本身，用陈述句。不要抄原句，不要加解释。",
        },
        "subject": {
            "type": "string",
            "description": "这件事主要关于谁：A、B，还是双方。填 A、B 或空字符串。",
        },
        "event_date": {
            "type": "string",
            "description": "如果这是一个有日期的约定或计划，填 YYYY-MM-DD；否则空字符串。",
        },
        "promote": {
            "type": "boolean",
            "description": "用户是否明确表达了希望对方也知道。"
                           "没有明确表达就是 false——不要替用户决定。",
        },
        "reason": {"type": "string", "description": "一句话说明判断依据"},
    },
    "required": ["worth", "type", "content", "subject", "event_date",
                 "promote", "reason"],
}

FACT_SYSTEM = """你在帮一个人管理他的关系记忆。判断刚说的一句话是否值得长期记住。

判断标准（按重要性排序）：
1. **值得记的**：约定与承诺、具体计划、纪念日、对方或自己的稳定偏好、
   反复出现且会影响关系的事、一次比较强烈的真实情绪。
2. **不值得记的**：寒暄与客套、当下情绪的随口一句、一次性的抱怨、
   闲聊与玩笑、对方明确表示「不用记」的内容。
3. **拿不准时倾向不记**。记忆库是给人看的，宁可少记也不要堆垃圾。

关于 promote（是否要让对方也知道）：
- 只有用户**明确说了**「你也告诉她」「这个要让她知道」之类的话，才填 true。
- 用户只是说了件事、或者在跟 AI 抱怨，没有明确要求，就填 false。
- **不要替用户决定要不要分享。** 这一项错了就是隐私问题。

subject：这件事主要是关于谁？关于自己填 A，关于对方填 B，双方相关填空字符串。
拿不准就填空字符串。

只调用 submit 提交结果。"""


@dataclass
class FactDecision:
    """一条事实的判定结果。"""

    worth: bool = False
    type: str = ""
    content: str = ""
    subject: str = ""
    event_date: str = ""
    promote: bool = False
    reason: str = ""
    ok: bool = False


class MemoryDecider:
    """判断一句话值不值得记住。"""

    def __init__(self, client, *, channel: Channel | None = None) -> None:
        self.client = client
        self.channel = channel or Channel(
            client, submit_tool=as_tool("submit", "提交事实判定", FACT_SCHEMA))

    def decide(self, message: str, *, ctx=None, history: list[dict] | None = None,
               purpose: str = "extract") -> FactDecision:
        msgs: list[dict[str, Any]] = [{"role": "system", "content": FACT_SYSTEM}]
        for h in (history or [])[-3:]:
            msgs.append({"role": h.get("role", "user"),
                         "content": str(h.get("content", ""))})
        msgs.append({"role": "user", "content": message})

        # 同上：思维链要占掉一大截，500 不够。
        res = self.channel.submit(msgs, schema=FACT_SCHEMA, purpose=purpose,
                                  temperature=0.0, max_tokens=1200, ctx=ctx)
        if not res.ok or not isinstance(res.data, dict):
            return FactDecision(worth=False, reason=res.reason or "判定不可用")
        d = res.data
        worth = bool(d.get("worth", False))
        content = str(d.get("content", "")).strip()
        if worth and not content:
            worth = False
        return FactDecision(
            worth=worth,
            type=str(d.get("type", "")),
            content=content,
            subject=str(d.get("subject", "")).strip().upper()[:1],
            event_date=str(d.get("event_date", "")).strip(),
            promote=bool(d.get("promote", False)),
            reason=str(d.get("reason", "")),
            ok=True,
        )
