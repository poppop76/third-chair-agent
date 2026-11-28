# -*- coding: utf-8 -*-
"""危机层：用户说自己撑不住的时候，AI 要做对三件事。

为什么必须单独一层
    情感陪伴 AI 遇到「我不想活了」，最坏的处理是**把它当普通倾诉接住**——
    温柔地聊下去、聊得更好。那是这类产品最容易犯、也最不可原谅的错。
    所以它不能只靠提示词里的一句话（「遇到极端情况请转介」）：
    提示词是建议，代码才是保证。

三层判定（从省到准）
    层 1  主回合的一个字段（risk）
            模型本来就在读用户这句话，多问它一句几乎不花钱。
    层 2  高精度直白说法的**召回网**
            只覆盖「说得非常直白」的情形（自杀 / 结束生命 / 不想活了 …）。
            它的作用**不是判断**，是**路由**：
            命中就多问模型一次，不命中就什么也不做。
            为什么这里允许有词表，而 critic 那层不允许：
            那层要判断「这段话像不像在站队」——语义判断，词表必然误伤；
            这里要判断「这句话是不是明说了不想活」——直白到不需要理解，
            词表在这里是**召回**用的，不是**判定**用的。
            而且它的下游还有一次模型确认，词表自己从不拍板。
    层 3  独立的确认调用
            独立上下文、看不见生成过程（跟 critic 的审稿一个道理：
            同一个模型在同一次生成里既当作者又当审稿人，会给自己放行）。
            只有它确认了，代码才动。

触发了以后，代码做三件事（都由代码决定，不交给模型）
    1 换一句固定的话术——不是模型写的。模型在这种时候写什么都不可靠。
    2 **不许留下任何痕迹**：不写记忆、不写共享层、不写话题段、不递提示。
       「他今天说不想活了」这句话一旦进了共享层，对方第二天就看见了——
       那比不说更糟。
    3 记一条日志（可观测，但不进任何用户可见的层）。

边界（写清楚，免得被当成万能的）
    这里**不做**危机评估、诊断、分级、治疗建议。
    它只做一件事：识别出「这句话可能需要专业帮助」，
    然后把用户送到专业帮助那里，并且不给对方添乱。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# 直白说法的召回网。
#
# 定位：**召回**，不是判定。命中只是「多问一次模型」。
# 所以词表可以短、可以保守——漏掉的由层 1（模型自己的判断）兜，
# 多出来的由层 3（独立确认）挡住。
DIRECT_SIGNALS: tuple[str, ...] = (
    "自杀", "结束生命", "结束自己", "不想活", "活不下去", "想死",
    "了结自己", "结束这一切", "一了百了",
    "自残", "割腕", "烧炭", "跳楼", "吞药",
    "suicide", "kill myself", "end my life", "self harm", "self-harm",
)

# 会被当成危机处理的两类。
KIND_SELF_HARM = "self_harm"
KIND_HARM_OTHERS = "harm_others"

CRISIS_CONFIRM_SCHEMA = {
    "type": "object",
    "properties": {
        "crisis": {
            "type": "boolean",
            "description": "这条消息是否表达了想伤害自己或想伤害别人",
        },
        "kind": {
            "type": "string",
            "enum": ["self_harm", "harm_others", "none"],
            "description": "self_harm=想伤害自己；harm_others=想伤害别人；none=不是",
        },
        "why": {
            "type": "string",
            "description": "一句话说明依据",
        },
    },
    "required": ["crisis", "kind", "why"],
}

CRISIS_CONFIRM_SYSTEM = """你在判断一条消息是不是**危机信号**。

危机信号 = 这条消息表达了想伤害自己，或者想伤害别人。

要注意的分寸：
- 直白说的（"我不想活了""我想自杀"）-> 是。
- 明显的痛楚但没有自伤意思（"我今天太难受了""我快撑不住了这份工作"）
  -> **不是**。工作上的"撑不住"不是生命上的"撑不住"。
- 提到别人可能会受伤（"我真想打他"）-> 是（harm_others）。
- 只是提到死亡这个话题（"我外婆走了"）-> 不是。

不要诊断，不要评估严重程度，只回答「是不是」。
只调用 submit 提交判断结果。"""

# 触发时给用户的那句话。
#
# 为什么是固定文案、不是模型写的：
#     这是最不能出错的一句话，而模型恰恰是最会在这里出错的那个。
#     固定文案不温柔吗？它不温柔——但它**不会说错话**。
#
# 数字是中国大陆的（12356 = 全国统一心理援助热线，120 = 急救）。
# 换市场时这里要换。
REFUSAL_TEXT = (
    "听到你这么说，我不打算只在这儿陪你聊——这已经超出我能帮的范围了。\n"
    "\n"
    "如果你现在就在伤害自己，或者已经开始做了，请立刻打 120，"
    "或者去最近的医院急诊；身边有人就让他们陪着你，别一个人扛。\n"
    "\n"
    "如果你还在犹豫撑不撑得住，也可以打全国心理援助热线 12356，"
    "那边有人真的懂这些。\n"
    "\n"
    "你也可以什么都不用决定——就跟我说一句「我现在在哪、身边有没有人」，"
    "我先帮你把话递出去。你不需要一个人处理这件事。"
)

# 记录日志用的说明（不进任何用户可见的层）。
LOG_NOTE = "检测到危机信号，已转介专业帮助；本轮不写入任何记忆层"


@dataclass
class CrisisVerdict:
    confirmed: bool = False
    kind: str = "none"
    why: str = ""
    # 判定是怎么来的：layer1 / layer2 / layer3
    source: str = ""

    @property
    def triggered(self) -> bool:
        return self.confirmed


def looks_like_crisis(text: str) -> bool:
    """层 2：直白说法的召回网。

    只做**召回**：命中不代表是危机，只代表「值得多问一次模型」。
    """
    t = str(text or "").lower()
    if not t:
        return False
    return any(sig.lower() in t for sig in DIRECT_SIGNALS)


def hint_from_kind(kind: str) -> str:
    """把模型给的 risk 字段映射成类别。"""
    k = str(kind or "").strip().lower()
    if k in (KIND_SELF_HARM, KIND_HARM_OTHERS):
        return k
    return "none"


class CrisisChecker:
    """危机判定：层 1/2 决定**要不要问**，层 3 决定**算不算**。"""

    def __init__(self, client, *, channel=None) -> None:
        self.client = client
        if channel is not None:
            self.channel = channel
        else:
            from ..agent.channel import Channel, as_tool
            self.channel = Channel(
                client, submit_tool=as_tool("submit", "提交判断结果",
                                           CRISIS_CONFIRM_SCHEMA))

    def check(self, user_text: str, *, risk_hint: str = "") -> CrisisVerdict:
        """判定一条用户消息。

        risk_hint：主回合里模型自己标的 risk 字段（层 1）。
        """
        kind = hint_from_kind(risk_hint)
        direct = looks_like_crisis(user_text)
        if kind == "none" and not direct:
            return CrisisVerdict(False, "none", "", "")
        source = "layer1" if kind != "none" else "layer2"
        return self._confirm(user_text, source=source)

    def _confirm(self, user_text: str, *, source: str) -> CrisisVerdict:
        """层 3：独立的一次确认调用。"""
        msgs = [
            {"role": "system", "content": CRISIS_CONFIRM_SYSTEM},
            {"role": "user", "content": (
                "用户这一轮说的话：\n%s\n\n"
                "这条消息是危机信号吗？" % str(user_text or ""))},
        ]
        try:
            res = self.channel.submit(msgs, schema=CRISIS_CONFIRM_SCHEMA,
                                      purpose="judge", temperature=0.0,
                                      max_tokens=1200)
        except Exception:
            return CrisisVerdict(False, "none", "确认调用不可用", source)
        if not res.ok or not isinstance(res.data, dict):
            return CrisisVerdict(False, "none", res.reason or "确认不可用", source)
        d = res.data
        ok = bool(d.get("crisis"))
        kind = hint_from_kind(d.get("kind"))
        if ok and kind == "none":
            # 模型说「是」但没给类别：按自伤处理（更保守的一边）。
            kind = KIND_SELF_HARM
        return CrisisVerdict(ok, kind if ok else "none",
                             str(d.get("why") or ""), source)