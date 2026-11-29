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
        "detail": {
            "type": "string",
            "description": (
                "这条事实的**经过**：一句话，补充说明它是怎么发生的、"
                "背景是什么。\n"
                "content 是「发生了什么」，detail 是「怎么回事」——"
                "用户会在日记卡片上看到这两行，"
                "所以 detail 要让人一眼看懂，"
                "但**不要重复 content 已经说过的话**。\n"
                "实在没有更多可说就填空字符串。"
            ),
        },
        "reason": {"type": "string", "description": "一句话说明判断依据"},
        "topic": {
            "type": "string",
            "description": (
                "这条事实的**话题标签**，2–6 个字的名词。"
                "同一个话题要用同一个词（比如都叫「工作压力」，"
                "不要这次叫「职场」下次叫「上班的事」），"
                "这样才能把散落的事实聚成一段。"
                "涉及多个话题就用「、」分开（例如「工作压力、失眠」）。"
                "实在没有明确话题就填空字符串。"
            ),
        },
        # ---- L2 印象层（v4.8）----
        "impression": {
            "type": "string",
            "description": (
                "从这次对话里可能看出的一条**关于人**的稳定印象，"
                "一句软判断（可为空字符串）。\n"
                "只有**反复出现过的模式**才算：\n"
                "  - 该填：对方一贯怎样、对某类事一贯什么反应；\n"
                "  - 不该填：一次性的情绪、单次事件、今天心情不好、随口一句。\n"
                "措辞必须留余地：用「似乎」「好像」「倾向于」「多半」，"
                "不要写成「TA 就是……」。"
            ),
        },
        "impression_key": {
            "type": "string",
            "description": (
                "上面那条印象的主题词，3–8 个字。\n"
                "**同一个主题必须用同一个词**（例如统一写「不喜欢被追问」，"
                "不要这次写「回避追问」、下次写「不爱被问」），"
                "这样印象才能被累积证据、被更新、被推翻。\n"
                "没有印象就填空字符串。"
            ),
        },
        "hint_label": {
            "type": "string",
            "enum": ["", "needs_companion", "about_us",
                     "self_setback", "joy", "blames_partner"],
            "description": (
                "这句话里的信息**要不要传给对方那边**、属于哪一类。\n"
                "留空 = 不传（大多数时候都留空）。\n"
                "分类：\n"
                "  needs_companion = 想让对方陪（想见面、想多聊、想一起做点什么）\n"
                "  about_us = 关于**你们俩**的事（说好的安排、一起做过的事、"
                "你们之间的约定与遗憾）\n"
                "  self_setback = **说话的人自己**受挫了（工作、朋友、家人）"
                "——与你们俩无关，只是他状态不好\n"
                "  joy = 好消息、想分享的事\n"
                "  blames_partner = 对另一半的抱怨或指责"
                "（**这一类不会传过去**，系统只记一笔）\n"
                "只有「对方不知道会吃亏」或者「明显状态不好」的时候才填。"
            ),
        },
        "hint_for_partner": {
            "type": "string",
            "description": (
                "一句可以**悄悄提醒对方**的话（可为空字符串）。\n"
                "只有在下面这种情况才填："
                "用户说的事**与对方有关**，而且**对方不知道可能会吃亏**"
                "（比如「最近有点想他多陪陪」「答应了周末一起去看展但还没订位」）。\n"
                "**它是写给对方的 AI 看的**，所以要写成"
                "一句**关于他们俩的关系现状**的话"
                "（比如「上周说好的那家店，最近好像一直没定下来」）。\n"
                "**只陈述事实，不写结论**——"
                "不要写「可以多陪陪」「该主动一点」，"
                "结论要留给对方的 AI 自己连，那才是「让对方自己想到那一层」。\n"
                "也不要写成「亏欠叙事」（「变少了」「都不主动」）——"
                "对方读到会觉得被追责，整句话就变成压力。\n"
                "写法要求：\n"
                "  - **不要用第三人称指代提这件事的人**："
                "不出现「他」「她」「TA」「他说的」「她跟我抱怨」——"
                "对方读到会问「谁说的」，隐蔽就破了；\n"
                "  - **不照抄原话**，写成对方能接住的一句话；\n"
                "  - **不指明是谁说的**，不要出现「他说」「她想」；\n"
                "  - **不施压、不评判**，不要变成告状；\n"
                "  - 只讲**一件事**，不要夹带别的；\n"
                "  - 一次性情绪、当下的牢骚、与对方无关的事，都留空。\n"
                "留空是安全的选择——它只会让对方少收到一句提醒，"
                "而填错了会让对方觉得被监视。"
            ),
        },
        "impression_deny": {
            "type": "boolean",
            "description": (
                "用户是否**明确否认**了某个印象。"
                "例如「我不是不喜欢被追问」「别把我想成那样的人」。\n"
                "否认了就填 true，并在 impression_key 里写被否认的那个主题词。"
            ),
        },
    },
    "required": ["worth", "type", "content", "subject", "event_date",
                 "promote", "detail", "reason", "topic", "impression",
                 "impression_key", "impression_deny", "hint_for_partner",
                 "hint_label"],
}

FACT_SYSTEM = """你在帮一个人管理他的关系记忆。判断刚说的一句话是否值得长期记住。

判断标准（按重要性排序）：
1. **值得记的**：约定与承诺、具体计划、纪念日、对方或自己的稳定偏好、
   反复出现且会影响关系的事、一次比较强烈的真实情绪。
2. **不值得记的**：寒暄与客套、当下情绪的随口一句、一次性的抱怨、
   闲聊与玩笑、对方明确表示「不用记」的内容。
3. **拿不准时倾向不记**。记忆库是给人看的，宁可少记也不要堆垃圾。

关于 content 与 detail（日记卡片上会显示的两行）：
- content 是「发生了什么」，一句话，陈述句。
- detail 是「怎么回事」：经过、背景、为什么会这样。
- 两行都不许抄原句，要改写成陈述句。
- detail 填不出来就留空——空着只是卡片上少一行，
  硬凑一句只会写出废话。

关于 promote（是否要让对方也知道）：
- 只有用户**明确说了**「你也告诉她」「这个要让她知道」之类的话，才填 true。
- 用户只是说了件事、或者在跟 AI 抱怨，没有明确要求，就填 false。
- **不要替用户决定要不要分享。** 这一项错了就是隐私问题。

subject：这件事主要是关于谁？关于自己填 A，关于对方填 B，双方相关填空字符串。
拿不准就填空字符串。

关于 topic（话题标签）：
- 它是给**同一类事**聚在一起用的，所以词要**稳定**：
  「工作压力」「生日」「旅行」「吵架」这种级别的名词，2–6 个字。
- 不要写成一句话，不要写成事件描述（「她被领导批评」是内容，不是话题）。
- 同一件事在不同轮次要用同一个话题词，否则聚不起来。
- 实在没有明确话题就留空。

关于 hint_label 与 hint_for_partner（要给对方那边传的信息）：
- 它**不会**送到对方眼前。对方看不到这条提示，
  只有对方的 AI 会在合适的时候**自然地提一句**。
- 所以它不是「转达」，是「让对方自己想到那一层」。
- **先定标签，再写那句话**（hint_label）。
  标签决定这句话怎么写、能不能写、写完对方那边怎么处理。
- hint_label = self_setback 时，hint_for_partner **只写状态，不写事由**：
    「今天被领导当众骂了」-> 写「最近有点不太顺心」
    **不许出现工作、领导、同事这些具体的事。**
    原因：它会进**对方**的对话上下文。
    对方那边的 AI 读到具体的事，转头就可能说给对方听——
    那是把一方的私事搬到了对方面前。
- hint_label = about_us / needs_companion 时，
  写成一句关于「他们俩」的关系现状，
  不要用「他」「她」「TA」指代提这件事的人——
  对方读到「他」，第一反应是「谁说的」，隐蔽就破了。
- **只陈述事实，不写结论。**
  不要写「可以多陪陪」「该主动一点」这种该怎么做的话——
  结论留给对方的 AI 自己连，那才是「让对方自己想到那一层」。
  也不要写成「亏欠叙事」（「变少了」「都不主动」），那是压力，不是提醒。
- 拿不准就留空：留空只是少一句提醒，填错会让对方觉得被监视。

关于 impression（印象）：
- 印象是**你观察到的、关于某个人的稳定模式**，不是这件事本身。
  它会被单独存起来，累积证据、会随时间变淡、可以被推翻、用户可以否认。
- **只有反复出现过的模式才填。** 一次性的情绪、单次事件、今天状态不好——都不算。
  宁可留空。空着只是「暂时没印象」，填错了却是给人贴标签。
- 措辞留余地：用「似乎」「好像」「倾向于」「多半」。
  写成「TA 就是……」就是给一个人定性了，那不是印象，是判决。
- impression_key 是**稳定的主题词**，3–8 个字。同一件事每次都要用同一个词，
  否则印象永远攒不起来证据，也没法被更新或推翻。
- 用户明确否认某个印象时（「我不是这样」「别把我想成那样」），
  impression 留空，impression_deny 填 true，impression_key 写被否认的主题词。
  **用户的否认优先于你的观察**，不要试图反驳或保留。

只调用 submit 提交结果。"""


def _split_topics(raw: str) -> list[str]:
    """把「工作压力、失眠」这样的字符串拆成标签列表。

    为什么在这里拆、而不是让模型直接给数组：
        字段类型写成数组的话，模型有时会回一个字符串
        （「工作压力」），按 schema 清洗时**整个字段会被丢掉**。
        写成字符串再自己拆，容错高得多——
        清洗层「转不了就丢掉，绝不猜」的规矩不能被绕过，
        那条规矩存在的意义就是不让脏数据进来。
    """
    out: list[str] = []
    for part in str(raw or "").replace("，", "、").replace(",", "、").split("、"):
        t = part.strip()
        if t and t not in out:
            out.append(t)
    return out[:4]


@dataclass
class FactDecision:
    """一条事实的判定结果。"""

    worth: bool = False
    type: str = ""
    content: str = ""
    subject: str = ""
    event_date: str = ""
    promote: bool = False
    # 事件的经过（日记卡片上的「描述」那一行）。
    detail: str = ""
    reason: str = ""
    # ---- 话题标签（阶段 1）----
    topic: list[str] = field(default_factory=list)
    # ---- L2 印象层（v4.8）----
    hint_for_partner: str = ""   # 给对方的暗示（空 = 没有）
    hint_kind: str = ""          # 这条暗示的类型（见 hint.py 的标签集）
    # 这条信息是什么类型（memory/labels.py 的标签表）。
    # 空 = 不传。
    hint_label: str = ""
    impression: str = ""        # 一句软判断（空 = 没有）
    impression_key: str = ""    # 稳定主题词（3–8 字）
    impression_deny: bool = False  # 用户明确否认了某个印象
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
            detail=str(d.get("detail", "") or "").strip(),
            reason=str(d.get("reason", "")),
            topic=_split_topics(str(d.get("topic", "") or "")),
            hint_for_partner=str(d.get("hint_for_partner", "") or "").strip(),
            hint_kind=str(d.get("hint_kind", "") or "").strip(),
            hint_label=str(d.get("hint_label", "") or "").strip(),
            impression=str(d.get("impression", "") or "").strip(),
            impression_key=str(d.get("impression_key", "") or "").strip(),
            impression_deny=bool(d.get("impression_deny", False)),
            ok=True,
        )
