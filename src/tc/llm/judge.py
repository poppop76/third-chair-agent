# -*- coding: utf-8 -*-
"""情绪判定（兼容层）。

真正的判定逻辑已经搬到 agent/judge.py —— 那里用**模型**判断，
不再用正则词表。理由见 agent/judge.py 的模块注释。

这个文件保留下来是为了不打断既有调用方（tests/、audit/），
它只是一层转发：新代码请直接用 tc.agent.judge.Judge。
"""

from __future__ import annotations

from dataclasses import dataclass

from ..core.protocol import Context

# 兼容旧调用方：保留这个函数名，但它现在只是提示「该用模型了」。
# 不再有任何正则匹配——旧实现的问题正是「漏判和误判都不会报错」。
def has_exit_signal(message: str) -> bool:
    """已废弃：退出意图现在由模型判定。

    保留这个函数只是为了旧测试能编译通过。
    新代码应该用 Judge.mood()。
    """
    return False


@dataclass
class MoodState:
    """兼容旧结构的情绪状态。"""

    state: str = "neutral"        # neutral | escalated | withdrawn
    reason: str = ""
    valence: float = 0.0
    intensity: float = 0.0
    wants_continue: bool = True
    exit_intent: bool = False
    addressing_partner: bool = False

    @property
    def withdrawn(self) -> bool:
        return self.state == "withdrawn"

    @property
    def escalated(self) -> bool:
        return self.state == "escalated"


def detect(message: str, ctx: Context, client=None) -> MoodState:
    """已废弃：请用 tc.agent.judge.Judge.mood()。

    这里仍然走模型（而非正则），只是把结果转成旧的 MoodState 形状。
    """
    from ..agent.judge import Judge
    j = Judge(client)
    r = j.mood(message, ctx=ctx)
    return MoodState(state=r.state, reason=r.reason, valence=r.valence,
                     intensity=r.intensity, wants_continue=r.wants_continue,
                     exit_intent=r.exit_intent,
                     addressing_partner=r.addressing_partner)
