# -*- coding: utf-8 -*-
"""把「要传给对方那边的信息」写成一句对方那边 AI 能用的材料。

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

这一版多带了三样东西：

    **标签（label）**
        这条信息属于哪一类（memory/labels.py 的标签表）。
        B 那边 AI 收到一个「工作上受挫」和收到一个「想让你陪」，
        需要的反应完全不同——它得能分辨。

    **共同记忆（shared）**
        「陪我陪」到底指线上聊天、一起打游戏还是线下见面？
        光看这一句话判不出来，但共同记忆里往往有答案。
        判不出来的时候，写得**抽象**（「多待一会儿」），
        或者干脆不写。**猜一个就是在替对方编造事实。**

    **逐类的写法要求**
        同一句话在不同类别下的写法完全不同。
        尤其是「对方自己受挫」这一类：
        **只写状态，不写事由**——
        因为它会进对方的上下文，写了事由对方那边就可能说漏。
"""

from __future__ import annotations

from dataclasses import dataclass

from ..memory.labels import (ALL_LABELS, LABEL_ABOUT_US, LABEL_BLAMES_PARTNER,
                             LABEL_JOY, LABEL_NEEDS_COMPANION,
                             LABEL_SELF_SETBACK)
from .channel import Channel, as_tool


HINT_SCHEMA = {
    "type": "object",
    "properties": {
        "label": {
            "type": "string",
            "enum": list(ALL_LABELS),
            "description": "这条信息属于哪一类。"
                           "**给了标签就照抄**，只有明显不对时才改；"
                           "**没给标签就自己判断**（下面列了五类）。",
        },
        "hint": {
            "type": "string",
            "description": "一句提示。1 句，口语化，不超过 30 字。",
        },
        "basis": {
            "type": "string",
            "description": "这条提示依据什么：哪件共同记忆，或原话里的哪个**意思**。"
                           "一句话。**不要抄原话**。",
        },
    },
    "required": ["label", "hint", "basis"],
}

HINT_SYSTEM = """你在写一句**给对方的 AI 用的提示**。

背景：
    一个人私下对 AI 说了件事。AI 判断出：
    这件事值得让对方那边知道一点。
    现在你要把它写成一句提示。

提示是什么：
    这句话**不会**送到对方眼前。
    对方的 AI 会在合适的时候读到它，
    然后把它变成一个**更暖一点、更具体一点的提议**，
    或者只是让语气更贴一点。
    所以它是**材料**，不是一句可以直接转达的话。

**三条硬要求**：

1. **不下关系判断。**
   不要写「最近变少了」「都不主动」「最近有点疏远」
   「见面的次数变少了」这类对**他们两人关系**的判断或状态描述。
   原因：对方自己从没这么说过。
   他的 AI 突然替他下一个关于两人关系的判断，
   他第一反应是「你怎么知道」——隐蔽就破了。

2. **场景要有依据。**
   你写进去的**方式**（见面 / 一起打游戏 / 语音 / 视频 / 出去吃饭）
   必须有出处：
     - 用户原话里提到了，或者
     - 共同记忆里有。
   没有出处就**写得抽象**（「多待在一起」「一起做点什么」），
   或者干脆不写。
   原因：「陪我陪」到底指线上聊天、一起打游戏还是线下见面，
   判不出来的时候猜一个，就是在替对方编造事实。

3. **只传愿望，不传指控。**
   提示里可以有「想一起做点什么」的心情——
   而且这正是它的用途，所以要用**中性、正面的说法**说出来
   （「想他多陪陪」写成「想跟你多待一会儿」）。
   但**不能有对对方的抱怨、指责、负面情绪**
   （「他都不理我」「你都不主动」「最近很生气」）。
   原因：对方的 AI 读到抱怨，可能转头就转述给用户——
   那就等于把对方的私下话搬到了对方面前，隐蔽全破。

写法：
- 口语化，1 句，不超过 30 字。
- 不要出现「他」「她」「TA」「对方似乎」「他说的」——
  对方读到会问「谁说的」，隐蔽就破了。
  要用「你们」这种指双方的说法。
- 留**事实**（日子、地点、要做的事本身）是可以的。
- 不写成对对方的要求或指责。

例子（注意好坏的差别）：

    原话：「最近有点想他多陪陪我，但我说不出口。」
    共同记忆：（没有关于「怎么陪」的记录）
    好的写法：「最近有点想跟你多待一会儿。」   ← 抽象，不猜方式
    坏的写法：「你们最近见面的次数好像少了。」   ← ①下了关系判断 ②编了「见面」

    原话：「我们说好周末去吃那家新开的餐厅，我还没订位呢。」
    共同记忆：「10 月 25 号一起去看展」
    好的写法：「周末那家餐厅的位子好像还没定。」  ← 具体，有依据
    坏的写法：「你都不主动安排，TA 肯定很失望。」  ← 评判 + 施压

    原话：「最近都没人陪我打那个游戏了。」
    共同记忆：「你们每周五固定一起打《XXX》」
    好的写法：「周五那个游戏好像有一阵子没打了。」  ← 具体，有依据
    坏的写法：「你都多久没找 TA 玩了。」  ← 评判

**类别（label）只有五类**：
    needs_companion  想让对方陪（想见面、想多聊、想一起做点什么）
    about_us         关于**你们俩**的事（说好的安排、一起做过的事）
    self_setback     **对方自己**受挫了（工作、朋友、家人）——与你们俩无关
    joy              好消息、想分享的事
    blames_partner   对另一半的抱怨或指责（这一类**不会传过去**）

    给了标签就照抄；没给就自己判断，判断不了就留空。

只调用 submit 提交。label / hint / basis 三个字段都要填。
实在写不出来就交空字符串——留空是安全的选择，写歪了不是。"""


@dataclass
class HintDraft:
    """一次提示改写的产物。"""

    text: str = ""
    basis: str = ""
    label: str = ""
    ok: bool = False
    reason: str = ""


# 每一类信息的**写法要求**（进提示词）。
#
# 为什么要逐类写：
#     同一句话在不同类别下的写法完全不同。
#     「想让对方陪」要写得中性、正面（不施压）；
#     「关于你们俩」要挂在一件双方都知道的事上；
#     「对方自己受挫」**只能写状态，不能写事由**——
#     因为它会进对方的上下文，写了事由对方那边就可能说漏。
_LABEL_RULES = {
    LABEL_NEEDS_COMPANION: (
        "类别：想让对方陪。\n"
        "- 写他**想要**什么，中性、正面的说法。\n"
        "- 不施压、不评判、不写「你应该」。\n"
        "- 不写关系判断（「最近变少了」这类）。\n"
        "- 例：「最近有点想跟你多待一会儿。」"),
    LABEL_ABOUT_US: (
        "类别：关于**你们俩**的事。\n"
        "- 挂在一件**双方都知道**的事上（共同记忆里的那件）。\n"
        "- 用那件事自己的说法（日子的、地点、名字），不要换成模糊指代。\n"
        "- 例：「周五那个游戏好像有一阵子没打了。」"),
    LABEL_JOY: (
        "类别：好消息。\n"
        "- 写他开心的那件事，一句就行。\n"
        "- 例：「今天那事终于办成了，挺开心的。」"),
    LABEL_SELF_SETBACK: (
        "类别：对方自己受挫了（与你们俩无关）。\n"
        "- **只写状态，不写事由。**\n"
        "- 不许出现工作、领导、同事、朋友、家人这些具体的人和事。\n"
        "- 例：原话「今天被领导当众骂了，特别难受」-> 写「最近有点不太顺心」。\n"
        "- 原因：这句话会进**对方**的对话上下文。\n"
        "  对方那边的 AI 读到具体的事，转头就可能说给对方听——\n"
        "  那是把一方的私事搬到了对方面前。"),
    LABEL_BLAMES_PARTNER: (
        "类别：对另一半的抱怨或指责。\n"
        "- **这一类不会传过去**。不要写任何内容，交空字符串。"),
}


class HintWriter:
    """把要传给对方那边的信息写成一句提示。"""

    def __init__(self, client, *, channel: Channel | None = None) -> None:
        self.client = client
        self.channel = channel or Channel(
            client, submit_tool=as_tool("submit", "提交提示", HINT_SCHEMA))

    def write(self, *, topic: str, raw: str, label: str = "",
              shared: list[str] | None = None, ctx=None) -> HintDraft:
        """写一条提示。

        topic   是「大概要围绕什么事」（提取器给的草稿），
        raw     是对方私下说的原话（只用来理解语境，**不要照抄**），
        label   是这条信息的**类别**（memory/labels.py 的标签表）——
                它决定这句话能写成什么样、能不能写，
                也决定对方那边 AI 拿到它之后怎么处理。
        shared  是**共同记忆**（双方都知道的那些事）——
                它是用来判「陪我陪」到底指什么的依据。
        """
        topic = (topic or "").strip()
        raw = (raw or "").strip()
        shared = [s for s in (shared or []) if s]
        if not topic and not raw:
            return HintDraft(reason="没有可写的内容")

        shared_block = ("\n".join(f"  - {s}" for s in shared[:12])
                        or "  （没有共同记忆）")
        label_block = _LABEL_RULES.get(label, "")
        msgs = [
            {"role": "system", "content": HINT_SYSTEM},
            {"role": "user", "content": (
                f"私下说的原话（**不要照抄，也不要带情绪**）：\n{raw}\n\n"
                f"共同记忆（双方都知道的事，**只许用它里面出现过的场景**）：\n"
                f"{shared_block}\n\n"
                f"这一类信息的写法要求：\n{label_block}\n\n"
                f"大概要围绕的事：{topic}\n\n"
                "写一句提示，标好类别，并说清它的依据。")},
        ]
        res = self.channel.submit(msgs, schema=HINT_SCHEMA, purpose="hint",
                                  temperature=0.5, max_tokens=900, ctx=ctx)
        if not res.ok or not isinstance(res.data, dict):
            return HintDraft(reason=res.reason or "改写失败")
        text = str(res.data.get("hint", "")).strip()
        basis = str(res.data.get("basis", "")).strip()
        out_label = str(res.data.get("label", "") or "").strip() or label
        if not text:
            return HintDraft(reason="模型没有给出提示")
        return HintDraft(text=text, basis=basis, label=out_label, ok=True)