# -*- coding: utf-8 -*-
"""把私下说的话改写成对方能接收的一句话。

这是新定位里最关键的一步。用户对 AI 说的是「我心里的话」，
对方该收到的是「一份能接住的邀请」，不是「一份转述的抱怨」。

改写的四条规矩：
    1. 不照抄原话；
    2. 不指明是谁说的；
    3. 不评判对方、不替对方表态；
    4. 说成对方看了知道该做什么的样子。

为什么单独一个模块：
    回复那一轮的目标是「回应当下这句话」，
    改写的目标是「把一件事变成对方能接收的形式」——
    不同的任务、不同的提示词，硬塞在一起两边都做不好。
"""

from __future__ import annotations

from dataclasses import dataclass

from .channel import Channel, as_tool


RELAY_SCHEMA = {
    "type": "object",
    "properties": {
        "relay": {
            "type": "string",
            "description": "改写后可送达对方的一句话。1 句，口语化。",
        },
    },
    "required": ["relay"],
}

RELAY_SYSTEM = """你在帮一个人把「不好直接说的事」变成一句对方能接收的话。

输入是他私下对你说的话。他希望对方能感觉到被在意，
但不想让对方看见他当时的情绪原样，也不想让对方觉得被传话。

改写要求：
1. **不照抄原话**。原话里的具体抱怨、情绪强度、原句都不要搬过来。
2. **不指明是谁说的**。不要出现「他说」「她想」「他跟我抱怨」。
   写出来的话，对方听了只会觉得「这是有人想跟我说话」。
3. **不评判对方，不替对方表态**，不施压。
4. **说成对方能接住的样子**——对方看了知道该做什么，
   而不是知道「对方在生气」。
5. 口语化，1 句，不超过 30 字。

例子：
    原话：「他最近总不回消息，我有点难过，但又不好意思说。」
    改写：「最近有点想跟你说说话。」
    （不照抄、不指明来源、对方看了知道可以来找 TA 说话）

    原话：「下周三我想跟他去那家新开的餐厅，你帮我跟他说一声。」
    改写：「下周三想去那家新开的餐厅，要不要一起？」

实在改不出来就交空字符串——留空是安全的选择，照抄原话不是。

只调用 submit 提交。"""


@dataclass
class RelayDraft:
    """一次改写的产物。"""

    text: str = ""
    ok: bool = False
    reason: str = ""


class RelayWriter:
    """把私密原话改写成可送达的版本。"""

    def __init__(self, client, *, channel: Channel | None = None) -> None:
        self.client = client
        self.channel = channel or Channel(
            client, submit_tool=as_tool("submit", "提交改写", RELAY_SCHEMA))

    def write(self, raw: str, *, ctx=None) -> RelayDraft:
        if not (raw or "").strip():
            return RelayDraft(reason="原话为空")
        msgs = [
            {"role": "system", "content": RELAY_SYSTEM},
            {"role": "user", "content": f"他私下对你说的话：{raw}"},
        ]
        res = self.channel.submit(msgs, schema=RELAY_SCHEMA, purpose="relay",
                                  temperature=0.5, max_tokens=1200, ctx=ctx)
        if not res.ok or not isinstance(res.data, dict):
            return RelayDraft(reason=res.reason or "改写失败")
        text = str(res.data.get("relay", "")).strip()
        if not text:
            return RelayDraft(reason="模型没有给出可送达的版本")
        return RelayDraft(text=text, ok=True)
