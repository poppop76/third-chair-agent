# -*- coding: utf-8 -*-
"""去向记录与结构化报告。

两件事，同一个动机：**可解释比聪明重要**。

一、去向记录（Route）
    每一句用户输入都要能回答「它最后去了哪里」：
        - 被哪个门禁过滤了（filtered）
        - 被模型评估成了什么（evaluated）
        - 被分发到了哪些去处（fanned_out：回复 / 记忆 / 印象 / 情景 / 提示）
        - 还是被丢掉了（dropped：降级、审稿拦截）
    这些信息以前散在日志的各个 span 里，
    要回答「这句话到底有没有被记住」得翻五个文件。

二、结构化报告（Report）
    状态是**字段**，不是从散文里推断出来的。
    六类：
        progress   还在推进
        waiting    在等（等用户确认 / 等人工放行 / 等对方）
        ready      好了，可以给人看
        blocked    被硬门挡住了（隐私闸门 / 预算 / 授权）
        failed     出了错（模型降级、端点不可用）
        dropped    被丢弃（审稿不过、不打算再管）

为什么要「结构化」而不是写一段说明：
    散文里写「这次被拦下了」，机器读不出来，
    没法统计「一周里被拦了几次、拦在哪一关」。
    状态是枚举字段，才能做聚合、能做断言、能进测试。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ---------- 六分类 ----------
STATUS_PROGRESS = "progress"
STATUS_WAITING = "waiting"
STATUS_READY = "ready"
STATUS_BLOCKED = "blocked"
STATUS_FAILED = "failed"
STATUS_DROPPED = "dropped"

ALL_STATUS = (STATUS_PROGRESS, STATUS_WAITING, STATUS_READY,
              STATUS_BLOCKED, STATUS_FAILED, STATUS_DROPPED)

# ---------- 去向的状态 ----------
ROUTE_ACCEPTED = "accepted"    # 真的去了
ROUTE_PENDING = "pending"      # 留待人确认 / 留待放行
ROUTE_FILTERED = "filtered"    # 被门禁挡下（没进）
ROUTE_DROPPED = "dropped"      # 做了但作废（审稿不过、降级）

# ---------- 去向的目标 ----------
TARGET_REPLY = "reply"          # 回给用户的话
TARGET_MEMORY = "memory"        # 记忆层
TARGET_IMPRESSION = "impression"  # L2 印象
TARGET_EPISODE = "episode"      # L3 情景
TARGET_HINT = "hint"            # 给对方的隐蔽提示
TARGET_RELAY = "relay"          # 转达（明着送达对方）
TARGET_PROACTIVE = "proactive"  # 主动消息


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Route:
    """一条去向：某个东西去了哪儿，去了没有，为什么。"""

    target: str = ""          # TARGET_* 之一
    scope: str = ""           # shared / p_A / p_B / peer / ""
    status: str = ROUTE_ACCEPTED
    count: int = 1
    reason: str = ""          # 人话说明（不含私密原文）

    def to_json(self) -> dict:
        return {"target": self.target, "scope": self.scope,
                "status": self.status, "count": self.count,
                "reason": self.reason}

    @staticmethod
    def from_json(d: dict) -> "Route":
        return Route(
            target=str(d.get("target", "")),
            scope=str(d.get("scope", "")),
            status=str(d.get("status", ROUTE_ACCEPTED)),
            count=int(d.get("count", 1) or 0),
            reason=str(d.get("reason", "")),
        )


@dataclass
class Report:
    """一次动作的结构化报告。

    `status` 是**代码判出来的**，不是从 `summary` 里猜的。
    `summary` 是给人看的一句话，`status` 是给机器看的。
    """

    id: str = ""
    status: str = STATUS_READY
    stage: str = ""            # 在哪一步（turn / hint / proactive / …）
    summary: str = ""
    routes: list[Route] = field(default_factory=list)
    user: str = ""
    mode: str = ""
    reason: str = ""           # 为什么是这个状态
    blocked_by: str = ""       # 被哪一道门挡的（blocked 时有值）
    created_at: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.id:
            self.id = "r_" + uuid.uuid4().hex[:12]
        if not self.created_at:
            self.created_at = _now()
        if self.status not in ALL_STATUS:
            # 状态写错就直接失败——它是要被聚合的字段，
            # 一个拼错的枚举会让统计悄悄漏掉一条记录。
            raise ValueError(
                f"未知的状态 {self.status!r}；合法值：{list(ALL_STATUS)}")

    # ---------- 去向 ----------
    def route(self, target: str, *, scope: str = "",
              status: str = ROUTE_ACCEPTED, count: int = 1,
              reason: str = "") -> "Report":
        """记一条去向。同一个 target 再记一次会覆盖（不重复计）。"""
        self.routes = [r for r in self.routes if r.target != target]
        self.routes.append(Route(target=target, scope=scope, status=status,
                                  count=count, reason=reason))
        return self

    def has(self, target: str, status: str | None = None) -> bool:
        for r in self.routes:
            if r.target != target:
                continue
            if status is None or r.status == status:
                return True
        return False

    @property
    def accepted(self) -> list[Route]:
        return [r for r in self.routes if r.status == ROUTE_ACCEPTED]

    @property
    def fan_out(self) -> int:
        """扇出数：这一轮同时去了几个地方。

        扇出不是坏事——一句「我下周出差」可能要回话、
        要记进约定层、要在情景层留一段。
        但扇出**必须有上限**（产品里一次最多同时记 4 处），
        超出就说明模型在乱写。
        """
        return len(self.accepted)

    # ---------- 序列化 ----------
    def to_json(self) -> dict:
        return {
            "id": self.id, "status": self.status, "stage": self.stage,
            "summary": self.summary,
            "routes": [r.to_json() for r in self.routes],
            "user": self.user, "mode": self.mode,
            "reason": self.reason, "blocked_by": self.blocked_by,
            "created_at": self.created_at, "meta": dict(self.meta),
        }

    @staticmethod
    def from_json(d: dict) -> "Report":
        r = Report(
            id=str(d.get("id", "")),
            status=str(d.get("status", STATUS_READY)),
            stage=str(d.get("stage", "")),
            summary=str(d.get("summary", "")),
            routes=[Route.from_json(x) for x in (d.get("routes") or [])],
            user=str(d.get("user", "")),
            mode=str(d.get("mode", "")),
            reason=str(d.get("reason", "")),
            blocked_by=str(d.get("blocked_by", "")),
            created_at=str(d.get("created_at", "")),
            meta=dict(d.get("meta") or {}),
        )
        return r

    def one_line(self) -> str:
        """给人看的一行。"""
        bits = [self.status]
        if self.stage:
            bits.append(self.stage)
        if self.summary:
            bits.append(self.summary)
        return " | ".join(bits)


class ReportLog:
    """报告日志（JSONL，一行一条）。

    为什么不进记忆层：报告是**运行痕迹**，不是记忆。
    它的内容是「流程走到哪了」，会被日志轮转清掉，
    但它的价值在于「出事那天能翻出来」。

    path=None 时走内存（测试 / 一次性会话）。
    """

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._mem: list[Report] = []
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, report: Report) -> Report:
        if self.path is None:
            self._mem.append(report)
            return report
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(report.to_json(), ensure_ascii=False) + "\n")
        return report

    def read(self, limit: int = 50) -> list[Report]:
        """最近 limit 条（**新的在前**）。"""
        if self.path is None:
            return list(reversed(self._mem[-limit:]))
        if not self.path.exists():
            return []
        out: list[Report] = []
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        for line in reversed(lines):
            line = line.strip()
            if not line:
                continue
            try:
                out.append(Report.from_json(json.loads(line)))
            except Exception:
                continue
            if len(out) >= limit:
                break
        return out

    def last(self) -> Report | None:
        got = self.read(1)
        return got[0] if got else None