# -*- coding: utf-8 -*-
"""把「想提醒对方的那件事」写成一句对方那边 AI 能用的提示。

为什么单独一个模块（而不是让记忆提取器顺手写）：
    记忆提取器那份提示词的主任务是「判断要不要记住」，
    「顺手写一句给别人的提示」是**副业**。
    实测副业的结果不稳：
        有时写成「最近或许可以多留些时间待在一起」（能用），
        有时写成「对方似乎希望两个人能多待在一起，只是还没说出口」
        ——第三人称指代提这件事的人，审稿直接拦下；
        有时把原话的失落原样搬过去，也被拦下。

    所以这里给它一个**专门的提示词**，
    并且在示例里把「好的写法」摆出来。
    提取器那一版当**草稿**用，审稿不过就到这里重写。

这个模块和 relay.py 是兄弟：都是「把私事改写成对方能接的形式」，
区别在于——
    relay：改写给对方**看**（第二人称、一句邀请）。
    hint：改写给对方**的 AI 看**（关于关系现状的一句陈述）。
"""

from __future__ import annotations

from dataclasses import dataclass

from .channel import Channel, as_tool


HINT_SCHEMA = {
    "type": "object",
    "properties": {
        "hint": {
            "type": "string",
            "description": "一句提示。1 句，口语化，不超过 30 字。",
        },
    },
    "required": ["hint"],
}

HINT_SYSTEM = """你在写一句**给对方的 AI 看的小提示**。

背景：
    一个人私下对 AI 说了件事。AI 判断出：
    这件事**与对方有关**，而且**对方不知道可能会吃亏**
    （比如「最近有点想他多陪陪」「答应周末一起去看展但还没订位」）。
    现在你要把它写成一句**提示**。

提示是什么：
    这句话**不会**送到对方眼前。
    对方的 AI 会在合适的时候**自然地顺着提一句**，让对方自己想到那一层。
    所以它是写给**对方的 AI** 读的，不是写给对方看的。

**最要紧的一条：提示只陈述事实，不写结论。**
    结论由对方的 AI 自己连——那才是「让对方自己想到那一层」。
    所以提示里**不能出现该怎么做**：
        不写「可以多陪陪彼此」「你得主动一点」「该多关心一下」
        不写「他最近都不怎么理你了」
    只写一件**客观存在的事**，让对方的 AI 有东西可以接。

写法要求：

1. 最好指向一件**说好过、但还没定下来的事**。
   例子：
     - 「上周说好的那家店，最近好像一直没定下来。」
     - 「说好的周末那场展，票好像还没买。」
   这种写法点到了那件事，又不像在提要求。

2. **不要写成对对方的要求或指责**。
   不出现「你应该…」「你都不主动找我」「你怎么这么久不找我」。
   陈述关系现状是**可以**的（「最近相处的时间好像少了一些」）——
   只要不是把它写成对对方的追责。

3. **不要祈使句**。不出现「应该」「要」「得」「多陪陪」。

4. **不要出现「他」「她」「TA」「对方似乎」「他说的」**。
   对方读到会问「谁说的」——隐蔽就破了。
   要用「你们」这种指双方的说法。

5. **不搬原话里的情绪**。
   原话里的失落、抱怨、指责不要搬过来；
   留**事实**（日子、地点、要做的事本身）是可以的。

6. 口语化，1 句，不超过 30 字。

实在写不出来就交空字符串——留空是安全的选择，写歪了不是。

只调用 submit 提交。"""


@dataclass
class HintDraft:
    """一次提示改写的产物。"""

    text: str = ""
    ok: bool = False
    reason: str = ""


class HintWriter:
    """把「想提醒对方的那件事」写成一句提示。"""

    def __init__(self, client, *, channel: Channel | None = None) -> None:
        self.client = client
        self.channel = channel or Channel(
            client, submit_tool=as_tool("submit", "提交提示", HINT_SCHEMA))

    def write(self, *, topic: str, raw: str, ctx=None) -> HintDraft:
        """写一条提示。

        topic 是「大概要围绕什么事」（提取器给的草稿），
        raw 是对方私下说的原话（只用来理解语境，**不要照抄**）。
        """
        topic = (topic or "").strip()
        raw = (raw or "").strip()
        if not topic and not raw:
            return HintDraft(reason="没有可写的内容")
        msgs = [
            {"role": "system", "content": HINT_SYSTEM},
            {"role": "user", "content": (
                f"私下说的原话（**不要照抄，也不要带情绪**）：\n{raw}\n\n"
                f"大概要围绕的事：{topic}\n\n"
                "写一句提示。")},
        ]
        res = self.channel.submit(msgs, schema=HINT_SCHEMA, purpose="hint",
                                  temperature=0.5, max_tokens=800, ctx=ctx)
        if not res.ok or not isinstance(res.data, dict):
            return HintDraft(reason=res.reason or "改写失败")
        text = str(res.data.get("hint", "")).strip()
        if not text:
            return HintDraft(reason="模型没有给出提示")
        return HintDraft(text=text, ok=True)