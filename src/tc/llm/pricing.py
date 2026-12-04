# -*- coding: utf-8 -*-
"""模型价格表 -> 费用估算。

**价格是配置进来的，不是写死在代码里的。**
各家价目会变，代码里的数字一旦过期就没人知道它过期了。

口径：
    配置里写的是**美元 / 百万 token**。
    没配价格的模型算 0，并且调用链里会标 priced=false——
    App 就能显示「未配置价格」，而不是显示一个假的 $0.00。

缓存命中的 token 单价通常低得多（有时是 1/10），
所以单列一项。
"""

from __future__ import annotations

from typing import Any


def estimate_cost(model: str, *, prompt_tokens: int = 0,
                  completion_tokens: int = 0,
                  cache_hit_tokens: int = 0,
                  pricing: dict[str, Any] | None = None) -> tuple[float, bool]:
    """算一次调用的费用。

    返回 (美元, 是否算得出)。
    """
    table = pricing or {}
    entry = table.get(model) or table.get("default") or {}
    if not isinstance(entry, dict):
        return 0.0, False
    p = float(entry.get("prompt", 0.0) or 0.0)
    c = float(entry.get("completion", 0.0) or 0.0)
    h = float(entry.get("cache_hit", p) or 0.0)
    if p <= 0 and c <= 0:
        return 0.0, False
    # 缓存命中的那部分按缓存价算，剩下的按全价。
    miss = max(0, int(prompt_tokens) - int(cache_hit_tokens))
    cost = (miss * p + int(cache_hit_tokens) * h
            + int(completion_tokens) * c) / 1_000_000.0
    return round(cost, 8), True
