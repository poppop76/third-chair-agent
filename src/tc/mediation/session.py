"""调解会话状态机。

核心约束（4.7）：翻译只能在 phase == COLLECTED 且双方都 submitted 时发生。
这不是风格约定，是代码里的硬门（MediationProtocolError）。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path

from ..infra.atomicio import atomic_write_json
from ..infra.filelock import FileLock


class Phase(str, Enum):
    IDLE = "IDLE"
    COLLECTING = "COLLECTING"
    COLLECTED = "COLLECTED"
    TRANSLATED = "TRANSLATED"
    HANDSOFF = "HANDSOFF"
    ABANDONED = "ABANDONED"


class MediationProtocolError(RuntimeError):
    """违反调解协议时抛出。硬门，不是可恢复错误。"""


@dataclass
class Session:
    session_id: str
    members: list[str]
    phase: Phase = Phase.COLLECTING
    submitted: dict[str, bool] = field(default_factory=dict)
    statements: dict[str, str | None] = field(default_factory=dict)
    created_at: str = ""
    deadline: str = ""
    translation: dict | None = None

    def to_json(self) -> dict:
        d = asdict(self)
        d["phase"] = self.phase.value
        return d

    @staticmethod
    def from_json(d: dict) -> "Session":
        s = Session(
            session_id=d["session_id"],
            members=list(d.get("members", [])),
            phase=Phase(d.get("phase", "COLLECTING")),
            submitted=dict(d.get("submitted", {})),
            statements=dict(d.get("statements", {})),
            created_at=d.get("created_at", ""),
            deadline=d.get("deadline", ""),
            translation=d.get("translation"),
        )
        return s


class SessionStore:
    """会话状态落在共享目录里，两个客户端进程通过它协调。"""

    def __init__(self, root: Path) -> None:
        self.dir = Path(root) / ".mediation"
        self.dir.mkdir(parents=True, exist_ok=True)

    def path(self, session_id: str) -> Path:
        return self.dir / f"{session_id}.json"

    def lock(self, session_id: str) -> FileLock:
        return FileLock(self.dir / f"{session_id}.lock")

    def save(self, s: Session) -> None:
        atomic_write_json(self.path(s.session_id), s.to_json())

    def load(self, session_id: str) -> Session:
        p = self.path(session_id)
        if not p.exists():
            raise KeyError(f"会话不存在: {session_id}")
        return Session.from_json(json.loads(p.read_text(encoding="utf-8")))

    def exists(self, session_id: str) -> bool:
        return self.path(session_id).exists()

    def list_ids(self) -> list[str]:
        return sorted(p.stem for p in self.dir.glob("*.json"))


def create_session(members: list[str], now: datetime,
                   timeout_minutes: int = 30) -> Session:
    sid = uuid.uuid4().hex[:8]
    s = Session(
        session_id=sid,
        members=list(members),
        phase=Phase.COLLECTING,
        submitted={m: False for m in members},
        statements={m: None for m in members},
        created_at=now.isoformat(),
        deadline=(now + timedelta(minutes=timeout_minutes)).isoformat(),
    )
    return s


def join(s: Session, user: str) -> Session:
    if s.phase in (Phase.ABANDONED, Phase.HANDSOFF):
        raise MediationProtocolError(f"会话已结束（{s.phase.value}），无法加入")
    if user not in s.members:
        s.members.append(user)
        s.submitted.setdefault(user, False)
        s.statements.setdefault(user, None)
    return s


def submit(s: Session, user: str, text: str) -> Session:
    if s.phase != Phase.COLLECTING:
        raise MediationProtocolError(f"当前阶段不接受提交：{s.phase.value}")
    if user not in s.members:
        raise MediationProtocolError(f"{user} 不在会话成员中")
    if s.submitted.get(user):
        raise MediationProtocolError("本方已提交，不可编辑或重提")
    text = (text or "").strip()
    if not text:
        raise MediationProtocolError("陈述不能为空")
    s.statements[user] = text
    s.submitted[user] = True
    if all(s.submitted.get(m) for m in s.members):
        s.phase = Phase.COLLECTED
    return s


def assert_translatable(s: Session) -> None:
    """Step 3 硬门。未收齐双方陈述时禁止翻译。"""
    if s.phase != Phase.COLLECTED:
        raise MediationProtocolError(
            f"翻译前必须处于 COLLECTED，当前为 {s.phase.value}")
    if not all(s.submitted.get(m) for m in s.members):
        raise MediationProtocolError("双方陈述未收齐，禁止翻译")


def advance(s: Session, now: datetime) -> Session:
    """超时推进：COLLECTING 且过了 deadline -> ABANDONED。"""
    if s.phase == Phase.COLLECTING and s.deadline:
        try:
            dl = datetime.fromisoformat(s.deadline)
        except ValueError:
            return s
        if now > dl:
            s.phase = Phase.ABANDONED
    return s


def mark_translated(s: Session) -> Session:
    """翻译完成后标记会话已进入 TRANSLATED。

    这一步是 handoff 的前置条件。
    之前状态机里没有这个转换，导致 COLLECTED -> HANDSOFF 直接跳步，
    handoff 抛「当前阶段不能退场」，翻译正文也就没能呈现给用户——
    调解是这个产品的招牌场景，这条路必须是通的。
    """
    if s.phase in (Phase.TRANSLATED, Phase.HANDSOFF):
        return s
    if s.phase != Phase.COLLECTED:
        raise MediationProtocolError(f"当前阶段不能标记为已翻译：{s.phase.value}")
    s.phase = Phase.TRANSLATED
    return s


def handoff(s: Session) -> Session:
    """翻译呈现完毕后交还话语权。"""
    if s.phase != Phase.TRANSLATED:
        raise MediationProtocolError(f"当前阶段不能退场：{s.phase.value}")
    s.phase = Phase.HANDSOFF
    return s
