# -*- coding: utf-8 -*-
"""模型用量与缓存命中率的观测点。

为什么单独一个模块
    「一次调用花了多少 token、缓存命中了多少」这件事，
    以前散在三处：provider 把 usage 原样返回、span 里记两个数、
    预算只记调用次数。三处各记一半，谁也拼不出一个完整的账。

    现在收在这里：
        Usage         一次调用的用量（不可变）
        UsageMeter    账本（线程安全，可订阅）
        UsageSnapshot 一段时间的聚合视图

    供应商的字段名不统一，这里统一成两把尺：
        DeepSeek   prompt_cache_hit_tokens / prompt_cache_miss_tokens
        OpenAI     usage.prompt_tokens_details.cached_tokens
    统一到 cache_hit_tokens / cache_miss_tokens。

    为什么这个模块现在重要
        1. 缓存是自动的（DeepSeek 侧按前缀命中），**不观测就不知道有没有命中**；
        2. 提示词一改，前缀一变，命中率可能悄悄掉到 0——
           没有这条账，改提示词的人根本察觉不到；
        3. 宿主项目接入时要按自己的口径算钱（有的按 token、有的按请求数），
           所以这里给的是**原始计数 + 比率**，不做任何估价。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable


def _int(v: Any) -> int:
    """任何东西转成非负整数；转不了就 0。"""
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


@dataclass(frozen=True)
class Usage:
    """一次模型调用的用量。不可变——记完账就不该被改。"""

    purpose: str = ""      # 这一轮是干什么的：chat / judge / extract / …
    target: str = ""       # 端点名：remote:deepseek-chat
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_hit_tokens: int = 0
    cache_miss_tokens: int = 0

    @property
    def cache_hit_ratio(self) -> float:
        """缓存命中率，0.0 ~ 1.0。

        供应商**没有**缓存字段时，整段算未命中，比率是 0.0。
        调用方不用处理 None 和 0.0 两种情况。
        """
        denom = self.cache_hit_tokens + self.cache_miss_tokens
        if denom <= 0:
            return 0.0
        return self.cache_hit_tokens / denom

    @classmethod
    def from_payload(cls, usage: Any, *, purpose: str = "",
                     target: str = "", model: str = "") -> "Usage":
        """从供应商返回的 usage 字典里解析出统一口径。

        认识的几种写法：
            DeepSeek  prompt_cache_hit_tokens / prompt_cache_miss_tokens
            OpenAI    usage.prompt_tokens_details.cached_tokens
            别的      cache_hit / cached 这类布尔标记

        一个字段都没有：整段算未命中——
        那才是诚实答案（没报就是没命中）。
        """
        u = usage if isinstance(usage, dict) else {}
        prompt = _int(u.get("prompt_tokens"))
        completion = _int(u.get("completion_tokens"))
        total = _int(u.get("total_tokens")) or (prompt + completion)

        hit = _int(u.get("prompt_cache_hit_tokens"))
        miss = _int(u.get("prompt_cache_miss_tokens"))

        if not hit and not miss:
            details = u.get("prompt_tokens_details")
            if isinstance(details, dict):
                hit = _int(details.get("cached_tokens"))
                miss = prompt - hit if hit and prompt >= hit else 0

        if not hit and not miss and prompt:
            flag = u.get("cache_hit") or u.get("cached")
            if flag:
                hit, miss = prompt, 0
            else:
                miss = prompt

        return cls(purpose=purpose, target=target, model=model,
                   prompt_tokens=prompt, completion_tokens=completion,
                   total_tokens=total,
                   cache_hit_tokens=hit, cache_miss_tokens=miss)

    def to_dict(self) -> dict[str, Any]:
        """给事件总线 / 日志 / 宿主接口用的扁平字典。"""
        return {
            "purpose": self.purpose,
            "target": self.target,
            "model": self.model,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cache_hit_tokens": self.cache_hit_tokens,
            "cache_miss_tokens": self.cache_miss_tokens,
            "cache_hit_ratio": round(self.cache_hit_ratio, 4),
        }


def normalize_usage(usage: Any) -> dict[str, Any]:
    """把供应商的 usage 字典补齐成统一形状。

    **原字典不改动**——调用方可能还要看供应商自己的字段。
    """
    if not isinstance(usage, dict):
        return {}
    out = dict(usage)
    u = Usage.from_payload(usage)
    out.setdefault("cache_hit_tokens", u.cache_hit_tokens)
    out.setdefault("cache_miss_tokens", u.cache_miss_tokens)
    out.setdefault("total_tokens", u.total_tokens)
    return out


@dataclass
class UsageSnapshot:
    """一段时间内的聚合视图。"""

    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_hit_tokens: int = 0
    cache_miss_tokens: int = 0
    # 按用途分的调用次数：{"chat": 12, "judge": 12, "extract": 12}
    by_purpose: dict[str, int] = field(default_factory=dict)

    @property
    def cache_hit_ratio(self) -> float:
        """整体缓存命中率。"""
        denom = self.cache_hit_tokens + self.cache_miss_tokens
        if denom <= 0:
            return 0.0
        return self.cache_hit_tokens / denom

    @property
    def avg_prompt_tokens(self) -> float:
        """平均每次调用的输入 token。"""
        if self.calls <= 0:
            return 0.0
        return self.prompt_tokens / self.calls

    def to_dict(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cache_hit_tokens": self.cache_hit_tokens,
            "cache_miss_tokens": self.cache_miss_tokens,
            "cache_hit_ratio": round(self.cache_hit_ratio, 4),
            "avg_prompt_tokens": round(self.avg_prompt_tokens, 2),
            "by_purpose": dict(self.by_purpose),
        }


class UsageMeter:
    """用量账本。

    线程安全：每轮会**并发**发两个模型调用（生成回复 + 提取记忆），
    两边同时记账，少记一次账就会让账单对不上。
    """

    def __init__(self, *, on_record: Callable[[Usage], None] | None = None) -> None:
        self._lock = threading.Lock()
        self._records: list[Usage] = []
        self._on_record = on_record

    def record(self, usage: Usage | None) -> None:
        """记一次调用。usage 为 None 直接忽略。"""
        if usage is None:
            return
        with self._lock:
            self._records.append(usage)
        cb = self._on_record
        if cb is not None:
            try:
                cb(usage)
            except Exception:
                # 观测点不许把主流程带崩——
                # 回调挂了，账照样记，只是没人被通知。
                pass

    def records(self) -> list[Usage]:
        with self._lock:
            return list(self._records)

    def snapshot(self) -> UsageSnapshot:
        """聚合视图。"""
        snap = UsageSnapshot()
        with self._lock:
            records = list(self._records)
        for u in records:
            snap.calls += 1
            snap.prompt_tokens += u.prompt_tokens
            snap.completion_tokens += u.completion_tokens
            snap.total_tokens += u.total_tokens
            snap.cache_hit_tokens += u.cache_hit_tokens
            snap.cache_miss_tokens += u.cache_miss_tokens
            if u.purpose:
                snap.by_purpose[u.purpose] = snap.by_purpose.get(u.purpose, 0) + 1
        return snap

    def reset(self) -> None:
        with self._lock:
            self._records.clear()
