# -*- coding: utf-8 -*-
"""约会模式：临时提权 -> 限时共享 -> **还原到用户原本的设置**。

为什么要有这个模式：
    隐蔽提示是「对方不知道」的；
    约会模式是**两个人都知道**的——实时、双向、明示。
    这两条路不能混：走提示通道就毁掉了约会模式的前提。

它与权限的关系（本模块的核心）：
    用户开启约会模式 -> 系统**临时提升**那些权限
    （定位精度、后台定位、运动传感器）
    约会模式结束 -> **恢复到用户原本的设置**

「恢复原本的设置」这件事有两个不能省的细节：

1. **必须先记住原本的设置。**
   不记快照就还原不了——这是最容易漏的一步。
   所以会话一开始就存一份 `baseline`（由系统侧填）。

2. **还原必须可验证。**
   「我关了会话」不等于「权限降回去了」。
   所以状态机留了一个 `restored` 状态：
   结束 -> 等系统回报 -> 标记已还原。
   **没回报就一直挂着**，`pending_restore()` 能查出来。
   这是「可解释比聪明重要」在权限上的用法：
   状态不是我们说结束了就结束了，是系统说还原了才算还原。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..infra.atomicio import atomic_write_json

# 会话状态
STATE_ACTIVE = "active"        # 进行中
STATE_ENDED = "ended"          # 已结束，等系统还原权限
STATE_RESTORED = "restored"    # 权限已还原

# 权限状态
PERM_ELEVATED = "elevated"    # 提权中
PERM_RESTORED = "restored"    # 已还原

# 默认时长（分钟）。约会不是一整天。
DEFAULT_MINUTES = 180


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


@dataclass
class DateSession:
    """一次约会模式的会话。"""

    id: str = ""
    initiator: str = "A"
    partner: str = "B"
    started_at: str = ""
    expires_at: str = ""
    ended_at: str = ""
    state: str = STATE_ACTIVE
    permissions: str = PERM_ELEVATED
    restored_at: str = ""
    # 用户原本的权限设置快照（由系统侧填）。
    # **没有它就还原不了**——这是最容易漏的一步。
    baseline: dict = field(default_factory=dict)
    note: str = ""

    @property
    def needs_restore(self) -> bool:
        """结束了但权限还没还原？"""
        return self.state == STATE_ENDED and self.permissions == PERM_ELEVATED

    def to_json(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_json(d: dict) -> "DateSession":
        return DateSession(
            id=str(d.get("id", "")),
            initiator=str(d.get("initiator", "A")),
            partner=str(d.get("partner", "B")),
            started_at=str(d.get("started_at", "")),
            expires_at=str(d.get("expires_at", "")),
            ended_at=str(d.get("ended_at", "")),
            state=str(d.get("state", STATE_ACTIVE)),
            permissions=str(d.get("permissions", PERM_ELEVATED)),
            restored_at=str(d.get("restored_at", "")),
            baseline=dict(d.get("baseline") or {}),
            note=str(d.get("note", "")),
        )


class DateModeStore:
    """约会模式的会话存储。

    布局：state/date_mode/<id>.json
    """

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root is not None else None
        self._mem: dict[str, DateSession] = {}
        if self.root is not None:
            self.root.mkdir(parents=True, exist_ok=True)

    # ---------- 存取 ----------
    def _path(self, sid: str) -> Path:
        assert self.root is not None
        return self.root / f"{sid}.json"

    def _save(self, s: DateSession) -> None:
        if self.root is None:
            self._mem[s.id] = s
            return
        atomic_write_json(self._path(s.id), s.to_json())

    def get(self, sid: str) -> DateSession | None:
        if self.root is None:
            return self._mem.get(sid)
        f = self._path(sid)
        if not f.exists():
            return None
        try:
            return DateSession.from_json(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            return None

    def list(self) -> list[DateSession]:
        if self.root is None:
            return list(self._mem.values())
        out = []
        if not self.root.exists():
            return []
        for f in sorted(self.root.glob("*.json")):
            try:
                out.append(DateSession.from_json(
                    json.loads(f.read_text(encoding="utf-8"))))
            except Exception:
                continue
        out.sort(key=lambda s: s.started_at, reverse=True)
        return out

    # ---------- 状态机 ----------
    def start(self, initiator: str = "A", partner: str = "B",
              minutes: int = DEFAULT_MINUTES,
              baseline: dict | None = None) -> DateSession:
        """开始一次约会模式。

        baseline 是**用户原本的权限设置**（系统侧填）。
        没有它就还原不了——所以它必须**在提权之前**取。
        """
        now = _now()
        s = DateSession(
            id="d_" + uuid.uuid4().hex[:10],
            initiator=initiator, partner=partner,
            started_at=_iso(now),
            expires_at=_iso(now + timedelta(minutes=max(1, minutes))),
            state=STATE_ACTIVE, permissions=PERM_ELEVATED,
            baseline=dict(baseline or {}))
        self._save(s)
        return s

    def active(self, user: str = "") -> DateSession | None:
        """当前进行中的会话（过期的自动结束）。

        过期 -> 转成 ended（**待还原**），等系统回报。
        """
        for s in self.list():
            if s.state != STATE_ACTIVE:
                continue
            if not s.expires_at:
                continue
            try:
                exp = datetime.fromisoformat(s.expires_at)
            except Exception:
                continue
            now = _now()
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if now >= exp:
                s.state = STATE_ENDED
                s.ended_at = _iso(now)
                # 提权还在 = 等系统还原
                self._save(s)
                continue
            if user and user not in (s.initiator, s.partner):
                continue
            return s
        return None

    def end(self, user: str = "") -> DateSession | None:
        """结束会话。

        **结束不等于还原**：权限要等系统回报。
        """
        s = self.active(user)
        if s is None:
            return None
        s.state = STATE_ENDED
        s.ended_at = _iso(_now())
        self._save(s)
        return s

    def mark_restored(self, sid: str) -> DateSession | None:
        """系统确认权限已还原。"""
        s = self.get(sid)
        if s is None:
            return None
        s.permissions = PERM_RESTORED
        s.restored_at = _iso(_now())
        if s.state == STATE_ENDED:
            s.state = STATE_RESTORED
        self._save(s)
        return s

    def pending_restore(self) -> list[DateSession]:
        """结束了但权限还没还原的会话。

        留着这一条，是为了让「还原了没有」随时能查——
        没查出来之前，不许说「已经还原」。
        """
        return [s for s in self.list() if s.needs_restore]

    def clear(self) -> int:
        n = 0
        if self.root is None:
            n = len(self._mem)
            self._mem.clear()
            return n
        if self.root.exists():
            for f in self.root.glob("*.json"):
                try:
                    f.unlink()
                    n += 1
                except OSError:
                    pass
        return n