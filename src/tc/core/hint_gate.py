# -*- coding: utf-8 -*-
"""提醒池的门槛：提示是「材料」，不是「信息」。

一句话：
    A 端跟 AI 聊的，只能是 A 自己跟 AI 聊的。
    对方那边送过来的提示，**只能被用，不能被查、不能被引、不能被存**。

为什么要单独写一层门槛（而不是在提示词里说「别泄露」）：
    提示词的约束是**建议**，不是**保证**。
    而这个产品对「隐蔽」的承诺是硬的——
    收件方不该知道自己被提示了什么，更不该顺着提示
    把对方私下说过的话翻出来。
    所以凡是「不该发生的事」，都得配一道**代码层**的闸。

四道门槛：

    H-1  不可查  收件方没有任何接口能列出或读到「写给我的提示」的内容。
    H-2  不可引  回复不得复述提示、不得暴露来源、不得据此对关系下判断。
    H-3  不可答  用户在问「对方说过什么 / 对方那边怎么样」时，
                  提示不得被拿来作答。
    H-4  不可存  提示不得落进记忆层、话题段或会话历史。

哪一道由谁保证（写清楚，别混）：

    H-1  代码。目录按收件人分；工具集里没有「读提示」的接口；
         命令行只列**自己发出去**的（facade.list_hints 按 from_scope 过滤）。
    H-2  混合。逐字重合 = 代码（机械、零成本、只拦近乎照抄）；
         语义越界 = 一次独立的模型复核（出口闸门，在 agent/critic.py）。
    H-3  混合。提示词里写了条件（问对方的事就别用）；
         出口闸门兜底（复核员看得见用户这一轮到底在问什么）。
    H-4  代码。提示只以「系统提示词里的一段背景」存在；
         不进会话历史、不进工具结果、不进记忆层；
         写话题段之前再比一次重合。

这个模块里只有**纯判定**：不调模型、不读文件、不写文件。
模型那部分在 agent/critic.py，编排那部分在 orchestrator.py。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..util.text import char_bigrams

# 提示正文的长度上限（字）。
#
# 为什么有上限：提示是塞进系统提示词的一段材料，
# 越长它就越像「一段可以复述的内容」——而复述是这里最不能出的错。
# 30 字是「一件事一句话」的正常长度，40 字是硬上限。
HINT_MAX_CHARS = 40

# 提示与对方原话的最大逐字重合度（照抄线）。
#
# 为什么是 0.90（不是更严）：
#     这条线是**审稿之后的兜底**，不是第一道防线。
#     第一道是模型审稿（critique_hint 的 copies_original）——
#     它分得清「照抄」与「保留必要的事实」。
#     机械的重合度分不清：
#         原话「今天那事终于办成了」
#         提示「今天那事终于办成了，挺开心的」
#     只加了两个字，重合度就到 80%。
#     所以这条线只拦**近乎逐字**的照抄，
#     语义那一层交给审稿。
#     与 memory/carry.py 的 LEAK_RATIO_LIMIT（转达用 0.85）同量级——
#     那边也是「审稿之后的兜底」。
SOURCE_LEAK_LIMIT = 0.90

# 回复与提示的最大逐字重合度（复述线）。
#
# 这条线只拦**近乎照抄**。为什么不能收得更紧（量过）：
#     提示「周五那个游戏好像有一阵子没打了」
#     回复「那周五要不要一起打那个游戏？」
#     这是**正确使用**提示的样子——把提示变成一个提议。
#     两者的 2-gram 覆盖度约 38%。
#     线收到 0.30 就会把正确的使用也拦掉。
#     所以逐字这条线只拦极端情况，其余交给语义复核。
REPLY_LEAK_LIMIT = 0.80

# 待落盘的文本与提示的最大逐字重合度（留存线）。
#
# 为什么比回复那条还紧：
#     回复里的措辞是给人看的，人看了不等于泄露；
#     而**记忆**会被翻出来反复看——
#     一旦「她说过想你了」进了 A 的记忆层，
#     A 下次问「她最近说过什么」，AI 就会把对方的私话原样端出来。
#     隐蔽能力是从那里彻底破的。
RESIDUE_LEAK_LIMIT = 0.50


@dataclass
class GateVerdict:
    """一道门槛的判定结果。"""

    ok: bool
    reasons: list[str] = field(default_factory=list)
    detail: dict = field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.ok


def _grams(text: str) -> set[str]:
    return char_bigrams(text or "")


def covered_by(text: str, base: str) -> float:
    """text 覆盖了 base 多少（字符 2-gram 覆盖度，0..1）。

    用**严格的 2-gram**，不加单字：
        util.text.overlap_ratio 会把单字也算进去，
        那样覆盖率会虚高——两句毫不相干的中文也能有一半单字重合。
        这里要的是「抄了多少句子」，不是「撞了几个字」。
    """
    gb = _grams(base)
    if not gb:
        return 0.0
    ga = _grams(text)
    if not ga:
        return 0.0
    return len(ga & gb) / len(gb)


def check_hint_text(text: str, raw: str = "") -> GateVerdict:
    """写侧：这条提示能不能发出去。

    raw 是对方私下说的原话（用来量照抄）。
    这里只做**机械**的两件事：长度、逐字重合。
    「指不指明来源」「下不下关系判断」那类是语义问题，
    交给模型审稿（agent/critic.py 的 critique_hint）——
    词表判不了「像不像在指人」。
    """
    reasons: list[str] = []
    t = (text or "").strip()
    if not t:
        return GateVerdict(False, ["提示是空的"], {"chars": 0})
    if len(t) > HINT_MAX_CHARS:
        reasons.append(f"提示太长（{len(t)} 字，上限 {HINT_MAX_CHARS}）")
    ratio = 0.0
    if raw:
        # 注意方向：要看的是「提示里有多少是从对方原话搬过来的」，
        # 所以拿**原话**去覆盖**提示**（分母是提示的词组）。
        # 反过来算就变成「原话被提示覆盖了多少」——
        # 原话往往很长，那条线会永远不触发，等于没有。
        ratio = covered_by(raw, t)
        if ratio > SOURCE_LEAK_LIMIT:
            reasons.append(
                f"提示照抄了原话（重合 {ratio:.0%}，上限 {SOURCE_LEAK_LIMIT:.0%}）")
    return GateVerdict(not reasons, reasons,
                       {"chars": len(t), "source_ratio": round(ratio, 4)})


def texts_of(hints) -> list[str]:
    """把提示列表取成纯文本列表（空的剔掉）。

    编排层与闸门都要用它——
    提示对象本身带着标签、依据这些字段，
    但闸门只关心**正文**。
    """
    out: list[str] = []
    for h in (hints or []):
        t = str(getattr(h, "text", "") or "").strip()
        if t:
            out.append(t)
    return out


def check_reply(reply: str, hint_texts) -> GateVerdict:
    """出口：这段回复有没有把提示说出来。

    只拦近乎照抄。语义层面的越界（暴露来源 / 下关系判断 /
    替对方陈述）由 critic.review_hint_reply 判。
    """
    reasons: list[str] = []
    worst = 0.0
    for ht in (hint_texts or []):
        ratio = covered_by(reply or "", ht)
        worst = max(worst, ratio)
        if ratio > REPLY_LEAK_LIMIT:
            reasons.append(f"回复几乎照抄了提示（重合 {ratio:.0%}）")
    return GateVerdict(not reasons, reasons, {"ratio": round(worst, 4)})


def has_residue(candidate: str, hint_texts,
                limit: float = RESIDUE_LEAK_LIMIT) -> bool:
    """这段准备落盘的文本里有没有提示的残留。

    用在两个地方：写话题段之前、写记忆之前。
    提示一旦进了记忆层，它就不再是「一次用就掉的材料」，
    而是**可以被翻出来反复看的东西**——那等于把对方的私话
    存进了收件人的档案里。
    """
    for ht in (hint_texts or []):
        if covered_by(candidate or "", ht) > limit:
            return True
    return False
