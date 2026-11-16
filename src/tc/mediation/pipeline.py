# -*- coding: utf-8 -*-
"""翻译流程。

调解是唯一不允许降级到本地小模型的场景：它的输出会被两个人当作
「对方的真实意思」来读，一次质量差的翻译比不翻译更容易造成偏袒感知（4.4.6）。
所以这里的降级终点是「明确告知暂时无法翻译」，而不是拿本地结果凑合。

流程：
    Step 1  生成四行（模型）
    Step 2  校验格式（代码）—— 不合法就带提示重试一次
    Step 3  渲染（代码，同一模板）
    Step 4  审稿（模型，独立一次调用）—— 站队 / 偏心 / 编造 / 越界
    Step 5  有 blocking 问题 -> 带问题修订一轮 -> 再审
    Step 6  仍不过 -> 保守措辞
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..core.protocol import Context
from ..llm.client import Client
from ..llm.providers.base import TargetError
from .session import Session, assert_translatable
from .translate import (
    CONSERVATIVE, TRANSLATE_SYSTEM, Translator, Translation,
)


# 推理模型（MiniMax-M3 一类）的思维链也算在 max_tokens 里。
# 实测：思维链用掉 60-320 token，给 300 会被截断成不完整的四行，
# 导致解析失败、翻译整体退回到保守措辞。所以这里必须留足余量。
TRANSLATE_MAX_TOKENS = 2000


def _messages(session: Session) -> list[dict]:
    a = session.statements.get("A") or ""
    b = session.statements.get("B") or ""
    return [
        {"role": "system", "content": TRANSLATE_SYSTEM},
        {"role": "user", "content": f"A 说：{a}\nB 说：{b}"},
    ]


def translate_session(session: Session, client: Client,
                      ctx: Context) -> Translation:
    assert_translatable(session)     # Step 3 硬门

    src_a = session.statements.get("A") or ""
    src_b = session.statements.get("B") or ""

    translator = Translator(client)
    try:
        return translator.translate(src_a=src_a, src_b=src_b, ctx=ctx)
    except TargetError as e:
        return Translation(text_for_a=CONSERVATIVE, text_for_b=CONSERVATIVE,
                           degraded=True, reason=f"远端不可用: {e}")
