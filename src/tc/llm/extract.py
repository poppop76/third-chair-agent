"""事实抽取。

抽取结果里没有 scope 字段——scope 由写入门禁决定，模型无权指定（4.5.6）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

FACT_TYPES = ("约定", "计划", "纪念日", "偏好", "事件", "情绪")

# 这三类需要用户确认后才写入
NEEDS_CONFIRMATION = frozenset({"约定", "计划", "纪念日"})

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": list(FACT_TYPES)},
                    "content": {"type": "string"},
                    "subject": {"type": "string"},
                    "event_date": {"type": "string"},
                    "worth": {"type": "boolean"},
                    "about_user": {"type": "boolean"},
                    "promote": {"type": "boolean"},
                },
                "required": ["type", "content", "worth", "about_user", "promote"],
            },
        }
    },
    "required": ["facts"],
}

EXTRACT_SYSTEM = (
    "从用户的话里抽取值得长期记住的事实。只输出 JSON。\n"
    "type 只能取：约定 / 计划 / 纪念日 / 偏好 / 事件 / 情绪。\n"
    "content 是事实本身，用陈述句，不要加解释。\n"
    "subject 是事实涉及谁（\"A\" / \"B\" / null）。\n"
    "event_date 是未来约定的日期（YYYY-MM-DD），没有就空字符串。\n"
    "worth: 是否值得长期记住（寒暄、闲聊、情绪宣泄为 false）。\n"
    "about_user: 说的是关于用户本人的，还是关于对方的。\n"
    "promote: 用户是否明确表示希望双方都知道（否则视为私密）。\n"
    "不要抽取任何原句。只输出结构化结果。"
)


@dataclass
class Fact:
    type: str
    content: str
    subject: str | None = None
    event_date: str | None = None
    confidence: float = 0.0
    needs_confirmation: bool = False
    request_promote: bool = False
    belongs_to: str | None = None
    confirmed_by_both: bool = False

    def __post_init__(self) -> None:
        if self.type in NEEDS_CONFIRMATION:
            self.needs_confirmation = True


# 旧版用正则词表过滤寒暄（你好/嗯/好的/谢谢…）与长度门槛。
# 已废弃：那条规则既挡不住「今天被领导骂了，挺难受的」，
# 也会误伤「好的，我十点来接你」——真正该判断「值不值得记」的是模型。
# 新实现见 tc/agent/memory.py 的 MemoryDecider。
def worth_remembering(fact: Fact) -> bool:
    """已废弃：请用 tc.agent.memory.MemoryDecider.decide()。

    保留这个函数只为旧调用方能编译。
    """
    c = (fact.content or "").strip()
    return len(c) >= 2


def extract_facts(message: str, client, ctx=None) -> list[Fact]:
    """调用模型抽取事实。失败则返回空列表——宁可不记，不可记错。"""
    try:
        res = client.chat(
            [{"role": "system", "content": EXTRACT_SYSTEM},
             {"role": "user", "content": message}],
            purpose="extract", schema=EXTRACT_SCHEMA, temperature=0.1,
            max_tokens=400, ctx=ctx, degrade_to_local=True,
        )
    except Exception:
        return []
    parsed = res.get("parsed")
    if not isinstance(parsed, dict):
        return []
    out: list[Fact] = []
    for item in parsed.get("facts") or []:
        if not isinstance(item, dict):
            continue
        if not item.get("worth", True):
            continue
        t = item.get("type")
        if t not in FACT_TYPES:
            continue
        content = (item.get("content") or "").strip()
        if not content:
            continue
        out.append(Fact(
            type=t,
            content=content,
            subject=(item.get("subject") or None),
            event_date=(item.get("event_date") or None) or None,
            confidence=1.0,
            needs_confirmation=t in NEEDS_CONFIRMATION,
            request_promote=bool(item.get("promote", False)),
            belongs_to=None,
            confirmed_by_both=bool(item.get("about_user", False)) and bool(item.get("promote", False)),
        ))
    return out
