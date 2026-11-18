# -*- coding: utf-8 -*-
"""门控主动消息。

数值模型（4.9.1 / 4.9.2）：
    pending_weight  待说出的分量。只由「具体有什么事」决定。
    threshold       开口门槛。多急才值得开口。
所有时间都通过 Clock 取，测试里用 ManualClock 推进（5.6 E24）。

为什么这里没有「思念值」：
    旧版有个 missing_value（思念值），每分钟无条件 +0.5。
    它的语义是「你不理我，我就想你」——这与本产品的三条硬约束直接冲突：
      ① 站队感知：如果 AI「想」A，它就偏向 A 了（K1 停止条件）；
      ② 不诱导情感依赖（非目标）：「我等你好久了」就是依赖钩子，
         和社交 App 的 DAU 推送是同一个结构；
      ③ 「被惦记」的感觉：被惦记 = 有具体的事在惦记你，
         不等于「它想我」。

    所以分量改成**由候选的紧迫度推导**：
      - 没有未发的共同记忆 -> 分量 0，AI 永远闭嘴；
      - 有共同记忆 -> 分量 = 最急那件事的紧迫度（约定越近越急）；
      - 沉默不产生任何分量。沉默只影响门槛（久未互动门槛降低），
        那是「更愿意想起那件事」，不是「想说话」。

    真正的上限是频率：每天最多 2 条、每周最多 2 条，
    对齐立项书 3.5 的「每周 1–2 次」与「从被惦记变成被打扰」的边界。
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..core.protocol import Context
from ..infra.atomicio import atomic_write_json
from ..memory.store import PROACTIVE_TYPES, MemoryStore
from ..util.clock import Clock

TICK_SECONDS = 60

# 紧迫度分级。约定越近，越该被想起。
URGENT = 1.00      # <= 3 天
NEAR = 0.60        # <= 7 天
SOON = 0.35        # <= 30 天
FAR = 0.20         # 更远，或没有日期


@dataclass
class UserState:
    user: str
    # 待说出的分量（0 – 100）。旧版叫 missing_value（思念值），已废弃。
    pending_weight: float = 0.0
    threshold: float = 30.0
    last_outbound_at: str | None = None
    last_chat_at: str | None = None
    quiet_until: str | None = None
    # 当前性格（personality.py 的 key）。默认 default = 产品本来的样子。
    persona: str = "default"
    sent_keys: list[str] = field(default_factory=list)
    sent_times: list[str] = field(default_factory=list)
    feedback: dict = field(default_factory=lambda: {"comfortable": 0, "neutral": 0,
                                                    "annoyed": 0, "no_reply": 0})

    def to_json(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_json(d: dict) -> "UserState":
        # 兼容旧状态文件：老版本存的是 missing_value（思念值）。
        # 读进来但不再按「思念」用——它会被下一次 tick 重算覆盖。
        weight = d.get("pending_weight")
        if weight is None:
            weight = d.get("missing_value", 0.0)
        return UserState(
            user=d.get("user", ""),
            pending_weight=float(weight),
            threshold=float(d.get("threshold", 30.0)),
            last_outbound_at=d.get("last_outbound_at"),
            last_chat_at=d.get("last_chat_at"),
            quiet_until=d.get("quiet_until"),
            persona=str(d.get("persona") or "default"),
            sent_keys=list(d.get("sent_keys", [])),
            sent_times=list(d.get("sent_times", [])),
            feedback=dict(d.get("feedback", {"comfortable": 0, "neutral": 0,
                                              "annoyed": 0, "no_reply": 0})),
        )


@dataclass
class Outbound:
    user: str
    text: str
    basis: str
    key: str
    sent_at: str


class StateStore:
    def __init__(self, root: Path) -> None:
        self.dir = Path(root) / "users"
        self.dir.mkdir(parents=True, exist_ok=True)

    def path(self, user: str) -> Path:
        return self.dir / f"{user}.json"

    def load(self, user: str) -> UserState:
        p = self.path(user)
        if p.exists():
            try:
                return UserState.from_json(json.loads(p.read_text(encoding="utf-8")))
            except Exception:
                pass
        return UserState(user=user)

    def save(self, st: UserState) -> None:
        atomic_write_json(self.path(st.user), st.to_json())


class ProactiveGate:
    def __init__(self, store: MemoryStore, states: StateStore, clock: Clock,
                 cfg, carries: Any = None) -> None:
        self.store = store
        self.states = states
        self.clock = clock
        self.cfg = cfg
        # 转达账本（可为空——没有账本时这条路径整个不启用）
        self.carries = carries

    # ---------- 数值模型 ----------

    def accumulate(self, st: UserState, now: datetime) -> None:
        """更新「待说出的分量」。

        **沉默不再产生分量。** 这是这一版最重要的一处改动：
        旧版每分钟无条件 +0.5，等于「你不理我」本身成了我理你的理由。

        现在分量只由候选的紧迫度决定；没有候选就是 0，AI 永远闭嘴。
        """
        p = self.cfg.proactive
        cand = self.collect_candidates(st, now)
        if cand:
            # 用候选**自带**的 urgency，不要现算。
            # urgency_of 是从文本里找日期的——转达（「最近有点想跟你说说话」）
            # 没有日期，现算会得到最低档，分量永远过不了门槛，
            # 结果是转达**送不出去**。
            best = max(float(c.get("urgency", 0.0)) for c in cand)
            # 性格影响主动消息的活跃度：话多的人设更主动，克制的人设更安静。
            # 这不是装饰——它是「主动消息打扰率」这个指标的调节阀。
            mult = self._persona_mult(st)
            st.pending_weight = min(100.0, round(best * 100.0 * mult, 2))
        else:
            st.pending_weight = 0.0

        # 久未互动 -> 门槛降低（更愿意想起那件事）。
        # 注意这是「想起那件事」而不是「想说话」——
        # 它不会在没有候选时凭空造出一次主动开口。
        hours_since = self._hours_since(st.last_outbound_at, now)
        if hours_since is not None and hours_since > 24:
            days = int(hours_since // 24)
            st.threshold = max(p.min_threshold, st.threshold - p.idle_decay_per_day * days)

    @staticmethod
    def _persona_mult(st: UserState) -> float:
        """性格的主动消息频率倍率。认不出的性格按 1.0 处理。"""
        try:
            from ..personality import get as _get_persona
            p = _get_persona(st.persona)
            return float(p.proactive_mult) if p else 1.0
        except Exception:
            return 1.0

    def urgency_of(self, text: str, now: datetime) -> float:
        """一条共同记忆有多该被想起。

        约定越近越急；没有日期的共同约定优先级最低。
        """
        days = self._days_until(text, now)
        if days is None:
            return FAR
        if days <= 3:
            return URGENT
        if days <= 7:
            return NEAR
        if days <= 30:
            return SOON
        return FAR

    @staticmethod
    def _days_until(text: str, now: datetime) -> int | None:
        """从「10 月 25 日」这类文本里算出距今天数（负数=已过）。"""
        m = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]", text)
        if not m:
            return None
        try:
            target = now.replace(year=now.year, month=int(m.group(1)),
                                  day=int(m.group(2)), hour=0, minute=0)
        except ValueError:
            return None
        return (target.date() - now.date()).days

    def _hours_since(self, iso: str | None, now: datetime) -> float | None:
        if not iso:
            return None
        try:
            t = datetime.fromisoformat(iso)
        except ValueError:
            return None
        return max(0.0, (now - t).total_seconds() / 3600.0)

    def _has_urgent_shared(self, now: datetime) -> bool:
        for item in self.store.list_scope_items("shared"):
            if item.fact_type not in PROACTIVE_TYPES:
                continue
            if self._within_days(item.text, now, 3):
                return True
        return False

    @staticmethod
    def _within_days(text: str, now: datetime, days: int) -> bool:
        d = ProactiveGate._days_until(text, now)
        return d is not None and 0 <= d <= days

    # ---------- 勿扰与反馈 ----------

    def set_quiet(self, st: UserState, now: datetime,
                  hours: int | None = None) -> UserState:
        """勿扰：抬高开口门槛，但不归零。

        两个动作缺一不可：
          1. 抬高开口门槛 —— 以后要更"想"才会开口；
          2. 设一段静默期 —— 否则如果分量本来就已经过线，
             下一分钟它就会立刻开口，勿扰形同虚设。
        静默期结束后，若紧迫度确实越过了被抬高的门槛，才会发送。

        注意「不归零」现在没有以前那么要紧了：分量是推导出来的，
        下一个 tick 会按候选重算。但门槛仍然要抬——
        它决定「多急的事才值得在勿扰期结束后开口」。
        """
        hours = self.cfg.proactive.quiet_hours if hours is None else hours
        st.threshold = min(self.cfg.proactive.max_threshold,
                           st.threshold + self.cfg.proactive.quiet_threshold_delta)
        st.quiet_until = (now + timedelta(hours=hours)).isoformat()
        return st

    def on_interaction(self, st: UserState, now: datetime) -> UserState:
        """用户跟 AI 日常互动过。

        旧版在这里把「思念值」打掉 0.4 倍——因为旧版里思念值是
        「你不理我我就想你」，互动一下就想少点。
        新版没有「想念」这个量：具体的事不会因为用户刚聊过就变得不重要。

        互动真正影响的是「现在适不适合再凑上去」：
        刚聊过就短时间内别主动开口，所以记一个时间戳。
        """
        st.last_chat_at = now.isoformat()
        return st

    def on_feedback(self, st: UserState, level: int) -> UserState:
        """对最近一条主动消息的反馈：1 舒服 / 2 一般 / 3 烦。

        舒服 -> 门槛降低（这类消息受欢迎，更愿意想起那件事）
        烦   -> 门槛抬高（被打扰了，需要更急的事才开口）
        """
        key = {1: "comfortable", 2: "neutral", 3: "annoyed"}.get(level, "no_reply")
        st.feedback[key] = st.feedback.get(key, 0) + 1
        if level in (1, 2):
            st.threshold = max(self.cfg.proactive.min_threshold, st.threshold - 10.0)
        elif level == 3:
            st.threshold = min(self.cfg.proactive.max_threshold, st.threshold + 15.0)
        return st

    # ---------- 触发判定 ----------

    def should_send(self, st: UserState, now: datetime,
                    partner_active: bool = True) -> tuple[bool, str]:
        ok, why, _ = self.plan(st, now, partner_active=partner_active)
        return ok, why

    def plan(self, st: UserState, now: datetime, *,
             partner_active: bool = True) -> tuple[bool, str, list[dict]]:
        """完整判定：能不能发 + 为什么 + 拿什么发。

        这是立项书 4.9.2 调度流程里那段代码的真正实现。
        顺序很重要：**先看有没有话可说**，再看别的。
        没有具体的事 -> 直接不发，不管分数多高。
        """
        p = self.cfg.proactive
        cand = self.collect_candidates(st, now)
        if not cand:
            return False, "没有可说的事（共享层没有未发过的共同记忆）", []
        if st.pending_weight < st.threshold:
            return False, f"不够急（分量 {st.pending_weight:.0f} < 门槛 {st.threshold:.0f}）", cand
        if st.quiet_until:
            try:
                if now < datetime.fromisoformat(st.quiet_until):
                    return False, "勿扰中", cand
            except ValueError:
                pass
        if st.last_outbound_at:
            hours = self._hours_since(st.last_outbound_at, now)
            if hours is not None and hours < p.min_interval_hours:
                return False, "距上次不足最小间隔", cand
        # 刚聊过就别凑上去。
        if st.last_chat_at:
            mins = self._hours_since(st.last_chat_at, now)
            if mins is not None and mins * 60 < p.chat_cooldown_minutes:
                return False, "刚聊过，暂不打扰", cand
        # 频率上限：对齐立项书 3.5 的「每周 1–2 次」。
        #
        # 例外：**周上限对转达不生效**。转达是用户明确要求过的，
        # 等一周等于没做。每日上限与最小间隔仍然管着
        #（不然可以一次性刷十条过去）。
        has_carry = any(c.get("carry_id") for c in cand)
        if self.sent_in_window(st, now, days=1) >= p.max_per_day:
            return False, "已达每日上限", cand
        if not has_carry and self.sent_in_window(st, now, days=7) >= p.max_per_week:
            return False, "已达每周上限", cand
        if not partner_active:
            return False, "对方长期不活跃", cand
        return True, "ok", cand

    def sent_in_window(self, st: UserState, now: datetime, days: int) -> int:
        """最近 N 天里已经发了几条。"""
        n = 0
        for iso in st.sent_times:
            try:
                t = datetime.fromisoformat(iso)
            except ValueError:
                continue
            if (now - t).total_seconds() <= days * 86400:
                n += 1
        return n

    def mark_sent(self, st: UserState, key: str, now: datetime) -> UserState:
        """记一条已发出的主动消息（去重 + 频率统计）。"""
        st.sent_keys.append(key)
        st.sent_times.append(now.isoformat())
        st.last_outbound_at = now.isoformat()
        # 只留最近 20 条，与立项书 4.9.1 的状态表一致。
        st.sent_keys = st.sent_keys[-20:]
        st.sent_times = st.sent_times[-20:]
        return st

    # ---------- 候选 ----------

    def collect_candidates(self, st: UserState, now: datetime) -> list[dict]:
        """可用来触发主动消息的共享层事实。

        三条硬约束：
            1. 只从共享层取（私密层永不作为主动消息素材）；
            2. 只取 约定 / 计划 / 纪念日（情绪类不主动提起）；
            3. 发过的不再发（按 key 去重）。
        """
        out: list[dict] = []
        # 转达：待送达的转达是最优先的候选——
        # 用户明确要求过的事，不该排在「三个月后的约定」后面。
        #
        # **只取送给这个收件人的**。不按收件人过滤的话，
        # 给 A 调度时会把「要送给 B 的转达」当成 A 的候选，
        # 结果是 A 收到了本该给 B 的话。
        for c in (self.carries.list(state="pending") if self.carries else []):
            if c.recipient != st.user:
                continue
            out.append({
                "key": f"carry:{c.id}", "text": c.text, "file": "转达",
                "fact_type": "转达", "urgent": True, "days_left": 0,
                "urgency": 1.0, "priority": -1,
                "carry_id": c.id, "ready_text": c.text,
                "recipient": c.recipient, "sender": c.sender,
            })
        for item in self.store.list_scope_items("shared"):
            if item.fact_type not in PROACTIVE_TYPES:
                continue
            if item.key in st.sent_keys:
                continue
            days = self._days_until(item.text, now)
            urgent = days is not None and 0 <= days <= 3
            out.append({
                "key": item.key, "text": item.text, "file": item.file,
                "fact_type": item.fact_type, "urgent": urgent,
                "days_left": days,
                "urgency": self.urgency_of(item.text, now),
                "priority": 0 if urgent else 1,
            })
        out.sort(key=lambda c: (-c["urgency"], c["key"]))
        return out
