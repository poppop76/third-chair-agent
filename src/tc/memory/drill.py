# -*- coding: utf-8 -*-
"""L4 分级下钻：增益 + 停止条件（全部可算）。

为什么要有这一层（docs/memory-design.md 第 2 章）：
    四层记忆（L1 事实 / L2 印象 / L3 情景 / L4 原始）不能一次全倒给模型：
    那既超预算，又会把不相关的过程材料混进答案。
    所以要有**下钻策略**——先查结论，不够再查过程。

    但「够不够」不能靠模型说。模型看到一个搜索结果就会倾向于
    觉得「够了」或者「不够」，那是**感觉**，不是**判据**。
    所以停止条件全部写成**可算的量**：
    token 数、增益、覆盖的时间跨度、独立证据条数、硬上限。

    「可解释比聪明重要」：每���次下钻都留痕，
    事后能复核「为什么停在 L1」。

五个停止条件（任一满足就停）：
    ① 预算用完    —— 累计 token 超过上限
    ② 增益不足    —— 这一层带来的**新**内容太少（说明下面也没有了）
    ③ 跨度已够    —— 已覆盖的时间跨度够长（这事「有历史」了）
    ④ 证据已够    —— 该话题的独立证据条数够了
    ⑤ 硬上限      —— 再老也不查

增益怎么算（纯计算，不涉及模型）：
    gain = (新召回 token − 与已有内容重复的部分) / 新召回 token
    重复的部分用字符 2-gram 覆盖度算：中文短句不用分词器也能测出
    「这段话是不是已经说过了」。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterable, Sequence

from ..core.protocol import Context
from ..util.text import char_bigrams

# 一次检索的 token 预算。
#
# 为什么是 3600：远端模型的上下文很大，但**塞进去的每一段都要模型读**，
# 读得多不等于记得住——而且无关材料会稀释相关材料。
# 3600 字大约是「一个话题的几轮对话」，够回答大部分问题，
# 又不至于把模型淹掉。
DEFAULT_BUDGET_TOKENS = 3600

# 增益下限：低于它就说明再往下挖也挖不出新东西了。
#
# 为什么是 0.15：0.15 大约意味着「新内容只占一成」——
# 那点新内容多半是噪声，而不是答案。
DEFAULT_MIN_GAIN = 0.15

# 已覆盖的时间跨度够长就停（天）。
#
# 为什么是 365：一个问题如果已经覆盖了一年，
# 再往前挖多半是无关的旧账。
DEFAULT_MAX_SPAN_DAYS = 365

# 独立证据条数够了就停。
#
# 为什么是 3：一条是**事件**，三条才是**模式**。
# 这和印象层的门槛是同一个数（那里也是 3 次不同日子的观察）。
DEFAULT_EVIDENCE_MIN = 3

# 硬上限：不管怎样最多拿这么多条。
DEFAULT_HARD_LIMIT = 12

# 「够回答」的默认判据：检索器的强相关线。
#
# 为什么复用它：那条线本来就是「够相关才给 agent 看」，
# 用它当「这一层直接回答了」的判据，**不多造一个阈值**。
DEFAULT_STRONG_FLOOR = 0.52

# 停止原因
STOP_BUDGET = "预算用完"
STOP_LOW_GAIN = "增益不足"
STOP_SPAN = "跨度已够"
STOP_EVIDENCE = "证据已够"
STOP_LIMIT = "硬上限"
STOP_ALL_DONE = "已到最后一层"
STOP_ANSWERED = "本层已回答"
STOP_SATURATED = "本层已饱和"


def estimate_tokens(text: str) -> int:
    """粗略估计一段文字的 token 数。

    没有分词器，也不该为了这个引入一个。
    规则（对中文够用）：
        - CJK 字符按 1 字 ≈ 1 token
        - 其它字符按 4 个 ≈ 1 token

    **它是估计，不是精确值**——但停止条件要的是
    「别超过大概这么多」，不是「正好几个 token」。
    差个 10% 不影响判断。
    """
    if not text:
        return 0
    cjk = 0
    other = 0
    for ch in text:
        if "\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f":
            cjk += 1
        else:
            other += 1
    return int(cjk + math.ceil(other / 4))


@dataclass
class DrillLevel:
    """一层检索源。

    name 只是给人看的（留痕用）。
    fetch(query, ctx) 返回该层的召回结果（list[Hit] 或 list[Document]）。
    """

    name: str
    fetch: Callable[[str, Context], list]
    # 这一层最多取几条
    top_k: int = 6


@dataclass
class DrillTrace:
    """一层下钻的留痕。"""

    level: str = ""
    hits: int = 0
    tokens: int = 0
    new_tokens: int = 0
    gain: float = 0.0
    stop: str = ""          # 非空 = 在这一层停下
    detail: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "level": self.level,
            "hits": self.hits,
            "tokens": self.tokens,
            "new_tokens": self.new_tokens,
            "gain": round(self.gain, 4),
            "stop": self.stop,
            "detail": dict(self.detail),
        }


@dataclass
class DrillResult:
    """一次分级下钻的结果。"""

    items: list = field(default_factory=list)
    trace: list[DrillTrace] = field(default_factory=list)
    total_tokens: int = 0
    stop_reason: str = ""

    def summary(self) -> str:
        """一行人话版留痕。"""
        if not self.trace:
            return ""
        parts = []
        for t in self.trace:
            s = f"{t.level} {t.hits}条({t.tokens}tok)"
            if t.gain:
                s += f" gain {t.gain:.2f}"
            parts.append(s)
        tail = f" → 停止({self.stop_reason})" if self.stop_reason else ""
        return " → ".join(parts) + tail


class DrillController:
    """分级下钻的策略器。

    **它只做编排**：每一层怎么查是各层自己的事，
    它只决定「查完这一层，还往下走不走」。
    """

    def __init__(self, *, budget_tokens: int = DEFAULT_BUDGET_TOKENS,
                 min_gain: float = DEFAULT_MIN_GAIN,
                 max_span_days: int = DEFAULT_MAX_SPAN_DAYS,
                 evidence_min: int = DEFAULT_EVIDENCE_MIN,
                 hard_limit: int = DEFAULT_HARD_LIMIT,
                 strong_floor: float | None = None) -> None:
        self.budget_tokens = budget_tokens
        self.min_gain = min_gain
        self.max_span_days = max_span_days
        self.evidence_min = evidence_min
        self.hard_limit = hard_limit
        # 「够回答」的判据：这一层有一条强命中。
        # 默认用检索器的 strong_floor（0.52）——那条线本来就是
        # 「够相关才给 agent 看」，用它不多造一个阈值。
        self.strong_floor = (DEFAULT_STRONG_FLOOR if strong_floor is None
                             else float(strong_floor))
        # 留痕：最近一次下钻
        self.last_trace: DrillResult | None = None

    # ---------- 主流程 ----------

    def run(self, query: str, ctx: Context,
            levels: Sequence[DrillLevel]) -> DrillResult:
        result = DrillResult()
        seen_grams: set[str] = set()
        seen_dates: list[datetime] = []
        evidence = 0
        stop = ""

        for i, level in enumerate(levels):
            if stop:
                break
            try:
                items = list(level.fetch(query, ctx) or [])
            except Exception:
                items = []
            items = items[:level.top_k]
            # 硬上限是**截断**，不是事后才发现。
            # 事后才发现的话，这一层已经把超量的内容塞进上下文了——
            # 上限就只是个记录，不是限制。
            room = self.hard_limit - len(result.items)
            if room <= 0:
                items = []
            elif len(items) > room:
                items = items[:room]

            tokens = 0
            dup = 0
            for it in items:
                text = _text_of(it)
                t = estimate_tokens(text)
                tokens += t
                grams = char_bigrams(text)
                if grams:
                    covered = len(grams & seen_grams) / len(grams)
                    dup += int(t * covered)
                seen_grams |= grams
            new_tokens = max(0, tokens - dup)
            gain = (new_tokens / tokens) if tokens > 0 else 0.0

            result.items.extend(items)
            result.total_tokens += new_tokens
            evidence += _evidence_of(items)

            best = _best_strength(items)
            tr = DrillTrace(level=level.name, hits=len(items), tokens=tokens,
                            new_tokens=new_tokens, gain=gain,
                            detail={"best": round(best, 4)})
            result.trace.append(tr)

            # ---- 停止条件（顺序即优先级）----
            #
            # 第一条最重要：**本层已回答**。
            # 「读到哪停：够回答就停」是设计稿写死的那条，
            # 它必须排在所有资源类条件之前——
            # 理由再挖下去是**有代价**的：
            # 多出来的原文会稀释相关材料，还会占模型的注意力。
            if best >= self.strong_floor:
                stop = STOP_ANSWERED
            elif len(result.items) >= self.hard_limit:
                stop = STOP_LIMIT
            elif result.total_tokens >= self.budget_tokens:
                stop = STOP_BUDGET
            elif _span_days(seen_dates, items) >= self.max_span_days:
                stop = STOP_SPAN
            elif evidence >= self.evidence_min:
                stop = STOP_EVIDENCE
            elif tokens > 0 and gain < self.min_gain:
                # **空结果不是「增益不足」。**
                #
                # 增益不足的意思是「这一层有东西，但和已有的高度重复，
                # 说明再往下挖也挖不出新的」——
                # 而**这一层什么都没有**恰恰是最该往下钻的情况：
                # L1 没记、印象也没有，但 L3 的原话里可能有。
                # 把空结果当成增益不足，会让下钻在最该继续的时候停下——
                # 那是这个控制器最要命的错法。
                stop = STOP_LOW_GAIN
            elif len(items) >= level.top_k and level.top_k > 0:
                # 本层已**饱和**：这一层给满了，再往下挖也是重复。
                stop = STOP_SATURATED
            elif i == len(levels) - 1:
                stop = STOP_ALL_DONE
            tr.stop = stop
            if stop:
                break

        result.stop_reason = stop
        self.last_trace = result
        return result


def _text_of(item) -> str:
    """从召回项里取出正文（Hit / Document / 字符串 都认）。"""
    if isinstance(item, str):
        return item
    for attr in ("text", "page_content"):
        v = getattr(item, attr, None)
        if isinstance(v, str):
            return v
    return ""


def _meta_of(item) -> dict:
    meta = getattr(item, "metadata", None)
    if isinstance(meta, dict):
        return meta
    return {}


def _best_strength(items: Iterable) -> float:
    """这一层最强的命中有多强（cosine 与 keyword 取大）。

    为什么取大而不是加权：和检索器的过滤规则一致——
    「两个证据通道里至少一个够强就保留」。
    语义弱但字面像的那类（关键词通道）不能被埋掉。
    """
    best = 0.0
    for it in items:
        cos = float(getattr(it, "cosine", 0.0) or 0.0)
        kw = float(getattr(it, "keyword", 0.0) or 0.0)
        best = max(best, cos, kw)
    return best


def _evidence_of(items: Iterable) -> int:
    """这一层提供了多少**独立证据**。

    L1 的每条事实算 1 条；L2 的每条印象算它自己的证据条数
    （印象是**多条事实的归纳**，一条印象顶多条证据）。
    """
    n = 0
    for it in items:
        meta = _meta_of(it)
        n += int(meta.get("evidence_count", 1) or 1)
    return n


def _span_days(seen_dates: list[datetime], items: Iterable) -> int:
    """已覆盖的时间跨度（天）。"""
    for it in items:
        d = _date_of(it)
        if d is not None:
            seen_dates.append(d)
    if len(seen_dates) < 2:
        return 0
    return int((max(seen_dates) - min(seen_dates)).total_seconds() // 86400)


def _date_of(item):
    meta = _meta_of(item)
    raw = meta.get("created_at") or getattr(item, "created_at", "") or ""
    if not raw:
        return None
    try:
        d = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d
