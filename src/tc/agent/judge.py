# -*- coding: utf-8 -*-
"""模型判定：情绪状态、意图、以及「这句话值不值得记」。

这一层替代的是旧版的正则与词表。

旧版怎么做的：
    用 12 条正则去匹配「不想说了 / 别说了 / 算了 / 随便你 / 无所谓……」，
    命中就判定用户想结束对话；另有一份噪声词表决定哪些内容不值得记。

为什么必须换掉：
    1. 覆盖不了。中文里表达「我不想聊了」的方式远不止那 12 句——
       「今天就到这吧」「我先去洗澡」「有点累」「嗯」（配合语气），
       正则一个都拦不住。
    2. 误伤。「随便你」在吵架时是赌气，在其它语境里只是随口一说；
       「算了」也可能是「算了，这种做法挺有意思的」。
       正则一旦误判，AI 会突然闭嘴——用户觉得被抛弃，且没有任何日志能解释。
    3. 拦不住该拦的。用户说「我有点不想说这个」——没有一条正则命中。
    4. 它把「重要的行为决策」交给了最粗糙的实现。

现在的做法：
    一次模型调用，提交一份结构化判定。
    判定本身仍然由代码裁决（模型说 withdrawn 才 withdrawn），
    但「用户到底想不想继续」由能读懂语义的模型来回答。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .channel import Channel, as_tool


MOOD_SCHEMA = {
    "type": "object",
    "properties": {
        "state": {
            "type": "string",
            "enum": ["neutral", "escalated", "withdrawn"],
            "description": "neutral=正常交流；escalated=情绪明显升高；"
                           "withdrawn=用户想结束这段对话或不再继续这个话题",
        },
        "valence": {"type": "number", "description": "-1 到 1，越负越消极"},
        "intensity": {"type": "number", "description": "0 到 1，越高越激烈"},
        "wants_continue": {"type": "boolean",
                           "description": "用户是否还想继续聊下去"},
        "exit_intent": {"type": "boolean",
                        "description": "是否表达了「先不说了 / 别理我」这类停止意图"},
        "addressing_partner": {"type": "boolean",
                               "description": "这句话是在对伴侣说，还是在对自己/对 AI 说"},
        "reason": {"type": "string", "description": "一句话说明判断依据"},
    },
    "required": ["state", "valence", "intensity", "wants_continue",
                 "exit_intent", "addressing_partner", "reason"],
}

MOOD_SYSTEM = """你是一个关系辅助型 AI 中间伴侣的「情绪观察员」。
你的任务不是安慰用户，而是**准确读出**用户这句话里的状态，供上层决定怎么回应。

判断 withdrawn（想结束）时，把两种情况分开，别混：
(a) 用户**明说了要停**——「不说了」「不想说了」「别说了」「算了不说了」
    「我先不聊了」「先这样吧」——这是字面意思，判 withdrawn。
    这不是猜测，是照抄。
(b) 你**拿不准**——疲惫、低落、赌气、抱怨伴侣、反问、沉默，
    以及单独的「算了」「随便你」（在吵架里可能是赌气，在别的语境里只是随口一说）。
    这些判 neutral。
两边的代价是对称的：把 (b) 误判成 withdrawn，AI 会突然不回应，用户觉得被抛弃；
把 (a) 误判成 neutral，AI 会在用户想停的时候继续追问。
所以 (a) 判 withdrawn，(b) 判 neutral——**别因为怕误判就把明说的话也往 neutral 上靠。**

state 的含义：
- neutral：正常交流（分享、提问、抱怨但仍在互动）
- escalated：情绪明显升高（激烈、指责、情绪外溢），但仍在对话里
- withdrawn：想停止这段对话

addressing_partner：这句话是在对伴侣说话（哪怕伴侣不在场），还是在对自己说、对 AI 说。
注意区分「我今天很累」（对自己）和「你怎么又这样」（对伴侣）。

只调用 submit 提交判定结果。"""


@dataclass
class Judgement:
    """一次判定的结果。"""

    state: str = "neutral"
    valence: float = 0.0
    intensity: float = 0.0
    wants_continue: bool = True
    exit_intent: bool = False
    addressing_partner: bool = False
    reason: str = ""
    ok: bool = False          # 判定是否成功（失败时按中性处理）

    @property
    def withdrawn(self) -> bool:
        return self.state == "withdrawn"

    @property
    def escalated(self) -> bool:
        return self.state == "escalated"

    @classmethod
    def neutral(cls, reason: str = "判定失败，落中性") -> "Judgement":
        """判定失败时的兜底：落中性。

        落中性意味着「按正常继续处理」——
        既不误判成退出（用户突然被冷落），也不误判成高情绪（过度共情）。
        这是两个方向的错误里后果较轻的一个。
        """
        return cls(state="neutral", reason=reason, ok=False)


class Judge:
    """模型判定器。"""

    def __init__(self, client, *, channel: Channel | None = None) -> None:
        self.client = client
        self.channel = channel or Channel(
            client, submit_tool=as_tool("submit", "提交判定结果", MOOD_SCHEMA))

    def mood(self, message: str, *, ctx=None, history: list[dict] | None = None,
             purpose: str = "judge") -> Judgement:
        """判定一句话的情绪状态。"""
        msgs: list[dict[str, Any]] = [
            {"role": "system", "content": MOOD_SYSTEM},
        ]
        for h in (history or [])[-4:]:
            msgs.append({"role": h.get("role", "user"),
                         "content": str(h.get("content", ""))})
        msgs.append({"role": "user", "content": message})

        # 推理模型的思维链和结果共用 max_tokens。
        # 400 会截断在思维链里——判定结果一个字都没产出，
        # 而判定失败会落中性（用户想结束对话时不会被正确收手）。
        res = self.channel.submit(msgs, schema=MOOD_SCHEMA, purpose=purpose,
                                  temperature=0.0, max_tokens=1200, ctx=ctx)
        if not res.ok or not isinstance(res.data, dict):
            return Judgement.neutral(res.reason or "判定不可用")

        d = res.data
        state = d.get("state") or "neutral"
        if state not in ("neutral", "escalated", "withdrawn"):
            state = "neutral"
        exit_intent = bool(d.get("exit_intent", False))
        wants = bool(d.get("wants_continue", True))

        # 交叉校验：模型说「想继续」但同时说「有退出意图」，是自相矛盾的。
        # 矛盾时以退出意图为准——宁可少说一句话，也不要在用户想停时追问。
        if exit_intent:
            wants = False
        if state == "withdrawn" and not exit_intent and wants:
            # 说 withdrawn 但没有退出意图、还想继续 —— 判据不足，按 neutral 处理
            state = "neutral"

        return Judgement(
            state=state,
            valence=_num(d.get("valence")),
            intensity=_num(d.get("intensity")),
            wants_continue=wants,
            exit_intent=exit_intent,
            addressing_partner=bool(d.get("addressing_partner", False)),
            reason=str(d.get("reason", "")),
            ok=True,
        )


def _num(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    return max(-1.0, min(1.0, f)) if abs(f) <= 1.0 else f
