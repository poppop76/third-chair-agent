"""路由：由代码决定，不由模型决定。

维度一：任务类型（translate / emotional_restate / chat / judge / extract）
维度二：本次请求注入的记忆片段的 scope 集合
冲突时以隐私优先（4.4.2）。
"""

from __future__ import annotations

from dataclasses import dataclass

from ..core.protocol import Context, PRIVATE_SCOPES

TASK_PREFERENCE: dict[str, str] = {
    "translate": "remote",
    "emotional_restate": "remote",
    # 陪伴对话也走远端（v4.9 定）：
    #     手机是主场景，而手机跑不动本地模型；
    #     把本地模型搬到服务器上，它就不再是「本地」——
    #     隐私承诺从「不出设备」变成「到我们的服务器」，
    #     而成本还比按量调 API 更贵（要租着 GPU 跑）。
    #     所以本地小模型这一档整个去掉：**一个模型全搞定**。
    "chat": "remote",
    # 判定 / 抽取 / 审稿现在都靠模型做语义判断（不再靠正则词表），
    # 所以它们的质量直接决定产品行为——路由到能力更强的那一层。
    # 本地小模型（3b）做「用户是不是想结束对话」这种判断并不可靠，
    # 而误判的代价是用户被冷落或被追问。
    "judge": "remote",
    "extract": "remote",
    "critic": "remote",
    "probe": "remote",
}


@dataclass(frozen=True)
class Route:
    layer: str          # local | remote
    reason: str         # 为什么这么路由（写进日志，便于复盘）


def pick(purpose: str, ctx: Context | None,
         local_available: bool = True) -> Route:
    """选层。

    local_available=False 表示本地模型不可用（没装 Ollama / 没起服务 /
    健康检查不过）。这时远端仍然可以用——**前提是隐私闸门放行**。

    这条兜底很重要：本项目的本地模型是「首选」而不是「前提」。
    一个只有 3B 模型的机器也能跑完整产品，代价是延迟和成本。
    但私密层内容永远不会因为这个兜底而出网——闸门在 Client 里，不在路由里。
    """
    want = TASK_PREFERENCE.get(purpose, "remote")
    if want == "remote":
        return Route("remote", f"任务 {purpose} 由远端模型承担")
    if local_available:
        return Route("local", f"任务 {purpose} 由本地模型承担")
    return Route("remote", f"本地模型不可用，{purpose} 暂由远端承担")
