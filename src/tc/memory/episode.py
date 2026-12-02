# -*- coding: utf-8 -*-
"""L3 情景层：一整件事的**原文**。

为什么需要它（docs/memory-design.md 第 1 章）：
    L1 事实层只留**结论**（「我们说好 11 月 20 号看展」），
    L3 情景层留**过程**（「那天到底怎么聊的」）。
    两者不是一回事：结论能回答「是什么」，原文能回答「当时怎么说」。

    而「当时怎么说」对陪伴型 AI 特别重要——
    用户说「上次那件事你还记得吗」，AI 要是只能背出结论，
    那它记的是**信息**，不是**这段经历**。

和会话历史（ChatLog）的区别（这是最容易混的地方）：
    会话历史  按**会话**切，给模型当**近期上下文**（最近 6 轮），
              随 /new 重开，随时可清空。
    话题段    按**话题**切，给模型当**「上次那次」的原话**，
              跨会话长期保留，能按话题/关键词检索，能单独删除。
    两者回答的是不同问题，生命周期也不同。

可见性：话题段是**谁和 AI 的对话**，就归谁。
    只有私密层，**没有 shared**——
    A 和 AI 私下说的话，B 不该因为「B 也在跟 AI 聊」就看到。

分段判据（三条，任一满足就封段）：
    1. **话题切换**：这一轮的话题标签和上一段不同；
    2. **空闲超时**：离上一轮超过 IDLE_MINUTES；
    3. **显式收尾**：用户说了「先不聊了」之类（由模型判定，不靠词表）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from ..infra.atomicio import atomic_write_text
from ..util.text import overlap_ratio

# 空闲多久算换了一段（分钟）。
#
# 为什么是 30 分钟：一次「坐下来聊聊」通常在半小时内聊完；
# 半小时后再开口，更像是另一次来找 AI 说话。
# 这条线是可以调的，但它必须存在——没有它，一段对话会无限长，
# 「上次那次」就永远指不到具体的一段。
IDLE_MINUTES = 30

# 封段原因
REASON_TOPIC = "topic_switch"     # 话题变了
REASON_IDLE = "idle_timeout"      # 空闲太久
REASON_EXPLICIT = "explicit_end"   # 用户说了结束
REASON_OPEN = ""                  # 还没封

SCOPES = ("private",)


@dataclass
class Turn:
    """一轮里的一条话。"""

    ts: str = ""
    role: str = "user"        # user | assistant
    mode: str = "chat"
    text: str = ""

    def to_json(self) -> dict:
        return {"ts": self.ts, "role": self.role, "mode": self.mode,
                "text": self.text}


@dataclass
class Episode:
    """一个话题段。"""

    id: str = ""
    scope: str = "private"
    topic: str = ""
    session_id: str = ""
    started_at: str = ""
    ended_at: str = ""
    closed_reason: str = REASON_OPEN
    turns: list[Turn] = field(default_factory=list)

    @property
    def is_open(self) -> bool:
        return not self.closed_reason

    @property
    def user_texts(self) -> list[str]:
        return [t.text for t in self.turns if t.role == "user"]

    def matches(self, query: str) -> float:
        """关键词命中度（0..1）。

        用**字符 2-gram 重叠**，不用词表——
        词表在中文短句上覆盖不了，而且改一次就要维护一次。
        话题词命中直接给满分：用户说「工作压力那次」，
        段的话题正好是「工作压力」，那就应该第一条命中。
        """
        if not query:
            return 0.0
        q = query.strip()
        # 话题词命中给满分，但要**至少两个字**：
        # 一个字的话题（「钱」）会在任何查询里乱命中，
        # 而单字包含判断（「t」是「t2」的子串）更是纯噪声。
        # 低于两个字就走下面的 2-gram 重叠。
        if len(self.topic) >= 2 and (self.topic in q or
                                     (len(q) >= 2 and q in self.topic)):
            return 1.0
        blob = " ".join(t.text for t in self.turns)
        return overlap_ratio(blob, q)


@dataclass
class EpisodeHit:
    """一段话题的召回项。

    形状与检索层的 Hit 对齐（鸭子类型），
    这样下钻控制器与工具渲染不用关心它来自哪一层。
    """

    scope: str = "private"
    file: str = ""
    text: str = ""
    fact_type: str = "情景"
    created_at: str = ""
    last_updated: str = ""
    topic: list[str] = field(default_factory=list)
    mentions: int = 1
    mentioned_at: list[str] = field(default_factory=list)
    is_neighbor: bool = False
    is_impression: bool = False
    is_episode: bool = True
    confidence: float = 0.0
    evidence_count: int = 1
    metadata: dict = field(default_factory=dict)


def episode_hits(episodes: Iterable["Episode"], *, limit: int = 3,
                  max_chars: int = 400) -> list[EpisodeHit]:
    """把话题段压成召回项。

    压成**一段可读的对话摘要**而不是一堆碎片：
    原文太长会把上下文淹掉，而「当时说了什么」的关键信息
    通常就在前后两三句里。
    """
    out: list[EpisodeHit] = []
    for ep in list(episodes)[:max(1, limit)]:
        lines = []
        for t in ep.turns[:6]:
            who = "用户" if t.role == "user" else "AI"
            text = t.text.strip().replace("\n", " ")
            if len(text) > 80:
                text = text[:80] + "…"
            lines.append(f"{who}：{text}")
        body = " / ".join(lines)
        if len(body) > max_chars:
            body = body[:max_chars] + "…"
        out.append(EpisodeHit(
            scope=ep.scope,
            file=f"episodes/{ep.scope}/{ep.id}",
            text=body,
            fact_type="情景",
            created_at=ep.started_at,
            last_updated=ep.ended_at,
            topic=[ep.topic] if ep.topic else [],
            mentions=len(ep.turns),
            evidence_count=len(ep.turns),
            metadata={
                "scope": ep.scope,
                "episode_id": ep.id,
                "topic": ep.topic,
                "created_at": ep.started_at,
                "turns": len(ep.turns),
                "is_episode": True,
                # 情景层的证据是「那几轮对话」
                "evidence_count": len(ep.turns),
            },
        ))
    return out


class BaseEpisodeStore:
    """话题段的公共逻辑（分段 / 检索）。

    子类只负责「怎么存」。分段规则只有一份实现，
    文件版与内存版行为**完全一致**——
    否则测试里过的是内存版、跑的是文件版，等于没测。
    """

    def __init__(self) -> None:
        # scope -> 当前还开着的段落 id。
        # 放内存里（进程内自己知道），重启后靠扫描恢复——
        # 扫描一次的开销可以接受，话题段的数量是「几十」级别。
        self._open: dict[str, str] = {}

    # ---- 子类接口 ----
    def _persist(self, ep: Episode) -> None:
        raise NotImplementedError

    def _load(self, scope: str, episode_id: str) -> Episode | None:
        raise NotImplementedError

    def _all(self, scope: str | None = None) -> list[Episode]:
        raise NotImplementedError

    def _remove(self, scope: str, episode_id: str) -> bool:
        raise NotImplementedError

    # ---------- 写入 ----------

    def append_turn(self, scope: str, *, session_id: str = "",
                    mode: str = "chat", user_text: str = "",
                    assistant_text: str = "", topic: str = "",
                    closed: bool = False,
                    now: datetime | None = None) -> Episode:
        """把一轮对话写进话题段，必要时先封一段。

        closed=True 表示这一轮是**收尾**（用户说先不聊了），
        写完就封段。
        """
        if scope not in SCOPES:
            raise ValueError(f"话题段只归私密层：{scope!r}（可用 private）")
        now = now or datetime.now(timezone.utc)
        topic = (topic or "").strip()
        ep = self._current(scope)
        reason = ""

        if ep is None:
            ep = Episode(id=_new_id(now), scope=scope, topic=topic,
                         session_id=session_id, started_at=now.isoformat(),
                         ended_at="", closed_reason=REASON_OPEN)
        else:
            if topic and ep.topic and topic != ep.topic:
                reason = REASON_TOPIC
            elif self._idle_minutes(ep, now) > IDLE_MINUTES:
                reason = REASON_IDLE

        if reason:
            # 封旧段、开新段。旧段的最后一条话留在旧段里。
            self._close(ep, now, reason)
            ep = Episode(id=_new_id(now), scope=scope, topic=topic,
                         session_id=session_id, started_at=now.isoformat(),
                         ended_at="", closed_reason=REASON_OPEN)

        ts = now.isoformat()
        if user_text:
            ep.turns.append(Turn(ts=ts, role="user", mode=mode,
                                  text=user_text))
        if assistant_text:
            ep.turns.append(Turn(ts=ts, role="assistant", mode=mode,
                                  text=assistant_text))
        if topic and not ep.topic:
            ep.topic = topic
        if not ep.session_id and session_id:
            ep.session_id = session_id

        if closed:
            self._close(ep, now, REASON_EXPLICIT)
        else:
            self._persist(ep)
            self._open[scope] = ep.id
        return ep

    def _current(self, scope: str) -> Episode | None:
        ep_id = self._open.get(scope)
        if ep_id:
            ep = self._load(scope, ep_id)
            if ep is not None and ep.is_open:
                return ep
        # 内存里没有（或那一段已经封了）-> 扫一遍找还开着的
        for ep in reversed(self._all(scope)):
            if ep.is_open:
                self._open[scope] = ep.id
                return ep
        self._open.pop(scope, None)
        return None

    @staticmethod
    def _idle_minutes(ep: Episode, now: datetime) -> float:
        if not ep.turns:
            return 0.0
        last = ep.turns[-1].ts
        try:
            prev = datetime.fromisoformat(last.replace("Z", "+00:00"))
        except ValueError:
            return 0.0
        if prev.tzinfo is None:
            prev = prev.replace(tzinfo=timezone.utc)
        return max(0.0, (now - prev).total_seconds() / 60.0)

    def _close(self, ep: Episode, now: datetime, reason: str) -> None:
        ep.ended_at = now.isoformat()
        ep.closed_reason = reason
        self._persist(ep)
        self._open.pop(ep.scope, None)

    # ---------- 读取 ----------

    def read(self, scope: str, episode_id: str) -> Episode | None:
        return self._load(scope, episode_id)

    def _check_scope(self, scope: str) -> str:
        """层名校验。

        话题段只归私密层（没有 shared，也没有按人分的层）。
        未知层名一律拒绝——静默地返回空列表会让人以为
        「查不到」其实是「写错了层名」。
        """
        if scope not in SCOPES:
            raise ValueError(f"话题段只归私密层：{scope!r}（可用 private）")
        return scope

    def list_episodes(self, scope: str | None = None) -> list[Episode]:
        if scope is not None:
            self._check_scope(scope)
        out = self._all(scope)
        out.sort(key=lambda e: e.started_at or "")
        return out

    def search(self, scope: str, query: str, *, limit: int = 5
               ) -> list[tuple[Episode, float]]:
        """按话题或关键词找话题段。

        返回 [(话题段, 命中度)]，命中度高的在前。
        """
        self._check_scope(scope)
        q = (query or "").strip()
        if not q:
            return []
        scored: list[tuple[Episode, float]] = []
        for ep in self.list_episodes(scope):
            score = ep.matches(q)
            if score > 0:
                scored.append((ep, round(score, 4)))
        scored.sort(key=lambda x: (-x[1], x[0].started_at or ""))
        return scored[:limit]

    def delete(self, scope: str, episode_id: str) -> bool:
        ok = self._remove(scope, episode_id)
        if ok and self._open.get(scope) == episode_id:
            self._open.pop(scope, None)
        return ok

    def clear(self, scope: str) -> int:
        n = 0
        for ep in self.list_episodes(scope):
            if self.delete(scope, ep.id):
                n += 1
        return n


class EpisodeStore(BaseEpisodeStore):
    """文件版话题段（MD 真相源）。

    目录：
        memories/episodes/private/A/<episode_id>.md
        memories/episodes/private/B/<episode_id>.md
    """

    def __init__(self, root: Path | str) -> None:
        super().__init__()
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    # ---- 路径 ----
    def _scope_dir(self, scope: str) -> Path:
        # 私密层只有一个：private/（本机用户自己的对话）。
        if scope not in SCOPES:
            raise ValueError(f"话题段只归私密层：{scope!r}")
        return self.root / "private"

    def _path(self, scope: str, episode_id: str) -> Path:
        return self._scope_dir(scope) / f"{episode_id}.md"

    # ---- 持久化 ----
    def _persist(self, ep: Episode) -> None:
        path = self._path(ep.scope, ep.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        head = [
            "---",
            f"scope: {ep.scope}",
            f"episode_id: {ep.id}",
            f"topic: {ep.topic}",
            f"session_id: {ep.session_id}",
            f"started_at: {ep.started_at}",
            f"ended_at: {ep.ended_at}",
            f"turns: {len(ep.turns)}",
            f"closed_reason: {ep.closed_reason}",
            "---",
            "",
        ]
        body: list[str] = []
        for t in ep.turns:
            body.append(f"## {t.ts} · {t.role}")
            body.append("")
            body.append(t.text)
            body.append("")
        atomic_write_text(path, "\n".join(head + body) + "\n")

    def _load(self, scope: str, episode_id: str) -> Episode | None:
        path = self._path(scope, episode_id)
        if not path.exists():
            return None
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            return None
        return _parse(raw, scope, episode_id)

    def _all(self, scope: str | None = None) -> list[Episode]:
        scopes = [scope] if scope else SCOPES
        out: list[Episode] = []
        for sc in scopes:
            d = self._scope_dir(sc)
            if not d.exists():
                continue
            for p in sorted(d.glob("*.md")):
                try:
                    raw = p.read_text(encoding="utf-8")
                except OSError:
                    continue
                ep = _parse(raw, sc, p.stem)
                if ep is not None:
                    out.append(ep)
        return out

    def _remove(self, scope: str, episode_id: str) -> bool:
        path = self._path(scope, episode_id)
        if not path.exists():
            return False
        try:
            path.unlink()
        except OSError:
            return False
        return True


class InMemoryEpisodeStore(BaseEpisodeStore):
    """内存版话题段（测试 / 一次性会话）。分段规则与文件版完全一致。"""

    def __init__(self) -> None:
        super().__init__()
        self._items: dict[tuple[str, str], Episode] = {}

    def _persist(self, ep: Episode) -> None:
        self._items[(ep.scope, ep.id)] = Episode(
            id=ep.id, scope=ep.scope, topic=ep.topic,
            session_id=ep.session_id, started_at=ep.started_at,
            ended_at=ep.ended_at, closed_reason=ep.closed_reason,
            turns=list(ep.turns))

    def _load(self, scope: str, episode_id: str) -> Episode | None:
        ep = self._items.get((scope, episode_id))
        if ep is None:
            return None
        return Episode(id=ep.id, scope=ep.scope, topic=ep.topic,
                       session_id=ep.session_id, started_at=ep.started_at,
                       ended_at=ep.ended_at, closed_reason=ep.closed_reason,
                       turns=list(ep.turns))

    def _all(self, scope: str | None = None) -> list[Episode]:
        scopes = [scope] if scope else SCOPES
        out: list[Episode] = []
        for (sc, _eid), ep in self._items.items():
            if sc in scopes:
                out.append(ep)
        return out

    def _remove(self, scope: str, episode_id: str) -> bool:
        return self._items.pop((scope, episode_id), None) is not None


def _parse(raw: str, scope: str, episode_id: str) -> Episode | None:
    """解析一个话题段文件。

    格式：
        ---
        key: value
        ---

        ## <ts> · user

        正文

        ## <ts> · assistant

        正文
    """
    import re
    lines = raw.splitlines()
    meta: dict[str, str] = {}
    turns: list[Turn] = []
    i = 0
    if lines and lines[0].strip() == "---":
        i = 1
        while i < len(lines) and lines[i].strip() != "---":
            line = lines[i]
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
            i += 1
        i += 1
    turn_re = re.compile(r"^##\s+(?P<ts>\S+)\s+·\s+(?P<role>user|assistant)\s*$")
    cur: Turn | None = None
    buf: list[str] = []
    for raw_line in lines[i:]:
        m = turn_re.match(raw_line)
        if m:
            if cur is not None:
                cur.text = "\n".join(buf).strip()
                turns.append(cur)
            cur = Turn(ts=m.group("ts"), role=m.group("role"))
            buf = []
            continue
        if cur is not None:
            buf.append(raw_line)
    if cur is not None:
        cur.text = "\n".join(buf).strip()
        turns.append(cur)

    return Episode(
        id=meta.get("episode_id", episode_id),
        scope=meta.get("scope", scope),
        topic=meta.get("topic", ""),
        session_id=meta.get("session_id", ""),
        started_at=meta.get("started_at", ""),
        ended_at=meta.get("ended_at", ""),
        closed_reason=meta.get("closed_reason", REASON_OPEN),
        turns=turns,
    )


def _new_id(now: datetime) -> str:
    # 命名规范：**日期-时分秒-短哈希**，全部用 `-` 分隔，日期可读。
    #
    # 为什么去掉 `ep_` 前缀：目录名 `episodes/` 已经说明了这是什么，
    # 文件名里再带一遍是冗余——而冗余前缀会让「按名字排序」
    # 和「按时间排序」对不上。
    # 为什么短哈希留 4 位：同一秒内封两段的话题是有可能的，
    # 4 位十六进制（65536 种）足够撞不出来。
    return f"{now.strftime('%Y-%m-%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
