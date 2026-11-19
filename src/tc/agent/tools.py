# -*- coding: utf-8 -*-
"""记忆工具：让模型自己决定查什么。

旧版做法：
    每轮对话前，先用用户这句话去检索一次记忆，把召回的片段拼进提示词。
    这是「先检索后生成」——不管这句 话需不需要记忆，都先查一遍。

现在做法：
    把检索做成工具，由模型在需要时调用。
    「我下周有什么安排」这类问题，模型会主动去查；
    「今天做了红烧肉」这种不需要记忆的寒暄，模型不会查。

为什么这不只是省一次检索：
    1. 检索词可以迭代。第一轮用原句查不准，模型看到结果后可以换个词再查——
       这是「先检索后生成」做不到的。
    2. 一次可以查多个角度（实测 MiniMax 会并行发多个 search_memory）。
    3. 召回质量提升。预先塞进去的片段模型可能无视，
       而模型主动查出来的结果，它知道「这是我特意去查的」。
    4. 少一次检索 = 少一次延迟。实测一次检索 30–80 ms，
       而远端模型一次往返 3–7 秒——检索不是瓶颈，但也不是白花的。

边界（不可协商）：
    工具的实现**只读 ctx.allowed_scopes 里的层**。
    模型能决定查什么，不能决定能查什么。
    私密层在陪伴模式下对方永远查不到，因为那个目录根本不会被打开。
"""

from __future__ import annotations

from typing import Any

from ..core.protocol import Context
from .loop import ToolSpec


def _stamp(h) -> str:
    """给一条记忆打上时间与频次标签。

    为什么必须有（v4.7）：
        实测：同一条内容隔 10 天说了 3 次，召回 3 条 score 完全相同、
        没有日期没有次数。模型拿到的是三行一模一样的话，
        既说不出「你上周也说过」，也看不出「周一累 → 周五好了」的变化。

        带上日期与次数之后，模型能说出的东西完全不一样：
        「你 3 月 1 号、11 号都提过这事」——
        这句才像人话，也是**记忆真正起作用**的样子。
    """
    bits = []
    d = (h.created_at or "")[:10]
    if d:
        bits.append(d)
    if h.mentions and h.mentions > 1:
        bits.append(f"提过{h.mentions}次")
    if h.is_neighbor:
        bits.append("邻近")
    return (" · " + " · ".join(bits)) if bits else ""

def memory_tools(retriever, *, store=None, top_k: int = 6) -> list[ToolSpec]:
    """构造记忆检索工具。

    retriever.search(query, ctx, top_k) 已经把 allowed_scopes 的过滤
    写死在实现里，所以这里不需要（也不能）再做一层过滤。
    """

    def search(args: dict[str, Any], ctx: Context | None) -> str:
        query = str(args.get("query", "")).strip()
        if not query:
            return "检索词为空，请给出具体的关键字或短语。"
        if ctx is None:
            return "没有可用的会话上下文。"
        try:
            # 用**强相关线**：不够相关的记忆根本不给模型看。
            #
            # 理由（实测）：宽松线下，问一个记忆里没有答案的问题，
            # 模型也会从召回结果里抓一条不相干的来回答——
            # 噪声的相似度中位 0.467、最高 0.514，宽松线拦不住。
            # 强相关线 0.52 是量出来的分界点（负样本误召 0/4）。
            floor = getattr(retriever, "strong_floor", None)
            hits = retriever.search(query, ctx, top_k=top_k, floor=floor,
                                   expand=True)
        except Exception as e:
            return f"检索失败：{type(e).__name__}: {e}"
        if not hits:
            # 说得明确一点，让模型知道「真的没有」而不是「可能没查到」。
            return (f"没有找到与「{query}」足够相关的记忆。"
                    f"如果用户问的就是这件事，就说你这边没有记录，"
                    f"不要从别的记忆里挑一条相近的来回答。")
        lines = []
        for h in hits:
            scope_label = "共享" if h.scope == "shared" else "仅自己可见"
            lines.append(f"[{scope_label}{_stamp(h)}] {h.text}")
        return "\n".join(lines)


    def list_shared(args: dict[str, Any], ctx: Context | None) -> str:
        """列出共享层的事实（双方都知道的那些）。

        可选地传 query：**传了就按相关性过滤**（强相关线），
        不传才是「概览」语义（最近 20 条）。

        为什么要有这个区分：之前它不看问题，直接返回最近 20 条——
        模型拿到的可能全是与问题无关的记录，然后把它们当答案列出来
        （实测：「我们下个月有什么安排」-> 列了一堆不相干的）。
        """
        if ctx is None or store is None:
            return "没有可用的会话上下文。"
        if "shared" not in ctx.allowed_scopes:
            return "当前情境不允许读取共享层。"

        query = str(args.get("query", "") or "").strip()
        if query and retriever is not None:
            try:
                floor = getattr(retriever, "strong_floor", None)
                hits = retriever.search(query, ctx, top_k=top_k, floor=floor)
            except Exception:
                hits = []
            if not hits:
                return f"共享层里没有与「{query}」足够相关的记录。"
            return "\n".join(f"[{h.fact_type}] {h.text}" for h in hits)

        try:
            entries = store.list_scope_entries("shared")
        except Exception:
            return "读取共享记忆失败。"
        rows = []
        for e2 in entries[-20:]:
            rows.append(f"[{e2.fact_type}] {e2.text}")
        if not rows:
            return "共享层目前没有记录。"
        return "\n".join(rows[-20:])

    return [
        ToolSpec(
            name="search_memory",
            description=(
                "在可见的记忆里检索片段。用户提到过去的事、约定、计划、"
                "纪念日，或问「我们之前说过什么」时调用。"
                "可以用多个不同的关键词分别调用，拿到更全的结果。"
                "闲聊、寒暄、不涉及既往信息时不要调用。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "检索词。越具体越好，"
                                       "例如「美术馆」「十月二十五」「约定」",
                    },
                },
                "required": ["query"],
            },
            handler=search,
        ),
        ToolSpec(
            name="list_shared",
            description=(
                "列出共享层里双方都知道的记录（约定、计划、纪念日等）。"
                "当需要确认「我们共同知道些什么」时调用。"
                "只想看与某件事相关的记录时，把关键词放进 query。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "可选。只想看与某件事相关的记录时传它；"
                                       "不传就是列出共享层最近的记录。",
                    },
                },
            },
            handler=list_shared,
        ),
    ]
