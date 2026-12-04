# -*- coding: utf-8 -*-
"""调用链：这一轮对话的全过程，给用户看自己的这轮。

**它跟日志是两回事**，不能复用 SpanLog：

    日志（infra/logging.py）  给运维看。不含原文，只放 id/hash/scope/计数。
                             明确禁止 text/content/reply/raw 这些键。
    调用链（这里）             给用户看。含原文——用户自己说的话、
                             AI 的回答、推理模型的思维链。

所以它是**独立的一套**，单独落盘、单独保留期。

为什么值得做：
    「AI 到底怎么想这件事」——用户看不到，就只能信。
    看到思维链、看到它翻了哪几条记忆、看到花了多少 token 和钱，
    这件事才从「玄学」变成「可核对」。
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# 推理模型的思维链标记（各家不统一，见 llm/protocol.py）。
_THINK_RE = re.compile(r"<think>(.*?)</think>", re.S | re.I)


def extract_thinking(content: str) -> str:
    """从模型输出里抽出思维链。

    没有思维链就返回空串——非推理模型本来就没有。
    """
    if not content:
        return ""
    parts = _THINK_RE.findall(content)
    return "\n".join(p.strip() for p in parts if p.strip()).strip()


@dataclass
class TraceRound:
    """一轮（一次模型调用 + 它调过的工具）。"""

    index: int = 0
    # 推理模型的思维链。空串 = 这个模型没有思维链。
    thinking: str = ""
    # AI 这一轮的输出（结构化解析前的原文，或解析后的 reply）。
    output: str = ""
    # 这一轮调过的工具名。
    tools: list[str] = field(default_factory=list)
    # 本轮的用量：上行 / 下行 / 缓存 / 费用。
    usage: dict[str, Any] = field(default_factory=dict)
    duration_ms: float = 0.0
    status: str = "ok"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Trace:
    """一轮用户输入的完整调用链。"""

    trace_id: str = ""
    created_at: str = ""
    # 用户的这一句话。
    message: str = ""
    rounds: list[TraceRound] = field(default_factory=list)
    # 下次请求预计：上下文 tokens / 上下文轮数。
    context: dict[str, Any] = field(default_factory=dict)
    # 全轮合计。
    totals: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "created_at": self.created_at,
            "message": self.message,
            "rounds": [r.to_dict() for r in self.rounds],
            "context": dict(self.context),
            "totals": dict(self.totals),
        }

    @staticmethod
    def from_json(d: dict[str, Any]) -> "Trace":
        return Trace(
            trace_id=str(d.get("trace_id", "")),
            created_at=str(d.get("created_at", "")),
            message=str(d.get("message", "")),
            rounds=[TraceRound(**r) for r in (d.get("rounds") or [])],
            context=dict(d.get("context") or {}),
            totals=dict(d.get("totals") or {}),
        )


class TraceStore:
    """调用链的存与取。

    落盘在 <state>/traces/<trace_id>.json —— 跟 memories 一样是运行时目录，
    因为它**含原文**（用户自己说的话、思维链）。
    绝不进版本库。

    保留期默认 7 天；内存里只留最近若干条。
    """

    def __init__(self, root: Path | str | None = None, *,
                 retention_days: int = 7, keep_in_memory: int = 200) -> None:
        self.root = Path(root) if root is not None else None
        self.retention_days = max(0, int(retention_days))
        self.keep_in_memory = max(1, int(keep_in_memory))
        self._mem: dict[str, Trace] = {}
        self._order: list[str] = []
        self._lock = threading.Lock()
        if self.root is not None:
            self.root.mkdir(parents=True, exist_ok=True)
            self.prune()

    # ---------- 写 ----------

    def put(self, trace: Trace) -> None:
        if not trace.trace_id:
            trace.trace_id = "t_" + uuid.uuid4().hex[:16]
        if not trace.created_at:
            trace.created_at = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._mem[trace.trace_id] = trace
            self._order.append(trace.trace_id)
            while len(self._order) > self.keep_in_memory:
                old = self._order.pop(0)
                self._mem.pop(old, None)
        if self.root is not None:
            try:
                p = self.root / f"{trace.trace_id}.json"
                p.write_text(json.dumps(trace.to_dict(), ensure_ascii=False,
                                        indent=2), encoding="utf-8")
            except Exception:
                # 落盘失败不该让对话失败——调用链是给人看的，不是命脉。
                pass

    # ---------- 读 ----------

    def get(self, trace_id: str) -> Trace | None:
        with self._lock:
            t = self._mem.get(trace_id)
        if t is not None:
            return t
        if self.root is None:
            return None
        p = self.root / f"{trace_id}.json"
        if not p.exists():
            return None
        try:
            return Trace.from_json(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            return None

    def list(self) -> list[Trace]:
        with self._lock:
            return [self._mem[i] for i in reversed(self._order)
                    if i in self._mem]

    # ---------- 清理 ----------

    def prune(self, now: datetime | None = None) -> int:
        """删掉超期的调用链。返回删了几条。"""
        if self.root is None or self.retention_days <= 0:
            return 0
        now = now or datetime.now(timezone.utc)
        cutoff = now - timedelta(days=self.retention_days)
        removed = 0
        for p in self.root.glob("t_*.json"):
            try:
                mtime = datetime.fromtimestamp(p.stat().st_mtime, timezone.utc)
            except OSError:
                continue
            if mtime < cutoff:
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed


class TraceRecorder:
    """一轮对话的采集器。

    挂在 client 的调用观察点上：
    每调一次模型，就记一条（用途 / 思维链 / token / 费用）。

    线程安全：一轮里会并发发两个模型调用（生成回复 + 提取记忆）。
    """

    def __init__(self, trace_id: str = "", message: str = "") -> None:
        self.trace = Trace(
            trace_id=trace_id or ("t_" + uuid.uuid4().hex[:16]),
            created_at=datetime.now(timezone.utc).isoformat(),
            message=message,
        )
        self._lock = threading.Lock()

    # ---------- 采集 ----------

    def on_call(self, *, purpose: str = "", content: str = "",
                usage: dict | None = None, model: str = "",
                duration_ms: float = 0.0,
                tools: list[str] | None = None) -> None:
        """一次模型调用记一条。"""
        u = dict(usage or {})
        thinking = extract_thinking(content)
        # 输出：思维链之外的部分。
        output = _THINK_RE.sub("", content or "").strip()
        with self._lock:
            self.trace.rounds.append(TraceRound(
                index=len(self.trace.rounds) + 1,
                thinking=thinking,
                output=output[:4000],
                tools=list(tools or []),
                usage={
                    "purpose": purpose,
                    "model": model,
                    "prompt_tokens": int(u.get("prompt_tokens", 0) or 0),
                    "completion_tokens": int(u.get("completion_tokens", 0) or 0),
                    "cache_hit_tokens": int(u.get("cache_hit_tokens", 0) or 0),
                },
                duration_ms=round(float(duration_ms or 0.0), 2),
            ))

    def set_output(self, text: str) -> None:
        """记下这一轮最终给用户看的话。"""
        with self._lock:
            if self.trace.rounds:
                self.trace.rounds[-1].output = str(text or "")[:4000]
            else:
                self.trace.rounds.append(TraceRound(
                    index=1, output=str(text or "")[:4000]))

    def set_tools(self, tools: list[str]) -> None:
        """记下这一轮调过的工具。"""
        with self._lock:
            if self.trace.rounds:
                self.trace.rounds[-1].tools = list(tools or [])

    def finish(self, *, context: dict | None = None) -> Trace:
        """收尾：算合计、上下文预计。"""
        with self._lock:
            rounds = self.trace.rounds
            totals = {
                "prompt_tokens": sum(r.usage.get("prompt_tokens", 0) for r in rounds),
                "completion_tokens": sum(r.usage.get("completion_tokens", 0)
                                         for r in rounds),
                "cache_hit_tokens": sum(r.usage.get("cache_hit_tokens", 0)
                                        for r in rounds),
                "calls": len(rounds),
            }
            self.trace.totals = totals
            ctx = dict(context or {})
            # 上下文预计：下一轮的输入量 ≈ 最后一轮的上行 token。
            if "tokens" not in ctx and rounds:
                ctx["tokens"] = rounds[-1].usage.get("prompt_tokens", 0)
            self.trace.context = ctx
            return self.trace
