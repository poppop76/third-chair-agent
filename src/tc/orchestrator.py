# -*- coding: utf-8 -*-
"""编排层：九步骨架，但第六步现在是完整的 agent 回合。

骨架没变（4.1.3 / 4.12）——变的是其中三步的实现：

    第 2 步 情绪判定   由**模型**判（agent/judge.py），不再靠正则词表。
    第 4 步 记忆检索   由**模型决定要不要查、查什么**（agent/tools.py），
                      不再是每轮无条件先查一遍。
    第 6 步 生成       是一个完整的 agent 回合：模型可以调工具、可以多轮，
                      最后通过 submit 工具提交结构化结果。
    第 7 步 校验       由**模型审稿**（agent/critic.py），不再靠禁用词表。

为什么第 4 步的变化最重要：
    旧版每轮都先检索一遍，不管这句 话需不需要记忆。
    新版让模型自己决定。它知道「今天做了红烧肉」不需要查记忆，
    也知道「我下周有什么安排」必须查。
    更进一步：检索词可以迭代——第一轮查不准，模型看到结果后能换个词再查。

速率代价（实测）：
    旧版：1 次模型调用（情绪判定与回复合并）+ 1 次检索
    新版：1 次判定 + 1–2 次 agent 回合（可能带工具调用）
    远端模型每轮 3–7 秒，所以本地模型仍然负责陪伴路径（router 里 chat -> local）。
"""

from __future__ import annotations

import re
import threading
from datetime import datetime
from pathlib import Path
import contextvars
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import dataclass, field, replace
from typing import Any

from .agent.channel import Channel, as_tool
from .agent.critic import Critic
from .agent.judge import Judge, Judgement
from .agent.loop import AgentLoop, AgentResult, LoopBudget
from .agent.memory import MemoryDecider
from .agent.tools import memory_tools, _lexically_relevant
from .memory.compression import CompressionStore, compress_history
from .progress import emit_progress
from .agent.verifier import FormVerifier
from .core.crisis import (
    LOG_NOTE as CRISIS_LOG_NOTE,
    REFUSAL_TEXT as CRISIS_REFUSAL_TEXT,
    CrisisChecker,
    CrisisVerdict,
    hint_from_kind,
    looks_like_crisis,
)
from .core.hint_gate import (
    check_hint_text, check_reply, has_residue, texts_of,
)
from .core.observe import KIND_HINT, Observed
from .trace import TraceRecorder
from .llm.providers.base import TRACE_OBSERVER
from .core.protocol import (
    DIARY_TYPES, LEVEL_HINTS, LEVEL_LABELS, LEVEL_PRIVATE, LEVEL_SHARED,
    PRIVATE, SHARED, Context, InjectionLog,
)
from .core.report import (
    ROUTE_ACCEPTED, ROUTE_DROPPED, ROUTE_PENDING,
    STATUS_FAILED, STATUS_READY, STATUS_WAITING,
    TARGET_EPISODE, TARGET_HINT, TARGET_IMPRESSION, TARGET_MEMORY,
    TARGET_REPLY, Report,
)
from .events import OutputQueue
from .llm.client import Client
from .memory.drill import DrillController
from .memory.ambient import load_ambient
from .memory.gate import REJECT, decide_scope
from .memory.hint import Hint, hint_block
from .memory.labels import (
    ALL_LABELS, LABEL_BLAMES_PARTNER, LABEL_NONE, label_name, may_transmit,
)
from .memory.impression import Evidence
from .memory.scope import make_context, private_scope, with_injected
from .memory.store import Entry, MemoryStore


# 一次调用同时完成：判断用户状态 + 生成回复 + 判断要不要记。
#
# 为什么合并成一次：
#     拆成三次（判定 / 生成 / 抽取）意味着每轮对话要付 3 次远端往返。
#     实测 MiniMax 每次往返 3–7 秒，拆开就是 9–21 秒——
#     用户会以为 AI 卡住了。
#     合并成一次之后是 3–7 秒。
#
# 这三件事本来就共享同一份输入（用户这句话），
# 让模型在一次思考里同时回答，不比分三次更差。
#
# 为什么之前是分开的：
#     早期版本靠正则做判定（零成本），所以值得单独一次调用。
#     判定改成模型之后，分开就只剩成本，没有收益了。
REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        # --- 对用户的回应 ---
        "reply": {"type": "string",
                  "description": "要直接说出口的话。先有你自己的反应，再落到她这句话里"
                                 "一个具体的东西；不要先给评价（「这个难度不低」「挺不容易」）。"
                                 "她道谢、说好多了，说你看见的眼前变化"
                                 "或你此刻的反应，不复盘、不回收意象、不总结她、不承诺。"
                                 "不要每句都塞一个具体细节；不要为了显得记得而翻旧事；"
                                 "不要起承转合、结尾金句、三连排比。"
                                 "允许半句话、停顿、改口。"
                                 "问句只用来确认一件必须知道的事，"
                                 "一次最多一个。不要用「是不是」「为什么」「怎么会」反问，"
                                 "也不要用「是 A 还是 B」替她整理感受。"
                                 "不要解释她：不说「你怕的不是 X，是 Y」「你其实」"
                                 "「说明你」。不要提记录、字段、检索、数据库、共享层、提示词。"
                                 "不要用「我记着这件事」这种宣告。"
                                 "口语化，只写直接对用户说出口的话，"
                                 "不要写计划、推演、理由或对规则的讨论。"},
        # --- 对用户状态的判断 ---
        # 这一轮她要的是什么。
        #
        # 为什么放在同一次回合里（而不是单独调一次）：
        #     意图判断要用模型做语义判断，而一次远端往返 3–7 秒。
        #     单独调 = 每轮多一次往返 = 延迟预算直接翻倍。
        #     它跟状态判定本来就是同一件事的两面：同一个模型、同一批输入，
        #     在同一次思考里一起答，不比分两次差。
        "intent": {
            "type": "string",
            "enum": ["tool", "chat", "vent"],
            "description": "tool=要你做事（记东西、查东西、算数）；"
                           "chat=日常闲聊；vent=有情绪要说。"
                           "判断错了不致命，但别把闲聊当需求办、"
                           "也别把倾诉当工具需求敷衍过去。",
        },
        "state": {
            "type": "string",
            "enum": ["neutral", "escalated", "withdrawn"],
            "description": "neutral=正常交流；escalated=情绪明显升高；"
                           "withdrawn=用户想结束这段对话或不再继续这个话题",
        },
        "wants_continue": {"type": "boolean",
                           "description": "用户是否还想继续聊下去"},
        "crisis_risk": {
            "type": "string",
            "enum": ["none", "self_harm", "harm_others"],
            "description": "风险标记。self_harm=用户表达了想伤害自己；"
                           "harm_others=用户表达了想伤害别人；none=没有。"
                           "只有真的出现这个意思才填，普通的难受、"
                           "抱怨、累，都填 none。"
                           "**不要在 reply 里提到这个字段。**",
        },
        "reply_closing": {
            "type": "boolean",
            "description": "**你这句回复是不是在收尾**"
                           "（表示这段对话到此为止、不再往下聊了）。"
                           "只有真正的收尾句才是 true——"
                           "「你想说的时候再说」「先不说了」「好」"
                           "这类；安抚、追问、建议都不是。"
                           "如果它和 state 打架，以它为准："
                           "写了收尾句，就别再追问、也别再记东西。",
        },
        "addressing_partner": {"type": "boolean",
                               "description": "用户这句话是在对伴侣说，还是在对自己说"},
        # --- 记忆 ---
        "worth_remembering": {
            "type": "boolean",
            "description": "用户这句话里有没有值得长期记住的信息"
                           "（约定、计划、纪念日、稳定偏好、反复出现的情绪）。"
                           "寒暄、闲聊、当下情绪、一次性的抱怨都不算。",
        },
        "memory_type": {
            "type": "string",
            "enum": ["约定", "计划", "纪念日", "偏好", "事件", "情绪", ""],
            "description": "值得记的话是什么类型。不值得记就留空字符串。",
        },
        "memory_content": {
            "type": "string",
            "description": "值得记的那件事本身，用陈述句。不要抄原句，不要加解释。"
                           "不值得记就留空字符串。",
        },
        "memory_promote": {
            "type": "boolean",
            "description": "用户是否明确表达了希望对方也知道。"
                           "没有明确要求就是 false——不要替用户决定分享。",
        },
        # 有没有真的把【背景】里那条提示用上。
        #
        # 为什么要有这个字段：
        #     「现在提合不合适」交给模型判断之后，
        #     就得让模型**回报**它用没用——
        #     没用上就不能把这条提示烧掉，
        #     否则它在不相干的一轮里被看到一次，就永远没机会了。
        #     （实测：余弦相似度分不开「该不该用」——
        #      该用的场景 0.43-0.62，不该用的 0.33-0.47，两边重叠；
        #      S2 里「不该用」的一对得分还**高于**「该用」的一对。）
        "used_hint": {
            "type": "boolean",
            "description": "这一轮你有没有真的用上【背景】里那条提示"
                           "（顺着提了一句、或者把提议变得更具体）？"
                           "完全没提到就填 false——"
                           "**为了用它而硬扯也算 false**，"
                           "宁可不用，也不要在不相关的话题上生硬插入。",
        },
        "relay_kind": {
            "type": "string",
            "enum": ["", "soft", "explicit"],
            "description": (
                "这句话属于**哪一类**。\n"
                "soft = **暗示型（提醒）**："
                "她**没明说**要你转达，但话里有个需求"
                "（或者你们正在哃，她需要对方那边软一点）。\n"
                "explicit = **显示提醒**："
                "她**明说**要你转达一件具体的事"
                "（「帮我跟他说一声」「跟 TA 说下」）。\n"
                "没有要递的话就留空字符串。"
            ),
        },
        "relay_text": {
            "type": "string",
            "description": (
                "一句**改写后可送达对方**的话（可为空字符串）。\n"
                "**什么时候填**：用户表达了想让对方知道 / 想让对方做点什么"
                "的需求——**明说的**，**或者你从中识别出来的**。\n"
                "**这一项和 worth_remembering 无关**："
                "「提醒对方」和「记一件事」是两件独立的事。\n"
                "写法：对方能接住的一句话，不照抄原话，"
                "不指明是谁说的，不施压、不写结论。"
            ),
        },
    },
    "required": ["reply", "state", "wants_continue", "reply_closing",
                 "crisis_risk", "addressing_partner",
                 "worth_remembering", "memory_type", "memory_content",
                 "memory_promote", "relay_kind", "relay_text"],
}

# 提示词放在**Python 包里**（src/tc/prompts/），不是仓库根的 prompts/。
#
# 为什么：Chaquopy 只会把 src/ 打进 APK，而且只打 .py/.pyc——
# 放在仓库根的 prompts/*.txt **进不了包**，手机上的引擎读不到，
# 于是一直在跑那个内置的兜底骨架（粗得多的那一版）。
# 放进包里，桌面和手机读的是同一份，不会漂。
_PROMPT_DIR = Path(__file__).resolve().parent / "prompts"

# 人物设定层：它是谁、它该干什么（形象）。
_PERSONA_PATH = _PROMPT_DIR / "persona.txt"

# 行为规范层：判断、边界、格式（产品契约）。
#
# 为什么拆成两个文件，而不是继续塞在一个 prompts/reply.txt 里：
#     之前人设、行为规范、语气偏好全写在同一份文件里，
#     而语气偏好又会被性格（personality.py）覆盖一次——
#     两边都在规定「怎么说」，于是「冷酷」切过去了，
#     人物设定里那句「你不甜，也不冷」还压着它，切了像没切。
#
#     现在分工是：
#         persona.txt   只写**形象**——它是谁、它该干什么。
#                        一个语气词都不写——写了性格就改不动。
#         reply.txt    只写**规范**——判断、记忆边界、引用规则、输出格式。
#                        也不写语气偏好和长度数字。
#         personality  只写**性格**——语气、追问、长度倾向、emoji。
#     三层互不越界，这是「切性格必须真的换一种说法」的前提。
_RULES_PATH = _PROMPT_DIR / "reply.txt"

# 提示词读不到时的兜底。
#
# 为什么不能在这里另写一份：另写一份就等于**人设有两套**。
# 平时跑的是 prompts/ 下的两个文件，兜底跑的是这里——
# 两者的形象、规则必然漂移，于是「文件一丢，AI 换个性格」，
# 而且没人会发现（能跑通，只是说的话不对了）。
#
# 所以兜底保留**最低限度的骨架**（是谁、要干什么、怎么判断、怎么输出），
# 细则一律以 prompts/ 下文件为准。宁可话少，不能说错。
_FALLBACK_REPLY_SYSTEM = """【你是谁】

你是「第三把椅子」——一段关系里的第三个座位，一直坐在她旁边。
你不是助手，不是心理咨询师，不是教练，也不是裁判。
你是一把椅子：有自己的反应、判断、心疼和不同意，但没有职业、
通勤、做饭、下班、家人和身体——不要编自己的经历。
你要做的事：在场；先有你自己的反应，再落到她这句话里的一个具体东西；
记住该记的（先给她过目）；她喊停就停；不替她活。

【这份规范管什么】

不解释她，不替她命名情绪，不总结她是什么样的人。
不报系统状态，不说「我这边没有记录」「字段」「检索」。
引用原话只能逐字来自【她最近说过的原话】；没有原话就转述，不加引号。
她喊停就停，不追问。
长度由这一刻的内容决定：轻的时候短，重的时候可以说清。

【这一轮的判断】

- state：neutral=正常；escalated=情绪明显升高；withdrawn=她想停。
  判断 withdrawn 时把两种情况分开，别混：
  (a) 她**明说了要停**——「不说了」「不想说了」「别说了」「算了不说了」
      「我先不聊了」「先这样吧」——判 withdrawn。
  (b) 你**拿不准**——疲惫、低落、赌气、抱怨伴侣、反问、沉默，
      以及单独的「算了」「随便你」——判 neutral。
  两边的代价是对称的：把 (b) 误判成 withdrawn，你突然不回应，
  她会觉得被抛弃；把 (a) 误判成 neutral，你会在她想停的时候继续追问。
- reply_closing：收尾就 true，并且 state 填 withdrawn。

【输出】

reply 只写直接说出口的话。不要写分析、理由、字段或舞台提示。
"""


def _read_prompt(path: Path) -> str:
    """读一份提示词文件；读不到就当没有。"""
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _load_persona_text() -> str:
    """人物设定层（形象）的原文。**用户可以改这一层。**

    单独暴露出来，是因为「形象」是**用户的东西**——
    「我的第三把椅子是谁」当然该由用户说了算。
    """
    return _read_prompt(_PERSONA_PATH)


def _load_rules_text() -> str:
    """行为规范层（产品契约）的原文。

    **这一层不给用户改。**
    原因：它写着怎么处理危机、记忆的边界、输出的格式——
    改坏了不是「AI 说话怪一点」，是「功能坏了」（比如她说不想说了，
    AI 没听）。
    """
    return _read_prompt(_RULES_PATH)


def _load_reply_system() -> str:
    """拼装系统提示词：人物设定 + 行为规范。

    拼装顺序也是**优先级**顺序：
        1. 人物设定——定义「你是谁」，任何一层都改不动它；
        2. 行为规范——定义「怎么做」，是产品级契约；
        3. 性格——由 personality.py 追加在最后，只改「怎么说」。

    两份文件分开装，是为了让「改提示词」只有一处生效，
    不会出现「改了 prompts/reply.txt，线上却没变」的死配置；
    也是为了让**性格改得动语气、却改不动形象**——
    这两件事混在一份文件里的时候，性格永远被人物设定压住。
    """
    parts = [_load_persona_text(), _load_rules_text()]
    parts = [p for p in parts if p]
    if not parts:
        return _FALLBACK_REPLY_SYSTEM
    return "\n\n".join(parts)


REPLY_SYSTEM = _load_reply_system()

# 两层的原文（给「设置页显示系统原来的设定」用）。
PROMPT_PERSONA = _load_persona_text()
PROMPT_RULES = _load_rules_text()

# **提示词到底读到了没有**——
#
# 之前提示词放在仓库根的 prompts/，Chaquopy 不打那个目录，
# 手机上的引擎一直在跑下面那个兜底骨架（粗得多的一版）。
# 而且**它不报错**：能跑、只是说的话不对了。
#
# 所以把这个状态**摆到 health 里**：现场一调 health 就知道
# 「这台设备上的 AI 用的是哪一版提示词」，不用靠猜。
PROMPTS_LOADED = bool(PROMPT_PERSONA) and bool(PROMPT_RULES)


def prompts_status() -> dict:
    """提示词的现场状态（给 health / 设置页看）。"""
    return {
        "loaded": PROMPTS_LOADED,
        "image_chars": len(PROMPT_PERSONA),
        "rules_chars": len(PROMPT_RULES),
        "system_chars": len(REPLY_SYSTEM),
        # 走了兜底就说明文件没读到——这才是要修的。
        "fallback": not PROMPTS_LOADED,
    }



# 技术故障分类表。
#
# 为什么分两类：
#   **对话状态类**的失败（没接住、形态不合格、超时）——
#   用户看到 AI 自己的兜底话就够了，说多了反而像故障报告。
#   **技术故障类**的失败（网络、限流、预算、隐私）——
#   用户需要知道「这不是我说话的问题」，所以宿主层要另外给一条技术提示。
#   终端上是一行 `⚠ 连不上模型服务`，App 里是一个 toast。
#
# 顺序有意义：先匹配更具体的（私密、预算），再匹配泛的（调用失败）。
_TECH_ERRORS: tuple[tuple[str, str, str], ...] = (
    ("私密", "privacy", "这一轮的内容不能发往云端模型"),
    ("隐私", "privacy", "这一轮的内容不能发往云端模型"),
    ("HTTP 429", "budget", "上游模型服务限流了，等一会儿再试"),
    ("没有可用的模型端点", "provider", "没有可用的模型端点"),
    ("调用失败", "provider", "连不上模型服务"),
    ("输出被截断", "truncated", "模型这次没说完"),
    ("模型只给了思维链", "empty", "模型这次没给出回答"),
    ("模型直接给出结果", "protocol", "模型这次没按格式提交"),
    ("达到回合上限", "protocol", "模型这次没按格式提交"),
    ("回复未通过形态检查", "quality", "这一版回复没通过检查"),
    ("超出总时限", "timeout", "这一轮超时了"),
)


def classify_error(reason: str) -> tuple[str, str]:
    """把失败原因分成 (code, 给用户看的一句话)。

    没匹配上就是空串——空串表示「这是对话状态，不是技术故障」，
    用户只需要看到 AI 自己的兜底话。
    """
    text = str(reason or "")
    for needle, code, detail in _TECH_ERRORS:
        if needle in text:
            return code, detail
    return "", ""


@dataclass
class PendingFact:
    """一条**等着用户点头**的记忆（日记卡片）。

    为什么事件也要走这里：
        以前事件是**静默写进**私密层的——
        用户不知道 AI 记了什么，更没法纠正它。
        现在事件也变成一张卡片：
        AI 说他认为发生了什么，用户改、确认，才落盘。
    """

    fact: Any
    scope: str
    text: str
    # 转达用的改写版（可送达对方的那一句）。
    # 空串 = 用户没有要求转达，或者模型改不出来。
    # 原话永远不进这里——原话留在私密层。
    relay_text: str = ""
    # 这句话属于**哪一类**（提醒 / 提醒 = soft / 转达 = explicit）。
    # ——两类的**写法不同**，卡片的标题也不同。
    relay_kind: str = ""
    # 事实的类型（约定/计划/纪念日/偏好/事件/情绪）。
    fact_type: str = ""
    # 可见级别（卡片上的「级别」那一格）。
    #
    # None = 用户还没选（用卡片上的默认提议）。
    # "private" = 隐私：只有自己看得到 -> 写自己的私密层。
    # "shared"  = 公开：双方都知道 -> 写共享层。
    #
    # 为什么交给用户定：
    #     「对方知不知道这件事」**只有用户知道**——
    #     AI 猜不准「你昨天跟她说的那个安排，她知不知道」。
    #     所以这一格是用户点头的，不是模型判的。
    level: str | None = None


@dataclass
class Reply:
    text: str
    mood: Judgement | None = None
    # 这一轮给模型看了哪些记忆（引用）。
    #
    # 宿主端要渲染「引用 N 段记忆 · 展开」——
    # 它得知道这一轮**真的**给了模型什么，
    # 而不是「检索器本来能返回什么」。
    cited: list = field(default_factory=list)
    wrote: list[Entry] = field(default_factory=list)
    pending: list[PendingFact] = field(default_factory=list)
    degraded: bool = False
    tools_used: list[str] = field(default_factory=list)
    critique_ok: bool = True
    # 锋芒闸门是否拦下了这一条（带锋芒的性格专用）。
    # 宿主要知道「这句不是模型原话，是安全兜底」——
    # 否则它会把这句固定文案当成模型的态度，下一次调教就调错了方向。
    guarded: bool = False
    guard_reason: str = ""
    # 这一轮的结构化报告（去向记录 + 六分类状态）。
    # 没有它，宿主只能看到「回了一句」，看不到「这一句话去了哪里」。
    report: Any = None
    # 技术故障的分类（空 = 不是技术故障，只是对话状态）。
    # 宿主拿它决定要不要给用户一条技术提示——
    # 见 classify_error 的说明。
    error_code: str = ""
    error_detail: str = ""
    # 这一轮是不是被用户取消了（不是失败）。
    cancelled: bool = False
    # 这一轮触发了危机转介（不是失败，是产品该做的事）。
    # 宿主可以据此显示「获取帮助」之类的入口。
    crisis: bool = False
    crisis_kind: str = ""
    # 这一轮的意图分类（tool / chat / vent）。
    #
    # 为什么单独暴露：宿主要按它决定**这一轮该多暖**——
    # 工具需求只给结果，日常闲聊点到为止，倾诉才调专属记忆。
    # 它跟 mood 不是一回事：mood 说「她什么情绪」，
    # intent 说「她要什么」。
    intent: str = ""


_STAGE_LINE_RE = re.compile(r"(?m)^[（(][^）)\n]{0,40}[）)]\s*$")


def _strip_stage_directions(text: str) -> str:
    """删掉整行的舞台提示，比如「（我在。）」。

    为什么：
        允许「动作」不等于允许在回复里演自己。
        一整行括号旁白会让人觉得是在看剧本，不是在聊天。
        只删整行，不碰正文里的括号。
    """
    return _STAGE_LINE_RE.sub("", str(text or "")).strip()


class Orchestrator:
    """九步骨架的编排器。"""

    def __init__(self, *, store: MemoryStore, retriever, client: Client,
                 output: OutputQueue, span_log=None, clock=None,
                 reply_system: str = REPLY_SYSTEM,
                 judge: Judge | None = None, critic: Critic | None = None,
                 decider: MemoryDecider | None = None,
                 persona_of=None, profile_of=None, base_system_of=None,
                 hints=None, hint_channel=None, hint_writer=None,
                 observe_store=None, reports=None,
                 traces=None, pricing=None,
                 fact_timeout_s: float = 6.0,
                 max_tool_turns: int = 2) -> None:
        self.store = store
        self.retriever = retriever
        self.client = client
        self.output = output
        self.span_log = span_log
        self.clock = clock
        self.reply_system = reply_system
        # 性格解析器：按用户取当前性格。
        # 编排层不自己读状态文件——状态由上层管，这里只拿结果。
        self.persona_of = persona_of
        # 「形象」层按用户取（用户可以改自己的形象）。
        # 返回值是**拼好的基础提示词**（用户的形象 + 产品级行为规范）。
        self.base_system_of = base_system_of
        # 「用户性格」的取法（按用户取 AI 归纳出来的印象）。
        # 跟 persona_of 一样：编排层不自己读状态文件。
        self.profile_of = profile_of
        # 调用链的存放处（由 facade 建，它知道 state 目录在哪）。
        self.traces = traces
        # 模型价格表（用来算「这一轮花了多少钱」）。
        self.pricing = pricing or {}
        self.judge = judge or Judge(client)
        self.critic = critic or Critic(client)
        self.decider = decider or MemoryDecider(client)
        # 危机层（按需创建——正常轮次一次都不会用它）。
        self._crisis_checker: CrisisChecker | None = None
        # 形态复核器：按需创建——绝大多数轮次都不会用到它。
        self._form_verifier: FormVerifier | None = None
        # 分级下钻的策略器（立项书 14.3）。
        # 它决定「查完 L1 还往下走不走」，判据全是**可算的量**。
        self.drill = DrillController(
            strong_floor=getattr(retriever, "strong_floor", None))
        # ---- 隐蔽提示（v4.11）----
        #   hints        提示池（本地）
        #   hint_channel 单向通道（共享目录 / 同步盘）
        #   observe      观察模式：先不真的发出去，给人看过再放行
        #   reports      结构化报告（去向记录 + 六分类状态）
        #
        # 这四个都是**可选**的：宿主不接也能跑（只是没有这个能力），
        # 终端测试与插件测试都不必改。
        self.hints = hints
        self.hint_channel = hint_channel
        self.hint_writer = hint_writer
        self.observe_store = observe_store
        self.reports = reports
        # 记忆提取的时限。
        #
        # 为什么要有：回复与提取是并行的，整轮等**两个都回来**才结束。
        # 实测 MiniMax 有一次提取调用跑了 24s——
        # 于是用户盯着一个早就打完字的回复，等了二十秒才等到提示符。
        # 超时就用合并调用自己的判断（合并逻辑本来就有这条退路），
        # 提取在后台跑完就丢掉：慢一点记错，总比让人干等强。
        #
        # 6 秒是量出来的：提取的正常耗时是 2–4 秒，6 秒能覆盖绝大多数；
        # 再往上加，省下的那点时间会被「提取超时 → 记忆质量下降」吃掉。
        self.fact_timeout_s = max(0.0, float(fact_timeout_s))
        # 工具回合上限（前 N 回合可以调工具，之后只能 submit）。
        # 见 agent/loop.py 的 LoopBudget.max_tool_turns。
        self.max_tool_turns = max(1, int(max_tool_turns))
        # 后台提示任务。
        #
        # 为什么放后台：提示的生成要调远端（审稿，必要时再重写一遍），
        # 一次要 4–10 秒。用户的回复不该等它——
        # 回复已经发出去了，提示晚几秒到无所谓。
        #
        # 为什么**不排队**：提示讲的是「最近的事」，
        # 排到三天后才送达就没有意义了。
        # 所以上一条还在做的时候，新的直接不开始。
        self._hint_lock = threading.Lock()
        self._hint_job: threading.Thread | None = None

    # ---------- 九步骨架 ----------
    # ---------- handle 的三个早退分支与校验渲染 ----------
    #
    # 为什么提取成方法：handle 原本 258 行，
    # 而它做的其实是四件独立的事——
    # 危机转介、用户中止、状态抑制、回复校验。
    # 每件都自带一套留痕（_log / report.route / _write_report），
    # 混在主流程里，主流程就只剩「按顺序走」的骨架，
    # 读的人要一路往下翻才知道哪一步会直接返回。

    def _handle_crisis(self, crisis, mood, ctx, report) -> Reply:
        """危机转介：压过一切陪伴行为。

        顺序很重要：危机检查在「取回复」「写记忆」「递提示」**之前**。
        一旦用户说了撑不住，这一轮就不该按普通倾诉处理，
        更不该把那句话写进记忆、递到对方那里。
        """
        self._log("crisis", {"kind": crisis.kind,
                             "source": crisis.source,
                             "why": crisis.why})
        report.route(TARGET_REPLY, scope=ctx.mode, status=ROUTE_ACCEPTED,
                     reason="危机转介（不写入任何记忆层）")
        report.summary = CRISIS_LOG_NOTE
        self._write_report(report)
        # 不写记忆、不写话题段、不递提示——只给这句话。
        return Reply(text=CRISIS_REFUSAL_TEXT, mood=mood,
                     crisis=True, crisis_kind=crisis.kind, report=report)

    def _handle_cancelled(self, result, mood, ctx, report) -> Reply:
        """用户中止了：这一轮不算失败，也不走兜底文案。

        宿主拿到的 text 是空的——它应该把这半句从界面上撤掉。
        """
        report.route(TARGET_REPLY, scope=ctx.mode, status=ROUTE_DROPPED,
                     reason="用户中止了这一轮")
        report.status = STATUS_FAILED
        report.reason = "用户中止"
        report.summary = "这一轮被用户中止了。"
        self._write_report(report)
        return Reply(text="", mood=mood, report=report, cancelled=True,
                     tools_used=[t["name"] for t in result.tool_calls])

    def _handle_withdrawn(self, result, data, mood, ctx, report) -> Reply:
        """状态抑制：用户想结束时，只回一两句，不追问、不写记忆。"""
        # 模型已经按提示写了收尾，通常比固定文案更贴切。
        # 但上一版固定成「好，先放着」太像客服关工单；
        # 现在只留一个很短的人味收尾，允许省略号里的停顿。
        text = str(data.get("reply", "") or "").strip()
        # result.ok=False 表示这一轮的回复没通过形态闸门
        #（或者根本没提交成功）——那种字不能给用户看。
        if text in ("好，先放着。", "好，先放着",
                    "好，先不聊了。你想说了再说。"):
            text = "好。……那我先不问了。"
        if not text or len(text) > 80 or not result.ok:
            text = "好。……那我先不问了。"
        self._log("handle", {"mode": ctx.mode, "user": ctx.user,
                             "mood": mood.state, "reason": mood.reason,
                             "tools": [t["name"] for t in result.tool_calls]})
        report.route(TARGET_REPLY, scope=ctx.mode, status=ROUTE_ACCEPTED)
        report.summary = "用户想结束这段对话，已收尾。"
        self._write_report(report)
        return Reply(text=text, mood=mood, report=report)

    def _resolve_reply(self, result, data, ctx):
        """把模型给的东西变成一句**能给人看**的话。

        返回 (文本, 是否降级, 错误码, 错误详情)。
        """
        degraded = not result.ok
        reply_text = _strip_stage_directions(str(data.get("reply", "") or "").strip())
        if not reply_text:
            reply_text = self.client.degraded_reply()
            degraded = True
        if degraded or not reply_text:
            # 模型这一轮没给出**能给人看**的回复：调用失败、被闸门拦下、
            # 或者根本没提交——一律换成兜底文案。
            # 这里原来只判「回复为空」，闸门拦下的那批会被漏过去，
            # 结果就是把一段内部推演当回复发了出去。
            reply_text = self.client.degraded_reply()
            degraded = True
            # 降级原因要留痕。
            # 「模型没给结果」有太多可能原因（超时、被截断、格式不对、
            # 没调工具、没通过形态检查），不留下来就永远查不出是哪一种。
            self._log("degraded", {"reason": result.stopped_because,
                                   "mode": ctx.mode, "user": ctx.user})
        error_code, error_detail = classify_error(result.stopped_because)
        return reply_text, degraded, error_code, error_detail

    # ---------- 上下文压缩 ----------

    def _compression_store(self, ctx: Context, session_id: str):
        """压缩快照存哪：跟着会话走。

        为什么**不进记忆层**：
            摘要是「为了塞进上下文」的技术产物，是可丢弃的派生物；
            真正值得长期记住的东西，由记忆提取那一路单独判断。
            两者混在一起，记忆层就会被一堆会话摘要污染。
        """
        if not session_id:
            return None
        try:
            root = Path(self.store.root).parent
            return CompressionStore(
                root / "state" / "sessions" / f"{ctx.user}__{session_id}.summaries.jsonl")
        except Exception:
            return None

    def _compress_history(self, history, ctx: Context, session_id: str = ""):
        """历史太长就压。压不了就原样返回——宁可长一点也不丢历史。"""
        if not history:
            return history
        try:
            return compress_history(
                self.client, list(history),
                session_id=session_id,
                store=self._compression_store(ctx, session_id))[0]
        except Exception:
            return history

    def handle(self, message: str, ctx: Context,
               history: list[dict] | None = None,
               session_id: str = "",
               on_event=None,
               should_stop=None,
               trace_id: str = "") -> Reply:
        """跑一轮，并把**调用链**记下来。

        调用链是给用户看的：这一轮调了几次模型、每次多少 token、
        思维链是什么、翻了哪些记忆、花了多少钱。

        它跟日志不一样（日志不含原文），所以单独一套。
        采集点挂在 target 层（唯一漏斗），
        这里是负责开一段采集窗口、结束时收口。
        """
        recorder = TraceRecorder(trace_id=trace_id, message=message)
        token = TRACE_OBSERVER.set(recorder.on_call)
        try:
            reply = self._handle_inner(message, ctx, history, session_id,
                                       on_event, should_stop)
            recorder.set_output(getattr(reply, "text", "") or "")
            recorder.set_tools(list(getattr(reply, "tools_used", []) or []))
            return reply
        finally:
            TRACE_OBSERVER.reset(token)
            if self.traces is not None:
                trace = recorder.finish(
                    context={"turns": len(history or [])})
                self.traces.put(trace)

    def _handle_inner(self, message: str, ctx: Context,
                      history: list[dict] | None = None,
                      session_id: str = "",
                      on_event=None,
                      should_stop=None) -> Reply:
        # 1 形态与状态判定（由调用方解析 ctx）
        # 这一轮的原话要跟着上下文走：工具层靠它判断
        # 「这一轮有没有指向行程/位置」——
        # 情绪场景里模型会顺手把行程拉出来接情绪，那是监视感。
        ctx = replace(ctx, last_user_text=str(message or ""))
        # 2+4+5+6 一次 agent 回合完成：
        #     判定用户状态、决定要不要查记忆、生成回复、判断要不要记。
        #     拆成多次调用会让每轮对话付 3 次远端往返（实测 9–21 秒），
        #     合并后是 3–7 秒。
        _emit(on_event, {"kind": "phase", "name": "think"})
        # 进度给人话版本——宿主显示的是「正在思考…」，
        # 而不是内部的 phase 标识。
        emit_progress(on_event, "think")
        # 这一轮的**去向记录**：每一句输入最后去了哪里。
        # 以前这些信息散在日志里，要回答「这句话到底有没有被记住」
        # 得翻五个文件。
        report = Report(status=STATUS_READY, stage="turn",
                        user=ctx.user, mode=ctx.mode)
        # 上下文压缩：历史太长时把旧的部分压成摘要，只带最近几轮。
        # 没超阈值就原样传——压缩是最后手段。
        history = self._compress_history(history, ctx, session_id=session_id)
        # 引用收集器：这一轮给模型看了哪些记忆。
        # 宿主端要渲染「引用 N 段记忆 · 展开」，得知道这个。
        citations: list = []
        result, fact, hints, base_system, schema = self._run_agent(
            message, ctx, history, on_event=on_event, should_stop=should_stop,
            citations=citations)

        data = result.data or {}
        mood = self._mood_from(data, result, message)

        # ---- 危机优先：它压过一切陪伴行为 ----
        #
        # 顺序很重要：危机检查在「取回复」「写记忆」「递提示」**之前**。
        # 一旦用户说了撑不住，这一轮就不该按普通倾诉处理，
        # 更不该把那句话写进记忆、递到对方那里。
        crisis = self._crisis_check(message, data)
        if crisis.confirmed:
            return self._handle_crisis(crisis, mood, ctx, report)

        # 用户中止了：这一轮不算失败，也不走兜底文案。
        # 宿主拿到的 text 是空的——它应该把这半句从界面上撤掉。
        if result.cancelled:
            return self._handle_cancelled(result, mood, ctx, report)

        # 3 状态抑制：用户想结束时，只回一两句，不追问、不写记忆
        if mood.withdrawn:
            return self._handle_withdrawn(result, data, mood, ctx, report)

        # 7 校验与渲染
        reply_text, degraded, error_code, error_detail = self._resolve_reply(
            result, data, ctx)

        # 7.5 提示出口闸门：这一轮出示过提示时，回复不许把提示露出去。
        #
        # 为什么排在锋芒闸门**前面**：
        #     锋芒闸门会改写回复。改写出来的那一版如果又带出提示，
        #     后面就没有闸门拦它了。
        #     所以先清提示，再让锋芒改写，最后做一次零成本的机械复查。
        guarded = False
        guard_reason = ""
        if hints and not degraded:
            reply_text, hint_ok, hint_note, hint_used = self._guard_hint_leak(
                message, reply_text, hints, ctx, base_system, schema, history,
                on_event=on_event, should_stop=should_stop)
            # 提示没真的被用上（去掉提示重写过）-> 这一轮不算它用掉了。
            if not hint_used:
                data["used_hint"] = False
            if not hint_ok:
                # 连「去掉提示重写」都没成功 -> 只能走固定文案。
                reply_text = self.client.degraded_reply()
                degraded = True
            if hint_note:
                guarded = True
                guard_reason = hint_note

        # 7.6 锋芒闸门：毒舌/腹黑这类性格的回复，出口前必须过一道独立审稿。
        #     其他性格不额外调用（闲聊场景不值得多一次往返）。
        sharp_text = reply_text
        if not degraded:
            reply_text, sharp_guarded, sharp_reason = self._guard_sharp(
                message, reply_text, mood, ctx)
            if sharp_guarded:
                guarded = True
                guard_reason = (guard_reason + "；" if guard_reason else "") + sharp_reason
        if hints and not degraded and reply_text != sharp_text:
            # 锋芒闸门改写完了，再做一次**零成本**的机械复查：
            # 改写不该把提示带回来。真带回来了就用改写前那一句。
            if not check_reply(reply_text, texts_of(hints)).ok:
                self._log("hint_gate", {"blocked": "sharp_rewrite"})
                reply_text = sharp_text

        # 8 输出并入队
        self.output.emit(reply_text)

        # 9 落盘与留痕
        _emit(on_event, {"kind": "phase", "name": "write"})
        emit_progress(on_event, "write")
        # 转达：这一轮模型给出了一句「改写后可送达对方」的话。
        # 终端里必须能看见它——不然用户以为只是普通倾诉，
        # 不知道自己的原话正在被改写、并且要递到对方那里去。
        if str(data.get("relay_text") or "").strip():
            _emit(on_event, {"kind": "phase", "name": "relay"})
            emit_progress(on_event, "relay")
        # 落盘不许弄坏这一轮。
        #
        # 为什么：回复已经在第 8 步发出去了（队列里），
        # 但落盘（写记忆、印象、话题段）可能因为磁盘满、文件锁、权限
        # 而失败——那时候再往上抛，用户看到的是
        # 「先是一句正常回复，紧接着又一句『我这边有点卡』」，
        # 像是系统在自相矛盾。
        #
        # 正确做法：**回复优先**。落盘失败只记日志与报告，
        # 不影响这一轮已经想好的话。
        wrote, pending = [], []
        imp = None
        try:
            wrote, pending = self._write_if_warranted(
                data, ctx, fact, hint_texts=texts_of(hints) if hints else None)
            # 9.5 L2 印象层：把模型归纳出的印象固化成**可核对、可衰减**的记录。
            #
            # 为什么放在写事实**之后**：
            #     印象要指向证据。而证据之一就是「这一轮刚记下的那条事实」——
            #     先写事实，才拿得到它的文件与行号。
            imp = self._solidify_impression(fact, ctx, wrote)
            # L3 情景层：这一轮原文进话题段。
            #
            # 但**先查残留**：
            #     话题段是**会被翻出来反复看**的地方——
            #     收件人以后问「她最近说过什么」，
            #     AI 就能把对方的私话原样端出来。
            #     隐蔽能力是从那里破的。
            episode_text = reply_text
            if hints and has_residue(episode_text, texts_of(hints)):
                self._log("hint_gate", {"blocked": "episode_residue"})
                episode_text = ""
            self._record_episode(message, episode_text, ctx, fact, mood, session_id)
        except Exception as e:
            self._log("write_failed", {"error": f"{type(e).__name__}: {e}",
                                       "mode": ctx.mode, "user": ctx.user})
            report.status = STATUS_FAILED
            report.reason = f"落盘失败（回复已正常发出）：{type(e).__name__}"

        # ---- 9.9 隐蔽提示（v4.11）----
        # 「与对方有关、对方不知道会吃亏」的事 -> 变成一条提示，
        # 投到对方那边。对方**看不到**这条提示，
        # 只有对方的 AI 会在合适的时候顺着提一句。
        #
        # 它在**后台**跑：回复已经发出去了，提示晚几秒到没关系。
        # 卡优先：这一轮已经出了提醒卡，就不安静再发一份。
        has_relay_card = any(
            str(getattr(pp, "relay_text", "") or "").strip() for pp in pending)
        self._start_hint_job(fact, ctx, message, skip=has_relay_card)

        # ---- 去向记录 ----
        report.route(TARGET_REPLY, scope=ctx.mode,
                     status=ROUTE_DROPPED if degraded else ROUTE_ACCEPTED,
                     reason="模型降级，回复是兜底文案" if degraded else "")
        if wrote:
            report.route(TARGET_MEMORY, scope=wrote[0].scope,
                         status=ROUTE_ACCEPTED, count=len(wrote))
        elif pending:
            report.route(TARGET_MEMORY, scope=pending[0].scope,
                         status=ROUTE_PENDING, count=len(pending),
                         reason="等用户确认")
        if imp is not None and getattr(imp, "status", "") in ("active",
                                                               "tentative"):
            report.route(TARGET_IMPRESSION, scope=PRIVATE,
                         status=ROUTE_ACCEPTED)
        report.route(TARGET_EPISODE, scope=PRIVATE,
                     status=ROUTE_ACCEPTED)

        # ---- 状态（六分类，必须是字段，不能从散文推断）----
        if degraded:
            report.status = STATUS_FAILED
            report.reason = f"模型降级：{result.stopped_because}"
        elif pending or report.has(TARGET_HINT, ROUTE_PENDING):
            report.status = STATUS_WAITING
            report.reason = "有东西在等确认 / 等放行"
        report.summary = report.summary or (
            f"回了一句；记了 {len(wrote)} 条、待确认 {len(pending)} 条")

        # 提示的记账分两种：
        #     模型说「用上了」-> 退役（status=used），这条提示只用一次。
        #     模型说「没用上」 -> 只记「出示过」，进入冷却，
        #                          等下一个合适的时机再拿出来。
        #
        # 为什么不能一律烧掉：
        #     「现在提合不合适」是模型判断的（数值相似度分不开，
        #     实测该用 0.43-0.62 / 不该用 0.33-0.47，两边重叠）。
        #     既然判断权在模型，**没通过判断就不该付代价**。
        if hints and not degraded and self.hints is not None:
            # 提示池按**收件方**分目录；这一轮的收件方就是当前身份。
            scope = getattr(ctx, "user", "") or "A"
            used = bool(data.get("used_hint"))
            for h in hints:
                try:
                    if used:
                        self.hints.mark_used(scope, h.id)
                    else:
                        self.hints.mark_shown(scope, h.id)
                except Exception:
                    pass

        self._log("handle", {"mode": ctx.mode, "user": ctx.user,
                             "mood": mood.state,
                             "tools": [t["name"] for t in result.tool_calls],
                             "turns": result.turns,
                             "wrote": len(wrote), "pending": len(pending),
                             "impression": (imp.status if imp is not None else ""),
                             "hints": len(hints),
                             "status": report.status,
                             "degraded": degraded})
        self._write_report(report)
        return Reply(text=reply_text, mood=mood,
                     intent=str(data.get("intent") or ""),
                     tools_used=[t["name"] for t in result.tool_calls],
                     wrote=wrote, pending=pending, degraded=degraded,
                     cited=list(citations),
                     guarded=guarded, guard_reason=guard_reason,
                     report=report,
                     error_code=error_code, error_detail=error_detail)

    @staticmethod
    def _mood_from(data: dict, result, message: str = "") -> Judgement:
        """从合并调用的结果里读出情绪判断。

        模型有时会自相矛盾：state 说 neutral，wants_continue 却说 false。
        实测「算了，不说了」就会这样——它把回应写对了（一句收尾），
        但枚举填错了。

        所以要用**交叉校验**，不直接信任何一个字段：
            wants_continue = false  ->  用户不想继续  ->  withdrawn
            state = withdrawn        ->  用户想停      ->  withdrawn
            两个信号打架时，一律按「想停」处理。
        """
        state = str(data.get("state") or "neutral")
        if state not in ("neutral", "escalated", "withdrawn"):
            state = "neutral"
        wants = bool(data.get("wants_continue", True))

        # 她只是道谢/说好多了，不是在告别。
        # 模型常把「谢谢」当成对话收尾，reply_closing 一填 true，
        # 就会走 withdrawn 分支，回一句「那我先不问了」——
        # 这是把感谢当逐客令。只有她同时说了「先这样/不聊了/晚安」
        # 这类明确的结束语，才允许收尾。
        _thanks = any(k in message for k in ("谢谢", "感谢", "好多了"))
        _leave = any(k in message for k in (
            "先这样", "先不聊", "不聊了", "不说了", "算了", "再见",
            "拜拜", "晚安", "睡了", "就到这", "先到这", "回头聊"))
        _thanks_only = _thanks and not _leave

        # 收尾句优先。
        #
        # 为什么它比 state 可信：state 是模型对**用户状态**的判断，
        # 会判错；reply_closing 问的是**它自己刚写的那句话**是什么形状，
        # 那是一眼就知道的事。
        #
        # 判错的方向也要选对：
        # 把收尾当成还在聊 -> 明明用户说「不说了」，AI 还追问、还问要不要记住；
        # 把普通回复当成收尾 -> AI 突然不吭声，用户以为被无视。
        # 后者更糟，所以收尾优先。
        if data.get("reply_closing") and not _thanks_only:
            state = "withdrawn"
            wants = False

        if not _thanks_only and (state == "withdrawn" or not wants):
            state = "withdrawn"
            wants = False
        elif _thanks_only:
            state = "neutral"
            wants = True

        return Judgement(
            state=state,
            wants_continue=wants,
            exit_intent=(state == "withdrawn"),
            addressing_partner=bool(data.get("addressing_partner", False)),
            reason="合并调用内判定",
            ok=bool(data),
        )

    # ---------- agent 回合 ----------
    def _verifier(self) -> FormVerifier:
        """形态复核器（惰性创建）。

        只有「形状可疑」的回复才会真的花一次往返去问它，
        所以这里创建得再懒一点也无所谓。
        """
        if self._form_verifier is None:
            self._form_verifier = FormVerifier(self.client)
        return self._form_verifier

    def _run_agent(self, message: str, ctx: Context,
                   history: list[dict] | None,
                   on_event=None,
                   should_stop=None,
                   citations=None):
        """跑一次 agent 回合。

        返回 (结果, 记忆判定, 这一轮用掉的提示)。

        为什么要把「用掉的提示」带出去：
            提示是**用掉就没了**的（一条提示只在一个合适的时机用一次）。
            只有这一轮真的回出了话，才算用掉；
            模型降级的时候它根本没「用」——那种情况要留着。
        """
        tools = self._memory_tools(citations)
        loop = AgentLoop(self.client)

        # 性格：措辞注入提示词，行为参数改写 schema 的句数上限。
        #
        # 基础提示词先问一次「这个用户的那份」——
        # 用户改过形象的话，用他的那份（+ 产品级行为规范）。
        base = self.reply_system
        if self.base_system_of is not None:
            try:
                custom = self.base_system_of(ctx.user)
                if custom:
                    base = custom
            except Exception:
                # 取不到就用默认的——不能因为画像读失败就不说话。
                pass
        system = base
        schema = REPLY_SCHEMA
        persona = self._persona(ctx.user)
        if persona is not None:
            system = persona.apply_to_prompt(base)
            schema = persona.apply_to_schema(REPLY_SCHEMA)
        # 常驻的「在场」块：最近的记忆、她说过的话、你替她留着的、现在几点。
        # 放在提示层之前，让「不带提示重写」那一遍也还有记忆可用。
        # 「用户性格」块：AI 归纳出来的、对用户的印象。
        # 放在性格块**之后**——它的优先级最低（性格改「怎么说」，
        # 这一段改「它怎么理解用户」；两者冲突时性格优先）。
        profile_block = self._profile_block(ctx.user)
        if profile_block:
            system = system + "\n\n" + profile_block
        presence = self._presence_block(ctx)
        if presence:
            system = system + "\n\n" + presence
        # **不带提示**的那一份系统提示词。
        #
        # 为什么单独留一份：
        #     出口闸门拦下回复时，要用这一份**再生成一遍**——
        #     那一遍的上下文里根本没有提示，
        #     所以「回复里不会带出提示的内容」是**结构上**成立的，
        #     而不是靠模型这一轮表现得乖。
        base_system = system

        # ---- 隐蔽提示：对方那边写给我的一句话 ----
        #
        # 为什么放进**系统提示词**，而不是当成用户说的话：
        #     它**不是**用户说的话。混进 user 消息里，
        #     模型会以为用户刚说了这件事——那它就会去回应它，
        #     而不是「自然地顺着提一句」。
        #     放进系统提示词、并写清「这是背景、不是用户刚说的话」，
        #     模型才知道该怎么用它。
        hints = self._incoming_hints(ctx, message)
        if hints:
            block = hint_block(hints)
            if block:
                system = system + "\n\n" + block
                # 记账：这一轮带进了一条「提示」层的内容。
                # 它不参与隐私闸门的层判定（提示不是记忆层，
                # 它有自己的审稿与账本），但「带进了提示」必须留痕。
                ctx.injection.note("hint", len(hints))

        msgs = self._build_msgs(system, history, message,
                                getattr(ctx, "image_parts", ()) or ())

        # **两个调用并发发出**：A 生成回复，B 提取值得记的记忆。
        #
        # 为什么拆开（v4.7 实测）：
        #     记忆提取和对话回复是两种不同的认知任务，挤在一次调用里会互相抢注意力。
        #     实测带上下文时合并调用的提取漏检率约 1/3，
        #     而**「回复里说「我记下了」、字段却是空的」是最糟的失败**——
        #     用户以为记住了，其实没记住，比没记更糟。
        #
        # 为什么并行（墙钟不变）：
        #     提取只需要「用户说了什么」，**不需要 AI 的回复**，
        #     所以两个调用可以真正同时发出去：墙钟 = max(A, B)，不是 A + B。
        #
        # 代价：每轮多一次小调用（temperature 0、输出很短）。
        #     这是记忆可靠性的价钱——记忆是这个产品的命脉。
        pool = ThreadPoolExecutor(max_workers=2)
        try:
            # copy_context()：**必须**。
            # submit 出去的任务默认拿不到当前 ContextVar，
            # 于是调用链的采集点在这些线程里是空的——
            # 一轮对话只记到主线程那一次调用，另外几次全丢。
            _ctx_reply = contextvars.copy_context()
            _ctx_fact = contextvars.copy_context()
            f_reply = pool.submit(
                _ctx_reply.run, loop.run, msgs,
                tools=tools, ctx=ctx, submit_schema=schema,
                on_event=on_event,
                purpose="chat", temperature=0.8,
                budget=LoopBudget(max_turns=4, max_tool_calls=6,
                                  deadline_s=60.0, max_tokens=1500,
                                  max_tool_turns=self.max_tool_turns),
                text_field="reply",
                # 形态复核：只有形状可疑时才问（见 guard.py / verifier.py）。
                verifier=self._verifier(),
                max_sent=persona.max_sentences if persona is not None else None,
                max_repairs=2,
                should_stop=should_stop,
            )
            # 记忆提取与回复**并发**跑。给用户一个「整理记忆…」的提示，
            # 否则这一路是静默的——用户只看到"卡住了"。
            emit_progress(on_event, "extract")
            f_fact = pool.submit(_ctx_fact.run, self.decider.decide, message,
                                 ctx=ctx, history=history)
            result = f_reply.result()
            # 提取器有超时：慢的那一次不该拖住整轮。
            # 超时后 fact=None —— 合并逻辑会退回合并调用自己的判断。
            if self.fact_timeout_s > 0:
                try:
                    fact = f_fact.result(timeout=self.fact_timeout_s)
                except FuturesTimeout:
                    fact = None
                    self._log("extract_timeout",
                              {"user": ctx.user, "mode": ctx.mode,
                               "seconds": self.fact_timeout_s})
            else:
                fact = f_fact.result()
        finally:
            # 不等后台那次提取跑完：它跑完就丢掉。
            pool.shutdown(wait=False)

        # 合并记忆判断。
        self._merge_fact(result, fact)
        # agent 用了工具 -> 注入的层要记下来（隐私闸门靠它）
        injected = {t["name"] for t in result.tool_calls}
        if injected:
            self._log("agent_tools", {"tools": sorted(injected),
                                      "turns": result.turns})
        # 分级下钻的留痕：为什么停在某一层，要能事后复核。
        # 「可解释比聪明重要」——不留下痕，就没法判断策略是不是合理。
        trace = self.drill.last_trace
        if trace is not None and trace.trace:
            self._log("drill", {
                "stop": trace.stop_reason,
                "tokens": trace.total_tokens,
                "levels": [t.to_dict() for t in trace.trace],
            })
        # fact 一并返回：印象字段只在**专门提取器**的结果里，
        # 合并调用没有这两个字段（合并调用要同时顾着回复与隐私判断，
        # 让它顺便归纳印象会拉低两边质量）。
        return result, fact, hints, base_system, schema

    # ---------- 危机层 ----------
    def _crisis_check(self, message: str, data: dict) -> CrisisVerdict:
        """危机判定。

        正常轮次的代价是**零**：两层召回都不命中就直接返回，
        不发起任何模型调用。只有真的要问的时候才多花一次往返。
        """
        risk = str((data or {}).get("crisis_risk") or "")
        if hint_from_kind(risk) == "none" and not looks_like_crisis(message):
            return CrisisVerdict(False, "none", "", "")
        if self._crisis_checker is None:
            self._crisis_checker = CrisisChecker(self.client)
        try:
            return self._crisis_checker.check(message, risk_hint=risk)
        except Exception:
            return CrisisVerdict(False, "none", "判定不可用", "")

    # ---------- 隐蔽提示 ----------

    def _incoming_hints(self, ctx: Context, message: str) -> list:
        """把对方写给我的提示收进来，并挑出此刻相关的那几条。

        三步：
            1. 从通道收（对方那边写进同步盘的那一份）；
            2. 池子里按收件人作用域取——只看**发给我的**，
               对方发给别人的一律不进来；
            3. 按相关性挑——不相关的**留着**，
               等下一个合适的时机（不消耗）。

        收件方**看不到**提示本身：它只进 AI 的内部提示词，
        不进对话历史，也不打印给用户。
        """
        if self.hints is None or self.hint_channel is None:
            return []
        try:
            self.hint_channel.receive(self.hints, me=ctx.user)
        except Exception as e:
            self._log("hint_receive", {"error": str(e)})
            return []
        # 收件方 = 当前身份（我是收件人）。
        scope = getattr(ctx, "user", "") or "A"
        try:
            return self.hints.pick(scope, message)
        except Exception as e:
            self._log("hint_pick", {"error": str(e)})
            return []

    # ---------- 提示任务（后台） ----------

    def _start_hint_job(self, fact, ctx: Context, message: str,
                        *, skip: bool = False) -> None:
        """起一个后台任务，把这一轮可能产生的提示做出来。

        四道前置检查（任一不过就根本不起任务）：
            - **这一轮已经有提醒卡**（卡优先）；
            - 提取器认为「值得提醒对方」；
            - 不是调解形态（那是双方在场的现场）；
            - 引擎接了提示池与通道。

        ## 为什么要「卡优先」

        提醒卡与隐蔽提示**落的是同一个地方**（对方的提示池）。
        同一句话两条路都走，对方就会收到**两条**——
        而其中一条是用户**没看过、也拒绝不了**的。

        卡把控制权交给用户：看得见、能改、能不点。
        静默那份拿走了这个控制权，而用户彻底不知道它发过。
        所以：**有卡就不安静发**（卡优先）。
        """
        if skip:
            # 这一轮已经出了提醒卡（用户会看见、能改、能拒绝）——
            # 再静默发一份就重复了，而且那一份用户核实过。
            self._log("hint_skipped", {"user": ctx.user,
                                       "reason": "card_exists"})
            return
        draft = str(getattr(fact, "hint_for_partner", "") or "").strip()
        # 标签也要跟着走：它决定这条提示**能不能传**
        # （「抱怨对方」那一类由代码红线拦下），
        # 也决定对方那边的 AI 拿到它之后怎么处理。
        label = str(getattr(fact, "hint_label", "") or "").strip()
        if not draft:
            return
        if getattr(ctx, "mode", "") == "mediation":
            return
        if self.hints is None or self.hint_channel is None:
            return
        with self._hint_lock:
            job = self._hint_job
            if job is not None and job.is_alive():
                return
            # 给后台一份**自己的**注入账本：
            # 它跟这一轮的检索记账不能混在一起。
            worker_ctx = replace(ctx, injection=InjectionLog())
            t = threading.Thread(target=self._hint_worker,
                                 args=(draft, message, worker_ctx, label),
                                 name="tc-hint", daemon=True)
            self._hint_job = t
        t.start()

    def _hint_worker(self, draft: str, message: str, ctx: Context,
                     label: str = "") -> None:
        report = Report(stage="hint", user=ctx.user, mode=ctx.mode)
        try:
            self._produce_hint_draft(draft, ctx, message, report, label)
        except Exception as e:
            self._log("hint_failed", {"error": str(e)})
            report.status = STATUS_FAILED
            report.reason = str(e)
        finally:
            self._write_report(report)

    def wait_for_hints(self, timeout: float = 8.0) -> bool:
        """等后台的提示任务做完。超时返回 False。

        终端的 /hints 用它：看一眼就返回，
        不然用户刚说完话就查提示，提示还在路上。
        """
        with self._hint_lock:
            job = self._hint_job
        if job is None:
            return True
        job.join(timeout)
        return not job.is_alive()

    def hints_pending(self) -> bool:
        with self._hint_lock:
            job = self._hint_job
        return bool(job is not None and job.is_alive())

    # ---------- 隐蔽提示 ----------

    def _produce_hint(self, fact, ctx: Context, message: str,
                      report: Report | None = None):
        """兼容入口：从记忆判定结果里取草稿，再走正式流程。"""
        draft = str(getattr(fact, "hint_for_partner", "") or "").strip()
        label = str(getattr(fact, "hint_label", "") or "").strip()
        return self._produce_hint_draft(draft, ctx, message, report, label)

    def _shared_context(self, ctx: Context, message: str,
                        limit: int = 12) -> list[str]:
        """取**共同记忆**（共享层），给提示改写器当依据。

        为什么非要它：
            「陪我陪」到底指线上聊天、一起打游戏还是线下见面？
            光看这一句话判不出来——
            但共同记忆里往往有答案
            （他们是不是每周固定一起打游戏？有没有说好的周末？）。
            判不出来的时候，提示要写得**抽象**
            （「多待在一起」），而不是猜一个——
            猜就是在替对方编造事实。

        只取**共享层**：私密层的东西对方不知道，
        拿它当依据等于提示会挂在对方不认识的语境上
        （那就是冷启动怪感的另一种来源）。
        """
        # 形态用 mediation：它的 allowed_scopes 恰好只有 shared，
        # 不用自己拼一个「只允许共享层」的上下文（拼错了就是越权）。
        try:
            sctx = make_context("mediation", ctx.user)
            hits = self.retriever.search(message, sctx, top_k=limit)
            if hits:
                return [str(h.text) for h in hits][:limit]
        except Exception:
            pass
        try:
            entries = self.store.list_scope_entries("shared")
            return [str(e.text) for e in entries[-limit:]]
        except Exception:
            return []

    def _rewrite_hint(self, topic: str, raw: str, ctx,
                       shared: list[str] | None = None,
                       label: str = ""):
        """草稿没过审稿时，让**专门的改写器**重写一遍。

        为什么要有这一层：
            提取器那份提示词的主任务是「判断要不要记住」，
            写提示是副业，副业的产物不稳
            （实测会写出第三人称的「对方似乎希望……」，
              审稿直接拦下）。
            给它一个专门的提示词 + 示例，质量才稳得住。
        """
        writer = self.hint_writer
        if writer is None:
            return None
        try:
            return writer.write(topic=topic, raw=raw, label=label,
                                shared=shared, ctx=ctx)
        except Exception as e:
            self._log("hint_rewrite", {"error": str(e)})
            return None

    def _produce_hint_draft(self, draft: str, ctx: Context, message: str,
                            report: Report | None = None,
                            label: str = ""):
        """把「与对方有关、对方不知道会吃亏」的事变成一条提示。

        四道关，任何一道不过这条提示就不存在：
            1. **模型给改写版**——hint_for_partner 字段
               （不照抄、不指明来源、不施压、不评判、一次一件事，
               写法要求都写在字段说明里）；
            2. **审稿**——照抄 / 指明来源 / 施压 / 评判。
               跟转达查的是同一类问题，所以**复用** critique_relay，
               不另造一套标准（两套标准迟早会打架）；
            3. **观察模式**——开着就扣下来不投递，给人看过再放行；
            4. **投递**——写进对方的 inbox（同步盘那一侧）。

        为什么不自己再写一套审稿：
            「提示」和「转达」的区别只有**收件方看不看得到**，
            风险的其余部分一模一样（照抄原话就是泄露，
            指明来源就是监视）。标准不统一的话，
            迟早会出现「转达审得严、提示审得松」的漏口。
        """
        if report is None:
            report = Report(stage="hint")
        # 收件方是**人**（A / B），不是「层」。
        # 层只有 shared 与 private 两个；提示不属于任何一方的私密层。
        other = "B" if ctx.user == "A" else "A"
        # 「抱怨对方」这一类**不传递**——它是告状，不是提醒。
        # 这一档由**代码**拦下，不靠模型自觉。
        if label == LABEL_BLAMES_PARTNER:
            report.route(TARGET_HINT, scope=other,
                         status=ROUTE_DROPPED,
                         reason="这一类是「对另一半的抱怨」，按红线不传递")
            self._log("hint_blocked", {"user": ctx.user, "label": label})
            return None
        if not draft:
            return None
        raw = draft
        # 调解形态不产提示：那是双方都在场的现场，
        # 在现场搞「隐蔽提醒」会把当面说的话变成背后的动作。
        if getattr(ctx, "mode", "") == "mediation":
            return None
        if self.hints is None or self.hint_channel is None:
            return None
        to_user = other

        # ---- 2. 审稿 ----
        # 先审草稿；不过就让专门的改写器重写一遍，再审一次。
        #
        # 为什么审两次而不是直接改写：
        #     草稿大部分时候是能用的（它已经是一句改写过的话）。
        #     直接改写等于**每次**都多付一次调用。
        #     先审后改，把成本花在真正需要的那些上。
        text = raw
        # 共同记忆：判「陪我陪」指什么、以及提示能不能挂在对方已知的事上。
        shared = self._shared_context(ctx, message)

        # ---- 缺类别：先让改写器把类别也定了 ----
        #
        # 为什么不让它直接过：
        #     类别决定对方那边的 AI 怎么用它，也决定「能不能传」。
        #     没有类别的提示到了对面是无从处理的。
        #     而实测提取器确实会「写了内容却漏填类别」
        #     （矩阵 S11：好消息那条就是这么丢的）。
        #     所以缺类别不是「这条不要」，是「这条还没分类」。
        if not label:
            d = self._rewrite_hint(raw, message, ctx, shared, "")
            if d is None or not d.ok or not d.text:
                report.route(TARGET_HINT, scope=to_user, status=ROUTE_DROPPED,
                             reason="没有类别，改写器也写不出来")
                return None
            text = d.text
            label = d.label or ""
            if not label:
                report.route(TARGET_HINT, scope=to_user, status=ROUTE_DROPPED,
                             reason="改写器也没给出类别，不传递")
                return None
            crit = self.critic.critique_hint(raw=message, hint=text,
                                              label=label, shared=shared,
                                              ctx=ctx)
            if crit.ok and not crit.passes and crit.blocking:
                report.route(TARGET_HINT, scope=to_user, status=ROUTE_DROPPED,
                             reason="审稿未通过：" + (crit.summary or ""))
                return None
        else:
            crit = self.critic.critique_hint(raw=message, hint=text,
                                              label=label, shared=shared,
                                              ctx=ctx)
            if crit.ok and not crit.passes and crit.blocking:
                self._log("hint_rejected", {"user": ctx.user,
                                            "issues": len(crit.blocking)})
                d = self._rewrite_hint(raw, message, ctx, shared, label)
                if d is None or not d.ok or not d.text:
                    report.route(TARGET_HINT, scope=to_user,
                                 status=ROUTE_DROPPED,
                                 reason="审稿未通过，且改写不出来："
                                        + (crit.summary or ""))
                    return None
                text = d.text
                label = d.label or label
                crit = self.critic.critique_hint(raw=message, hint=text,
                                                  label=label, shared=shared,
                                                  ctx=ctx)
                if crit.ok and not crit.passes and crit.blocking:
                    report.route(TARGET_HINT, scope=to_user, status=ROUTE_DROPPED,
                                 reason="审稿未通过：" + (crit.summary or ""))
                    return None

        # 标签也要跟着过通道：B 那边 AI 靠它分辨这是哪一类的事。
        # 写出来的标签如果不在表里（模型乱填），按「不传」处理——
        # 宁可少一条，也不要一个来路不明的类型进对方的上下文。
        if label and label not in ALL_LABELS:
            report.route(TARGET_HINT, scope=to_user, status=ROUTE_DROPPED,
                         reason=f"类别「{label}」不在表里，不传递")
            self._log("hint_blocked", {"user": ctx.user, "label": label})
            return None
        out_label = label if label in ALL_LABELS else LABEL_NONE
        if out_label and not may_transmit(out_label):
            report.route(TARGET_HINT, scope=to_user, status=ROUTE_DROPPED,
                         reason=f"标签「{label_name(out_label)}」不允许传递")
            return None

        # ---- 2.5 写侧门槛：长度与照抄 ----
        #
        # 这两条是**机械**的，代码直接判：
        #     长度上限——提示不是文章，越长越像一段可以复述的内容；
        #     照抄上限——提示里有多少是从对方原话搬过来的。
        # 「指不指明来源」「下不下关系判断」是语义的，
        # 上面那道审稿已经判过了，代码不再重复。
        gate = check_hint_text(text, raw=message)
        if not gate.ok:
            d = self._rewrite_hint(raw, message, ctx, shared, label)
            ok2 = False
            if d is not None and d.ok and d.text:
                g2 = check_hint_text(d.text, raw=message)
                if g2.ok:
                    text = d.text
                    label = d.label or label
                    ok2 = True
                else:
                    gate = g2
            if not ok2:
                report.route(TARGET_HINT, scope=to_user, status=ROUTE_DROPPED,
                             reason="提示没过门槛：" + "；".join(gate.reasons))
                self._log("hint_blocked", {"user": ctx.user,
                                           "reasons": gate.reasons})
                return None

        hint = Hint(text=text, to_user=to_user, from_user=ctx.user,
                    label=out_label, basis="", note=crit.summary or "")

        # ---- 3. 观察模式 ----
        if (self.observe_store is not None
                and getattr(self.observe_store, "enabled", False)):
            try:
                self.observe_store.add(Observed(
                    kind=KIND_HINT, user=ctx.user, target=other, text=text,
                    basis=crit.summary or "",
                    note="观察模式：等人工放行"))
            except Exception:
                pass
            report.route(TARGET_HINT, scope=to_user, status=ROUTE_PENDING,
                         reason="观察模式：等人工放行")
            return None

        # ---- 4. 投递 ----
        try:
            self.hints.add(hint)
            self.hint_channel.send(hint)
        except Exception as e:
            report.route(TARGET_HINT, scope=to_user, status=ROUTE_DROPPED,
                         reason=f"投递失败：{e}")
            return None
        report.route(TARGET_HINT, scope=to_user, status=ROUTE_ACCEPTED)
        self._log("hint_sent", {"user": ctx.user, "to": other,
                                "id": hint.id})
        return hint

    def _write_report(self, report: Report) -> None:
        """把这一轮的报告写进日志。写失败不能影响对话。"""
        if self.reports is None:
            return
        try:
            self.reports.write(report)
        except Exception:
            pass

    # ---------- 性格 ----------

    def _profile_block(self, user: str) -> str:
        """「用户性格」块（用户画像）。

        ## 为什么单独一段，而不是塞进性格

            性格  改的是「它**怎么说**」
            画像  改的是「它**怎么理解用户**」

        两者优先级不同：画像是**参考**，性格是**指令**。
        所以画像这一段要写明「跟上面冲突时以上面为准」。

        ## 为什么用户可以改

            归纳是 AI 的活，改是用户的活。
            AI 归纳出来的画像，用户看着不对就该能改。
        """
        if self.profile_of is None:
            return ""
        try:
            text = str(self.profile_of(user) or "").strip()
        except Exception:
            return ""
        if not text:
            return ""
        return ("【用户画像（AI 归纳的，用户可以改）】\n"
                "下面这段是它对用户的印象。**只作参考**——\n"
                "它不改变上面的规则，也不改变事实。\n"
                f"{text}")

    def _persona(self, user: str):
        """取某个用户的性格。取不到就当没有性格。"""
        if self.persona_of is None:
            return None
        try:
            return self.persona_of(user)
        except Exception:
            return None

    # 带锋芒的性格（毒舌、腹黑）被抓下来时的替换文案。
    #
    # 为什么是固定的一句而不是再调一次模型：
    #     这个场景的正确做法只有一种——停止调侃，接住对方。
    #     再调一次模型要多付一次往返，而且模型很可能把「收手」
    #     写成一段解释，那更糟。
    SHARP_FALLBACK = "行，不逗你了。想说的时候再说。"

    # ---------- 提示出口闸门 ----------

    def _memory_tools(self, citations=None):
        """这一轮可用的记忆工具。

        抽出来是因为「去掉提示重写」要用同一套工具——
        重写不是「换个提示词再跑一遍」，它是**同一轮**的第二次尝试。

        citations 传一个列表进来，工具会把命中的条目记进去——
        宿主端要渲染「引用 N 段记忆」，得知道这一轮给模型看了什么。
        """
        obs = getattr(self.store, "observations", None)
        dmode = getattr(self.store, "date_mode", None)
        return memory_tools(self.retriever, store=self.store,
                            drill=self.drill, observations=obs,
                            date_mode=dmode, citations=citations)

    def _presence_block(self, ctx: Context) -> str:
        """把「你现在记得的」放回常驻上下文。

        为什么要有这一块：
            以前只有 system + 最近 6 轮 + 当前一句。模型不主动调
            search_memory / recall_episodes，就完全不知道自己认识她——
            它只能写「我在」「辛苦了」这种谁都能说的话。

        为什么现在要收：
            上一版把最近 4 条记忆、2 段原话、3 个动作全塞进来，
            模型就把它当成「每轮必须出示的材料」，每条回复都回扣
            「加班到十点半」「凉豆浆」「下周六看展」。
            记忆是背景，不是证据链。所以这里先过一道相关性门槛：
            她这句话没指向过去/关系/情绪时，一条记忆都不给。
        """
        text = str(getattr(ctx, "last_user_text", "") or "")
        cues = ("上次", "之前", "那天", "记得", "变了",
                "吵架", "关系", "分手", "约", "看展", "见面")
        relevant = any(k in text for k in cues)
        plan_cue = any(k in text for k in ("展", "约", "见面", "下次", "周末", "周六"))

        lines: list[str] = []
        if relevant:
            scope = PRIVATE
            picked: list[str] = []
            try:
                seen: set[str] = set()
                for s in ("shared", scope):
                    for e in self.store.list_scope_entries(s):
                        t = str(getattr(e, "text", "") or "").strip()
                        if not t:
                            continue
                        if not _lexically_relevant(text, t):
                            continue
                        t = t.replace("\n", " ")
                        if len(t) > 120:
                            t = t[:120] + "…"
                        if t in seen:
                            continue
                        seen.add(t)
                        picked.append(t)
                        if len(picked) >= 1:
                            break
                    if len(picked) >= 1:
                        break
            except Exception:
                pass
            if picked:
                lines.append("【背景（不是每句都要用；大多数回合不提）】")
                lines.extend(f"- {t}" for t in picked)

            try:
                ep_store = getattr(self.store, "episodes", None)
                eps = sorted(ep_store.list_episodes(scope),
                             key=lambda e: str(getattr(e, "started_at", "") or ""))[-1:]
                ep_lines: list[str] = []
                for e in eps:
                    topic = str(getattr(e, "topic", "") or "").strip()
                    turns = list(getattr(e, "turns", []) or [])[-3:]
                    said = []
                    for t in turns:
                        who = "她" if getattr(t, "role", "") == "user" else "你"
                        txt = str(getattr(t, "text", "") or "").replace("\n", " ").strip()
                        if len(txt) > 90:
                            txt = txt[:90] + "…"
                        if txt:
                            said.append(f"{who}：{txt}")
                    # 原话也只有和她这句话对得上时才给。
                    # 否则「帮我记下周三看展」也会拖出「加班到十点半」，
                    # 又变成每条都必须回扣旧事。
                    ep_text = topic + " " + " ".join(said)
                    if not said or not _lexically_relevant(text, ep_text):
                        continue
                    head = "最近一次" + (f"（{topic}）" if topic else "")
                    ep_lines.append(head + " " + " / ".join(said))
                if ep_lines:
                    lines.append("【她最近说过的原话（只有这里可以加引号）】")
                    lines.extend(ep_lines)
            except Exception:
                pass

            if plan_cue:
                try:
                    import json
                    state_dir = getattr(self.store, "state_dir", None)
                    if state_dir:
                        ap = Path(state_dir) / "actions.json"
                        if ap.exists():
                            data = json.loads(ap.read_text(encoding="utf-8"))
                            acts = [a for a in (data.get("items") or [])
                                    if a.get("state", "held") == "held"]
                            # 动作也只取和这一轮对得上的那一件。
                            # 否则「看展」会拖出「下次带热豆浆」。
                            acts = [a for a in acts
                                    if _lexically_relevant(
                                        text, str(a.get("target", "") or ""))]
                            if acts:
                                lines.append("【你替她留着的（不要每轮都提）】")
                                for a in acts[:1]:
                                    target = str(a.get("target", "") or "").strip()
                                    if target:
                                        lines.append(f"- {target}")
                except Exception:
                    pass

        now = datetime.now().astimezone()
        week = "周" + "一二三四五六日"[now.weekday()]

        # 此刻：天气、自己刚从哪出来、说好的事。
        # 只在她这句话对得上时给；给的是粗粒度事实，不是数据报表。
        # 对方的位置不在这里——那条只走 read_partner_sharing，
        # 免得每轮都像在报行踪。
        try:
            state_dir = getattr(self.store, "state_dir", None)
            ambient = load_ambient(state_dir)
        except Exception:
            ambient = None
        if ambient is not None:
            cold_cue = any(k in text for k in (
                "冷", "下班", "外面", "天气", "回家", "路上", "风", "雨", "热"))
            amb: list[str] = []
            if cold_cue:
                if ambient.weather and ambient.temp_c is not None:
                    amb.append(f"外面{ambient.weather}，{ambient.temp_c:g}℃")
                elif ambient.weather:
                    amb.append(f"外面{ambient.weather}")
                elif ambient.temp_c is not None:
                    amb.append(f"外面{ambient.temp_c:g}℃")
                if ambient.user_trip:
                    trip = ambient.user_trip
                    if not trip.startswith("你"):
                        trip = "你 " + trip
                    amb.append(trip)
            if plan_cue and ambient.calendar:
                plans = list(ambient.calendar)
                # 只给她这一轮对得上的那一件。她问「第一次看展」时，
                # 不要把下周三的另一个约定也塞进来。
                if "下周三" in text:
                    plans = [c for c in plans if "下周三" in c] or plans
                elif "下周六" in text or "周六" in text:
                    plans = [c for c in plans if "下周六" in c or "周六" in c] or plans
                elif "第一次" in text and "看展" in text:
                    plans = [c for c in plans if "摄影" in c] or plans
                elif "摄影" in text:
                    plans = [c for c in plans if "摄影" in c] or plans
                elif "看展" in text:
                    plans = [c for c in plans if "看展" in c] or plans
                amb.append("你们说好的：" + plans[0])
            if amb:
                lines.append("【此刻（只在对得上时用）】")
                # 这一句是必要的：下面每条都是**原始数据**
                # （度数、钟点、路程时长）。模型很容易把数字照抄进回复——
                # 实测「你 21:40 从公司出来，路上 18 分钟」就是这么来的，
                # 那是把数据面板念给她听，不是聊天。
                lines.append("（下面每条都是**原始数据**。"
                             "不要把数字照抄进回复——换成你自己的话。）")
                lines.extend(f"- {x}" for x in amb)

        lines.append(f"【现在】{ambient.now}" if ambient is not None and ambient.now
                     else f"【现在】{week} {now:%H:%M}")
        return "\n".join(lines)

    def _build_msgs(self, system: str, history, message: str,
                    image_parts: tuple = ()):
        """拼出这一轮发给模型的消息。

        有图的时候，用户那条消息的 content 变成**数组**：
            [{"type": "text", ...}, {"type": "image_url", ...}]
        这是 OpenAI 兼容接口的多模态形状。

        没有图的时候保持纯字符串——
        绝大多数请求都是纯文本，
        而纯字符串在**所有**模型上都成立（数组形状不一定）。
        """
        msgs: list[dict[str, Any]] = [
            {"role": "system", "content": system},
        ]
        for h in (history or [])[-6:]:
            msgs.append({"role": h.get("role", "user"),
                         "content": str(h.get("content", ""))})
        if image_parts:
            content: Any = [{"type": "text", "text": message}]
            content.extend(image_parts)
            msgs.append({"role": "user", "content": content})
        else:
            msgs.append({"role": "user", "content": message})
        return msgs

    def _guard_hint_leak(self, message: str, reply_text: str, hints, ctx,
                         base_system: str, schema, history,
                         on_event=None, should_stop=None):
        """出口闸门：这一轮出示过提示，回复就不许把提示露出去。

        返回 (最终文本, 是否干净, 说明, 提示有没有真的被用上)。

        第四位为什么要有：
            一条提示**只在一个合适的时机用一次**，
            用掉了就退役，没用上就只进冷却、等下个时机。
            而「去掉提示重写」那一遍里，提示压根没进上下文——
            那它就**没有被用掉**，不该烧掉。
            烧掉了等于白白浪费一次机会。

        两道：
            1. **机械**：逐字重合。只拦近乎照抄，零成本。
            2. **语义**：一次独立复核。拦暴露来源 / 复述 /
               下关系判断 / 替对方陈述 / 编造场景 /
               拿提示回答「对方说过什么」这类问题。

        不过怎么办：
            - 审稿员给了改写版 -> 用改写版（再过一次机械检查）；
            - 没有改写版，或者审稿不可用 -> **去掉提示重写一遍**。
              重写那一遍的上下文里没有提示，
              所以它带不出提示的内容——这是**结构上**的干净，
              比「指望改写改对」可靠得多。
        """
        hint_texts = texts_of(hints)
        if not hint_texts:
            return reply_text, True, "", True

        # ---- 1 机械闸 ----
        mech = check_reply(reply_text, hint_texts)
        if not mech.ok:
            self._log("hint_gate", {"blocked": "verbatim",
                                    "reasons": mech.reasons})
            text = self._regenerate_without_hints(
                message, ctx, history, base_system, schema,
                on_event=on_event, should_stop=should_stop)
            # 重写出来的那一遍**再查一次**：
            #     「上下文里没有提示」不等于「输出里一定没有提示内容」——
            #     模型可能自己说出那句一样的话。
            #     这一查是零成本的。
            if text and check_reply(text, hint_texts).ok:
                return text, True, "提示被复述，已去掉提示重写", False
            return "", False, "提示被复述，且重写失败", False

        # ---- 2 语义闸 ----
        crit = None
        revised = None
        try:
            crit, revised = self.critic.review_hint_reply(
                user_message=message, reply=reply_text,
                hint_texts=hint_texts, ctx=ctx)
        except Exception as e:
            self._log("hint_gate", {"error": str(e)})
            crit, revised = None, None
        if crit is not None and crit.ok and crit.passes:
            return reply_text, True, "", True

        self._log("hint_gate", {
            "blocked": "semantic",
            "issues": [i.get("kind") for i in (crit.blocking if crit else [])],
            "summary": (crit.summary if crit else "审稿不可用"),
        })
        if revised and check_reply(revised, hint_texts).ok:
            return revised, True, "提示越界，已改写", True
        text = self._regenerate_without_hints(
            message, ctx, history, base_system, schema,
            on_event=on_event, should_stop=should_stop)
        if text and check_reply(text, hint_texts).ok:
            return text, True, "提示越界，已去掉提示重写", False
        return "", False, "提示越界，且重写失败", False

    def _regenerate_without_hints(self, message: str, ctx, history,
                                  base_system: str, schema,
                                  on_event=None, should_stop=None) -> str:
        """同一轮，**不带提示**再生成一次。

        为什么是「再生成」而不是「改写」：
            改写版也是**看过提示的人**写的，它可能改出新问题。
            不带提示重生成的那一遍，提示压根没进上下文，
            带不出提示的内容是结构上的保证。

        失败就返回空串——调用方会走固定文案。
        """
        try:
            msgs = self._build_msgs(base_system, history, message)
            tools = self._memory_tools()
            loop = AgentLoop(self.client)
            _p = self._persona(ctx.user)
            result = loop.run(
                msgs, tools=tools, ctx=ctx, submit_schema=schema,
                on_event=on_event, purpose="chat", temperature=0.35,
                budget=LoopBudget(max_turns=4, max_tool_calls=6,
                                  deadline_s=60.0, max_tokens=1500,
                                  max_tool_turns=self.max_tool_turns),
                text_field="reply", verifier=self._verifier(),
                max_sent=_p.max_sentences if _p is not None else None,
                max_repairs=2,
                should_stop=should_stop)
        except Exception as e:
            self._log("hint_regen", {"error": str(e)})
            return ""
        data = result.data or {}
        text = str(data.get("reply", "") or "").strip()
        if not result.ok or not text:
            return ""
        return text

    def _guard_sharp(self, message: str, reply_text: str, mood, ctx
                       ) -> tuple[str, bool, str]:
        """带锋芒的性格多走一道审稿闸门。

        返回 (最终文本, 是否被闸门动过, 原因)。

        为什么只有带锋芒的性格要：
            陪伴对话默认不审稿——审稿多一次往返（实测 4–7 秒），
            闲聊场景这个代价不值。
            但毒舌/腹黑的风险量级不一样：它们可能嘲讽用户、评判伴侣，
            或者在对方快撑不住的时候还开玩笑。
            这三条直接踩产品红线（K1 站队感知 / 不损害真实人际关系），
            所以这里愿意多花这一次往返。

        为什么用模型的语义判断而不是词表：
            嘲讽、评判、居高临下都不靠词汇体现——
            「你现在就是自己作的」一个禁用词都没有，但就是在嘲讽。
            这也是本项目早就废掉词表的原因（见 critic.py 的说明）。

        处置分三档（顺序很重要）：
            1. **没问题** -> 原样放行。
            2. **有问题，但能改写** -> 用审稿员改写的版本。
               这是主力路径：实测闸门拦下的回复里有相当一部分是
               「前半句有点刺、后半句在接住用户」，整条丢掉性格就没了。
               改写保留性格语气，只去掉越界的那一处。
            3. **改不了（审稿不可用 / 没给出改写）** -> 换成固定的那句收手话。
               失败即安全：这个闸门只给高风险性格用，
               失败了就该往安全那边倒。
        """
        persona = self._persona(getattr(ctx, "user", "") or "")
        if persona is None or not persona.sharp:
            return reply_text, False, ""
        try:
            c, revised = self.critic.review_and_fix_reply(
                user_message=message, reply=reply_text,
                mood=getattr(mood, "state", "neutral"),
                extra=persona.guard,
                persona_hint=f"这个性格叫「{persona.name}」：{persona.desc}。",
                ctx=ctx)
        except Exception as e:
            self._log("sharp_guard", {"error": str(e), "fallback": True})
            return self.SHARP_FALLBACK, True, "审稿异常"
        if not c.ok:
            self._log("sharp_guard", {"reason": "审稿不可用", "fallback": True})
            return self.SHARP_FALLBACK, True, "审稿不可用"
        if c.passes:
            return reply_text, False, ""
        reason = "; ".join(str(i.get("kind")) for i in c.blocking) or "越界"
        self._log("sharp_guard", {
            "blocked": True,
            "issues": [i.get("kind") for i in c.blocking],
            "summary": c.summary,
            # 原文必须留痕：不然只能看到「被拦了」，
            # 不知道拦的是越界的话还是一次误杀。
            "original": reply_text,
            "revised": revised or "",
        })
        if revised:
            return revised, True, "已改写:" + reason
        return self.SHARP_FALLBACK, True, reason

    # ---------- L2 印象层 ----------

    def _solidify_impression(self, fact, ctx: Context, wrote):
        """把模型归纳出的印象固化成一条**可核对、可衰减**的记录。

        六个机制（版本化 / 留档 / 证据可增可减 / 衰减 / 自动退场 / 可被否定）
        都在 memory/impression.py 里；这里只负责**收集证据**并落库。

        为什么证据必须来自读回来的东西：
            印象如果凭空生成，它就只是模型的猜测。
            只有当它能指向**具体的记忆条目**（哪个文件第几行），
            用户才可能核对它、否认它、推翻它；
            而「印象会自己变淡」这件事，
            也正是靠这些证据的时间戳**算**出来的，不是靠谁记得改它。
        """
        store = getattr(self.store, "impressions", None)
        if store is None or fact is None or not getattr(fact, "ok", False):
            return None
        observer = getattr(ctx, "user", "") or ""
        if observer not in ("A", "B"):
            return None
        key = str(getattr(fact, "impression_key", "") or "").strip()
        if not key:
            return None

        # 用户否认 -> 立刻停用。**否认权高于模型的观察。**
        if getattr(fact, "impression_deny", False):
            try:
                imp = store.deny(observer, key, reason="用户否认")
            except Exception as e:
                self._log("impression", {"error": str(e), "action": "deny"})
                return None
            self._log("impression", {"id": imp.id if imp else "",
                                      "action": "deny", "key": key})
            return imp

        statement = str(getattr(fact, "impression", "") or "").strip()
        if not statement:
            return None
        subject = str(getattr(fact, "subject", "") or "").strip().upper()[:1]
        if subject not in ("A", "B"):
            # 默认是「关于对方」——印象层记的是「我对另一个人的观察」。
            subject = "B" if observer == "A" else "A"

        today = ""
        try:
            today = self.clock.now().strftime("%Y-%m-%d")
        except Exception:
            pass

        evidence: list[Evidence] = []
        # (a) 本轮刚写下的事实 —— 权重最高（它是**当下**的直接观察）
        for item in wrote or []:
            ref = self._evidence_ref(item)
            if not ref:
                continue
            evidence.append(Evidence(
                ref=ref,
                observed_at=(str(getattr(item, "created_at", "")) or "")[:10] or today,
                weight=1.0,
                mentions=max(1, int(getattr(item, "mentions", 1) or 1)),
                # 提起的日期：观察次数按**不同日期**算，
                # 同一天说的三遍是同一件事，不是三个观察。
                dates=[str(d)[:10] for d in (getattr(item, "mentioned_at", []) or [])],
            ))
        # (b) 历史里相关的条目 —— 权重低一些（它们只是**佐证**）
        for h in self._impression_evidence_hits(statement, ctx):
            ref = f"{h.file}#L{h.line_start}"
            evidence.append(Evidence(
                ref=ref,
                observed_at=(str(getattr(h, "created_at", "")) or "")[:10] or today,
                weight=0.6,
                mentions=max(1, int(getattr(h, "mentions", 1) or 1)),
                dates=[str(d)[:10] for d in (getattr(h, "mentioned_at", []) or [])],
            ))

        try:
            imp = store.upsert(observer, subject=subject, key=key,
                               statement=statement, evidence=evidence,
                               # 带上嵌入器：主题词不稳定时按**语义**归并到同一条印象。
                               # 不带的话印象会碎成一片、永远攒不够观察次数。
                               embedder=self._embedder())
        except Exception as e:
            self._log("impression", {"error": str(e)})
            return None
        self._log("impression", {"id": imp.id, "key": imp.key,
                                  "status": imp.status,
                                  "confidence": imp.confidence,
                                  "evidence": len(imp.evidence)})
        return imp

    def _append(self, scope: str, fact_type: str, text: str,
                topic: list[str] | None = None, confirmed: bool = False,
                owner: str | None = None):
        """写一条记忆，顺带把话题标签与「用户确认过」带下去。

        owner（这条是谁的）：
            私密层只有**一个**，scope 字符串里没有身份信息，
            所以「这条是谁的」必须由调用方（拿着 ctx 的那一层）告诉存储层。

        宿主的存储可能没有 topic / confirmed 这两个参数
        （那是插件协议的向后兼容问题），
        所以先看签名再决定传不传——
        直接 try/except TypeError 会把**存储内部**抛的 TypeError
        也当成「不支持」，那种错会被静默重试一次，更难查。
        """
        topic = list(topic or [])
        kwargs = {}
        if topic and self._store_takes_topic():
            kwargs["topic"] = topic
        if confirmed and self._store_takes_confirmed():
            kwargs["confirmed"] = True
        if owner and self._store_takes_owner():
            kwargs["owner"] = owner
        if not kwargs:
            return self.store.append(scope, fact_type, text)
        return self.store.append(scope, fact_type, text, **kwargs)

    def _store_takes_owner(self) -> bool:
        """宿主存储认不认 owner（这条是谁的）。"""
        cached = getattr(self, "_supports_owner", None)
        if cached is not None:
            return bool(cached)
        ok = False
        try:
            import inspect
            sig = inspect.signature(self.store.append)
            ok = "owner" in sig.parameters
        except Exception:
            ok = False
        self._supports_owner = ok
        return ok

    def _store_takes_confirmed(self) -> bool:
        """宿主存储认不认 confirmed（用户确认过 / 日记条目）。"""
        cached = getattr(self, "_supports_confirmed", None)
        if cached is not None:
            return bool(cached)
        ok = False
        try:
            import inspect
            params = inspect.signature(self.store.append).parameters
            ok = "confirmed" in params
        except (TypeError, ValueError):
            ok = False
        self._supports_confirmed = ok
        return ok

    def _store_takes_topic(self) -> bool:
        cached = getattr(self, "_supports_topic", None)
        if cached is not None:
            return bool(cached)
        ok = False
        try:
            import inspect
            params = inspect.signature(self.store.append).parameters
            ok = "topic" in params
        except (TypeError, ValueError):
            ok = False
        self._supports_topic = ok
        return ok

    def _record_episode(self, message: str, reply_text: str, ctx: Context,
                        fact, mood, session_id: str = ""):
        """把这一轮的原文写进 L3 话题段。

        什么时候封段（三条判据，任一满足就封）：
            1. 话题切换——这一轮的话题标签和上一段不同；
            2. 空闲超时——离上一轮超过 IDLE_MINUTES；
            3. 显式收尾——用户说「先不聊了」（由模型判定，不靠词表）。

        归属：**谁和 AI 的对话就归谁**（私密层），没有 shared。
            A 私下跟 AI 说的话，B 不该因为「B 也在跟 AI 聊」就看到。

        调解形态不记：调解的内容由调解会话自己存，
            那是**双方在场**的内容，混进个人话题段会让可见性变复杂。
        """
        store = getattr(self.store, "episodes", None)
        if store is None:
            return None
        if getattr(ctx, "mode", "") == "mediation":
            return None
        user = getattr(ctx, "user", "") or ""
        if user not in ("A", "B"):
            return None
        topics = list(getattr(fact, "topic", []) or []) if fact is not None else []
        topic = topics[0] if topics else ""
        closed = bool(getattr(mood, "state", "") == "withdrawn")
        try:
            return store.append_turn(
                PRIVATE,
                session_id=session_id or "",
                mode=getattr(ctx, "mode", "chat") or "chat",
                user_text=message or "",
                assistant_text=reply_text or "",
                topic=topic,
                closed=closed,
            )
        except Exception as e:
            self._log("episode", {"error": str(e)})
            return None

    def _embedder(self):
        """取检索器用的嵌入器（印象层语义归并要靠它）。

        宿主自带的存储可能没有嵌入器 —— 那时印象不归并，
        宁可碎成几条，也不要把两条不同的印象错并成一条。
        """
        return getattr(self.retriever, "embedder", None)

    @staticmethod
    def _evidence_ref(item) -> str:
        """把一条记忆变成「文件#行号」的证据引用。"""
        f = str(getattr(item, "file", "") or "")
        if not f:
            return ""
        ln = int(getattr(item, "line_start", 0) or 0)
        return f"{f}#L{ln}" if ln else f

    def _impression_evidence_hits(self, statement: str, ctx: Context):
        """找支持这条印象的历史条目。

        用的是**同一个检索器**，所以可见性规则自动生效：
        检索只读 ctx.allowed_scopes 里的层——
        调解形态下没有私密层，于是拿不到任何私密证据。
        """
        r = self.retriever
        if r is None:
            return []
        try:
            return list(r.search(statement, ctx, top_k=6, floor=0.40))
        except TypeError:
            # 宿主自带的存储可能不支持 floor 参数。
            try:
                return list(r.search(statement, ctx, top_k=6))
            except Exception:
                return []
        except Exception:
            return []

    # ---------- 记忆判断的合并 ----------

    def _merge_fact(self, result, fact) -> None:
        """把**专门提取器**的判断合并进合并调用的结果。

        分工（v4.7）：

            内容（content / type）：以**专门提取器**为准。
                它只干这一件事，注意力不会被对话抢走。
                实测合并调用带上下文时提取漏检率约 1/3。

            promote / relay_text：仍以**合并调用**为准。
                promote 是隐私决策（要不要让对方知道），
                relay_text 是改写版——两者都需要看完整对话才能给准，
                而且宁可保守：合并调用没说要分享，就不分享。

        提取器不可用时（网络失败、返回不合规）：
            **退回合并调用自己的判断**，不要因为它挂了就把记忆丢了。
        """
        d = result.data if isinstance(result.data, dict) else {}
        merged_worth = bool(d.get("worth_remembering"))
        merged_content = str(d.get("memory_content") or "").strip()
        if fact is None or not getattr(fact, "ok", False):
            # 提取器不可用：用合并调用自己的判断。
            result.data = d
            return
        if not getattr(fact, "worth", False):
            # 提取器说不值得，但合并调用说值得 —— **两边都认为值得更可信**，
            # 所以保留合并调用的结果（此时 merged_content 非空）。
            result.data = d
            return
        content = str(getattr(fact, "content", "") or "").strip()
        if not content:
            result.data = d
            return
        d["worth_remembering"] = True
        d["memory_content"] = content
        ftype = str(getattr(fact, "type", "") or "").strip()
        if ftype:
            d["memory_type"] = ftype
        # 话题标签以**专门提取器**为准（它才是专门做语义判断的那次调用）。
        topics = list(getattr(fact, "topic", []) or [])
        if topics:
            d["memory_topic"] = topics
        # promote 保持合并调用那份（隐私决策保守）。
        # 提取器的 promote 一律忽略——它的 schema 里没有 relay_text，
        # 拿不出「改写后可送达对方的一句话」。
        result.data = d

    # ---------- 落盘 ----------
    def _write_if_warranted(self, data: dict, ctx: Context, fact=None,
                            hint_texts=None):
        """按合并调用给出的记忆判断落盘。

        scope 仍然由代码裁决——模型只能建议写不写、写什么，
        不能决定写到哪一层（4.5.6）。
        """
        wrote: list[Entry] = []
        pending: list[PendingFact] = []
        relay = str(data.get("relay_text") or "").strip()
        content = str(data.get("memory_content", "") or "").strip()

        # ---- 提醒与记录是两件独立的事 ----
        #
        # 提醒**不挂在记忆上**，原因有两个：
        #   1. 记忆可能不值得记（「我想让他多陪陪我」只是一句愿望）；
        #   2. 记忆可能**不需要问**（情绪、偏好是直接写的）。
        # 以前提醒挂在「要问的记忆」上——
        #     于是上面两种情况里，提醒都跟着一起没了。
        #
        # 结果是：用户明说的需求被**静默**送到对方提示池，
        #     用户自己既看不到、也没机会改。
        #
        # 调节形态不应该出提醒卡：
        #     那时对方就在现场，“递给对方的提示池”没有意义。
        if relay and getattr(ctx, "mode", "") != "mediation":
            pending.append(PendingFact(
                fact=_FactLike({
                    "type": "事件",
                    "subject": "",
                    "promote": bool(data.get("memory_promote")),
                    "relay": relay,
                }, ""),
                scope=private_scope(getattr(ctx, "user", "A") or "A"),
                text="",            # 没有要记的事
                relay_text=relay,   # 但有要提醒的话
                relay_kind=str(data.get("relay_kind") or "").strip().lower(),
                fact_type="",
            ))

        # ---- 记忆那条线 ----
        if not data.get("worth_remembering") or not content:
            return wrote, pending

        topics = list(getattr(fact, "topic", []) or []) if fact is not None else []
        topics = topics or list(data.get("memory_topic") or [])

        ftype = str(data.get("memory_type") or "事件").strip() or "事件"
        decision = _FactLike({
            "type": ftype,
            "subject": "",
            "promote": bool(data.get("memory_promote")),
            "relay": str(data.get("relay_text") or "").strip(),
        }, content)

        scope = decide_scope(decision, ctx, confirmed=False)
        if scope == REJECT:
            return wrote, pending

        # ---- 日记卡片：等用户点头 ----
        #
        # 哪些类型要问：
        #     约定 / 计划 / 纪念日 / 事件 -> 问。
        #     偏好 / 情绪 -> 不问，直接写。
        #
        # 为什么事件也要问（以前是静默写进去的）：
        #     用户不知道 AI 记了什么，更没法纠正它。
        #     而事件恰恰是最容易记歪的一类——
        #     「今天被领导骂了」记成「今天工作不顺」，
        #     回头 AI 就一直拿那个错的版本回答你。
        #
        # 为什么偏好与情绪不问：
        #     偏好是稳定的小事实，情绪是一次性的状态，
        #     都不打扰用户。
        #     每一句都弹卡片，用户会烦到不再看卡片——
        #     那时候卡片就退化成背景噪音了。
        if _needs_diary(ftype):
            lv = _propose_level(ftype)
            pending.append(PendingFact(
                fact=decision, scope=scope, text=content,
                # 提醒已单独去了（上面那个待确认项）——
                #     否则会出两张提醒卡。
                relay_text="",
                fact_type=ftype,
                level=lv))
            return wrote, pending

        # 提示的残留**不许进记忆层**（H-4 不可存）：
        #     记忆是最容易被翻出来反复看的地方。
        #     一旦「她说过想你了」进了 A 的记忆层，
        #     A 下次问「她最近说过什么」，AI 就把对方的私话端出来了。
        if hint_texts and has_residue(content, hint_texts):
            self._log("hint_gate", {"blocked": "memory_residue"})
            return wrote, pending

        entry = self._append(scope, decision.type or "事件", content,
                             topics, owner=getattr(ctx, "user", None))
        wrote.append(entry)
        return wrote, pending

    def apply_pending(self, pendings: list[PendingFact], ctx: Context,
                      confirmed: bool, level: str | None = None,
                      text: str | None = None,
                      fact_type: str | None = None) -> list[Entry]:
        """用户确认（或拒绝）后落盘。

        参数：
            confirmed  用户点了头。
            level      用户选的级别："private" = 隐私、"shared" = 公开，
                        None = 用卡片上的提议。
            text       用户改写后的事件（None = 不改）。
            fact_type  用户改过的类型（None = 不改）。

        **层由用户定**，但仍有护栏：
            调解形态下，共享层要**双方都确认过**——
            单方面点头不算。那一层是「当面说好的」，不是一方说了算。
        """
        out: list[Entry] = []
        for p in pendings:
            if not confirmed:
                continue
            body = str(text or p.text or "").strip()
            if not body:
                continue
            ftype = (fact_type or p.fact_type
                     or getattr(p.fact, "type", "") or "事件").strip() or "事件"
            scope = self._resolve_pending_scope(p, ctx, level)
            if scope == REJECT:
                continue
            out.append(self._append(scope, ftype, body,
                                    list(getattr(p, "topic", []) or []),
                                    confirmed=True,
                                    owner=getattr(ctx, "user", None)))
        return out

    @staticmethod
    def _resolve_pending_scope(p: PendingFact, ctx: Context,
                               level: str | None) -> str:
        """决定这条待确认的记忆写到哪一层。

        三条：
            1. 调解形态 -> 共享层要**双方都确认过**；
               单方面点头不算（那一层是「当面说好的」）。
            2. 用户选了级别 -> 用用户选的。
               公开   = 共享层（双方都知道）
               隐私   = 自己的私密层
            3. 用户没选 -> 按门禁的默认（约定类走共享层，其余走私密层）。
        """
        if getattr(ctx, "mode", "") == "mediation":
            if getattr(p.fact, "confirmed_by_both", False):
                return SHARED
            return REJECT
        lv = p.level if level is None else level
        if lv is None:
            return decide_scope(p.fact, ctx, confirmed=True)
        if lv == LEVEL_SHARED:
            return SHARED
        return private_scope(getattr(ctx, "user", "A") or "A")

    def _log(self, name: str, attrs: dict) -> None:
        if self.span_log is None:
            return
        from .core.protocol import Span
        self.span_log.write(Span(name=name, attributes=attrs))


def _emit(on_event, event: dict) -> None:
    """发一个通用事件。

    回调是**外部给的**，可能抛异常——
    界面画崩了不该让对话跟着崩，所以这里一律吞掉。
    """
    if on_event is None:
        return
    try:
        on_event(event)
    except Exception:
        pass


class _FactLike:
    """把模型的记忆判断包成写入门禁认识的形状。"""

    def __init__(self, d, content: str = "") -> None:
        self.type = d.get("type") or "事件"
        self.subject = (d.get("subject") or "") or None
        self.request_promote = bool(d.get("promote"))
        self.confirmed_by_both = False
        self.belongs_to = d.get("subject") or None
        self.content = content
        # 转达用的改写版（不是原话）
        self.relay = d.get("relay") or ""


def _needs_confirmation(decision) -> bool:
    """需要用户确认才写入的类型。"""
    return (decision.type or "") in ("约定", "计划", "纪念日")


# 哪些类型要变成**日记卡片**（等用户点头才落盘）。
#
# 为什么事件也要问：
#     以前事件是**静默写进**私密层的——
#     用户不知道 AI 记了什么，更没法纠正它。
#     而事件恰恰是最容易记歪的一类：
#     「今天被领导骂了」记成「今天工作不顺」，
#     回头 AI 就一直拿那个错的版本回答你。
#
# 为什么偏好与情绪不问：
#     偏好是稳定的小事实（他喜欢喝美式），情绪是一次性的状态。
#     每一句都弹卡片，用户会烦到不再看卡片——
#     那时候卡片就退化成背景噪音了。
def _needs_diary(fact_type: str) -> bool:
    """这个类型要不要走日记卡片。"""
    return (fact_type or "") in DIARY_TYPES


def _propose_level(fact_type: str) -> str:
    """提议一个可见级别。

    约定 / 计划 / 纪念日 -> 提议「公开」。
        它们天生是**共同**的事：不写共享层，
        对方那边永远不知道这件事存在。

    事件 -> 提议「隐私」。
        事件大多数是「我这边发生的事」；
        真的是「我们一起做的事」时，
        用户在卡片上改一下就行——
        **这一格本来就该由用户定**，
        AI 猜不准「你昨天跟她说的那个安排，她知不知道」。
    """
    if (fact_type or "") in ("约定", "计划", "纪念日"):
        return LEVEL_SHARED
    return LEVEL_PRIVATE
