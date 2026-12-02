"""写入门禁。

scope 在这里被最终决定，模型无权指定（4.5.6）。规则按顺序：
    1. 调解形态 -> 只有「双方都确认」的条目才写共享层，其余拒绝；
    2. 约定 / 计划 / 纪念日 -> 共享层（天然是双方的共同事实，需确认）；
    3. 其余 -> 私密层，归 subject 所有；subject 未知则归当前用户。

**promote（用户明确说「这个要让她知道」）不再影响 scope。**
它现在触发的是**转达**：原话留在私密层，另外由模型给出一个
改写后可送达的版本，走转达通道给对方（见 memory/carry.py）。

为什么反转：
    「帮我跟 TA 说一声，我最近有点难过」——用户要的是**诉求**被听见，
    不是**原话**被看见。
    旧语义会把「我最近有点难过」原样写进共享层，
    那正是这个产品承诺过不会发生的事。
"""

from __future__ import annotations

from typing import Protocol

from .scope import SHARED, private_scope


class FactLike(Protocol):
    type: str
    subject: str | None
    request_promote: bool
    confirmed_by_both: bool
    belongs_to: str | None


REJECT = "__reject__"

JOINT_TYPES = frozenset({"约定", "计划", "纪念日"})


def decide_scope(fact: FactLike, ctx, *, confirmed: bool = False) -> str:
    """返回 scope 字符串，或 REJECT 表示不写入。"""
    if ctx.mode == "mediation":
        if fact.confirmed_by_both and confirmed:
            return SHARED
        return REJECT

    if ctx.mode == "private":
        return private_scope(ctx.user)

    # chat 形态
    #
    # 私密层只有**一个**：本机用户自己的私密内容。
    # 所以「这条记忆的主体是 A 还是 B」不影响它去哪一层——
    # 主体是「关于谁」，层是「归谁看」，两件事本来就不该混。
    if fact.type in JOINT_TYPES:
        return SHARED if confirmed else private_scope(ctx.user)
    return private_scope(ctx.user)
