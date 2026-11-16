# -*- coding: utf-8 -*-
"""主动消息：模型写正文，代码定边界。

旧版怎么做的：
    用一个字典按 fact_type 选开头词（「你们说好」「你们计划」「快到你们的日子了」），
    再拼一句「—— 要我帮你们准备一下吗？」。

为什么换掉：
    1. 拼出来的句子很机械。同一条模板用十次，用户能听出来。
    2. 开头词和事实类型对不上时会很尴尬——
       一条「情绪」类型的事实被套上「你们说好」，读起来完全不对。
    3. 它没法表达「这件事对你们意味着什么」。
       一句「你们说好十月25号一起去看美术馆」是复述，
       一句「下周三了，美术馆那个约还算数吗」才是惦记。

现在的做法：
    模型拿事实 + 上下文，写一条**具体的**主动消息。
    代码负责边界：只能基于给到的事实写，必须带依据行，不许提私密层。

    边界写死在提示词 + 代码校验里，而不是靠「模型应该不会」——
    因为模型确实会写「我记得她说过…」，而那可能是私密层的内容。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..agent.channel import Channel, as_tool


BASIS_PREFIX = "—— 依据："

# 依据不交给模型：立项书 4.1.1 的决策权表把
# 「主动消息的触发依据与模板」归给代码。
# 模型写的依据会带上「我们说好」这种把 AI 写进关系里的说法，
# 而依据是每条消息都要给用户看的（3.1 的承诺）。
COMPOSE_SCHEMA = {
    "type": "object",
    "properties": {
        "message": {
            "type": "string",
            "description": "主动消息的正文。1-2 句，具体、自然，像朋友想起来一件事。",
        },
    },
    "required": ["message"],
}

COMPOSE_SYSTEM = """你在帮异地恋的两个人中的**一方**，写一条主动想起某件事的消息。

这条消息的接收人正和伴侣异地。你主动开口，是想让他想起你们之间的一件事。

要求：
1. **具体**。不要泛泛地说「想起你」「最近还好吗」。
   要把那句话里真实存在的信息用上——日期、地点、事情、说过的话。
2. **自然**。像想起某件事顺口说一句，不像推送通知，不像客服。
3. **不越界**。只依据给到的事实。**绝对不要提对方的私密内容**——
   你只知道「你们说好了一起去看美术馆」，不知道也不该知道别的。
4. **不制造焦虑**。不要写「你多久没理我了」这种施压的话。
5. **不替对方表态**。不要假设对方现在的心情或想法。
6. 长度 1-2 句。
7. **不要自称「我们」「咱」**。你不在这段关系里——
   那两个人是「你们」，你是提起这件事的旁观者。

只调用 submit 提交正文即可，依据由系统自动附加。"""


def load_pool(path: Path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    return [d for d in data if isinstance(d, dict)]


@dataclass
class Composed:
    """一条主动消息。"""

    body: str = ""
    basis: str = ""
    key: str = ""
    ok: bool = False
    degraded: bool = False     # 正文被审稿拦下，已退回纯客观模板
    critique: Any = None


class Composer:
    """用模型写主动消息。"""

    def __init__(self, client, *, channel: Channel | None = None,
                 critic: Any = None) -> None:
        self.client = client
        self.channel = channel or Channel(
            client, submit_tool=as_tool("submit", "提交主动消息", COMPOSE_SCHEMA))
        # 审稿员：专查「把 AI 自己放进这段关系里」这类问题。
        from ..agent.critic import Critic
        self.critic = critic or Critic(client)

    def compose(self, *, fact: dict, ctx=None, now=None) -> Composed:
        """基于一条共享层事实写一条主动消息。"""
        fact_type = fact.get("fact_type", "约定")
        text = fact.get("text", "")
        prompt = (f"事实类型：{fact_type}\n"
                  f"事实内容：{text}\n\n"
                  f"请写一条主动提起这件事的消息。")

        msgs = [
            {"role": "system", "content": COMPOSE_SYSTEM},
            {"role": "user", "content": prompt},
        ]
        # token 预算：推理模型的思维链和答案共用 max_tokens。
        # 400 会截断在思维链里——正文一个字都没产出，
        # 看起来像「生成失败」，其实是预算不够。
        # 实测思维链要 150–400 token，答案本身 100–200。
        res = self.channel.submit(msgs, schema=COMPOSE_SCHEMA,
                                  purpose="compose", temperature=0.7,
                                  max_tokens=1200, ctx=ctx)
        if not res.ok or not isinstance(res.data, dict):
            return Composed(ok=False)

        body = str(res.data.get("message", "")).strip()
        ready = str(fact.get("ready_text") or "").strip()
        if ready:
            # 转达：正文就是那个改写版，**不再让模型改一遍**。
            #
            # 转达有它自己的审稿（critique_relay，创建时跑过）：
            # 查的是「照抄 / 指明来源 / 施压 / 评判」。
            # 主动消息那套审稿**不适用**——
            # 它的标准是「共同记忆提醒」：
            # 「泛泛的关心」是 blocking、没有具体信息是 blocking，
            # 而转达恰恰是「一句没有具体事实的邀请」，
            # 用那套标准审它，每一条转达都会被拦下来。
            #
            # 依据行也**不带**：转达的出处是「某人托我带的」，
            # 写出来就等于把来源点破，「隐蔽」直接失效。
            # 转达链的透明性由**账本**保证——
            # 转出方随时能看到送出去的原文与状态。
            # 代价：对方可能注意到有些主动消息没有出处标注。
            # 我们接受这个代价，因为点破来源会让这个能力完全失效。
            return Composed(body=ready, basis="", key=fact.get("key", ""),
                            ok=True)
        if not body:
            return Composed(ok=False)

        # 依据行由代码拼：立项书 4.1.1 把它归给代码。
        # 这样依据一定是可核对的（哪一层的哪一条事实），
        # 而且不含任何第一人称——模型写的依据会带
        # 「想起我们说好的……」，那又把它写进关系里了。
        fact_type = fact.get("fact_type", "约定")
        basis = f"{BASIS_PREFIX}{fact_type} · {text}"

        # ---- 审稿（独立一次调用：审 + 改）----
        # 查的是翻译审稿查不到的东西：这条消息有没有把 AI 自己
        # 放进这段关系里（「我想你」「我等你好久了」、
        # 「我们说好的」这种把 AI 写成事件当事人的说法）、
        # 有没有施压、有没有泛泛的关心。
        crit, revised = self.critic.review_and_fix_proactive(
            fact=text, message=body, ctx=ctx)

        if revised:
            # 审稿员给了改写版本 -> 采用它，但要复审。
            # 改写可能引入新问题，所以再走一次「只看 blocking」的检查。
            recheck = self.critic.critique_proactive(
                fact=text, message=revised, ctx=ctx)
            if recheck.ok and not recheck.blocking:
                return Composed(body=revised, basis=basis,
                                key=fact.get("key", ""), ok=True,
                                critique=recheck)
            # 改完还有阻断问题 -> 退回纯客观模板
            return Composed(body=_objective_fallback(text), basis=basis,
                            key=fact.get("key", ""), ok=True,
                            degraded=True, critique=recheck)

        if crit.ok and not crit.passes and crit.blocking:
            # 拦下了但改不出来 -> 退回纯客观模板。
            # 不是丢弃：这条消息该说的事还是该说，
            # 只是不许带任何情感色彩，也不许把 AI 写进关系里。
            return Composed(body=_objective_fallback(text), basis=basis,
                            key=fact.get("key", ""), ok=True,
                            degraded=True, critique=crit)
        return Composed(body=body, basis=basis,
                        key=fact.get("key", ""), ok=True, critique=crit)


def _objective_fallback(fact_text: str) -> str:
    """审稿不通过时的纯客观兜底。

    用「你们」称呼那两个人——第三把椅子的定位就是旁观者，
    不自称「我们」，也不把自己的情绪放进去。
    这条消息可能很干，但它绝不会被读成「AI 想你了」。
    这是立项书 4.1.4 说的「可退化为纯模板」。
    """
    t = (fact_text or "").strip()
    if not t:
        return "你们之前约过一件事。"
    return f"你们约好的：{t}。"


def compose_shared(candidate: dict) -> tuple[str, str, str]:
    """兼容旧接口：模板拼装（不再作为产品路径使用）。"""
    text = candidate.get("text", "").strip()
    fact_type = candidate.get("fact_type", "约定")
    lead = {
        "约定": "你们说好",
        "计划": "你们计划",
        "纪念日": "快到你们的日子了",
    }.get(fact_type, "你们提到过")
    body = f"{lead}{text} —— 要我帮你们准备一下吗？"
    basis = f"{BASIS_PREFIX}{candidate.get('file', '')}"
    return body, basis, candidate.get("key", "")


def compose_pool(item: dict) -> tuple[str, str, str]:
    """兼容旧接口：资讯池消息。"""
    title = (item.get("title") or "").strip()
    body = f"看到一条讲「{title}」的内容，想到你们。"
    basis = f"{BASIS_PREFIX}资讯池 ·「{title}」"
    return body, basis, f"pool:{item.get('id', '')}"
