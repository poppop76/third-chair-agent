# -*- coding: utf-8 -*-
"""主动消息调度器。

这是「AI 主动开口」能力的最后一公里：

    gate     决定**能不能**开口（数值模型）
    compose  决定**说什么**（模型撰写 + 独立审稿）
    scheduler 决定**什么时候开口**（循环）

没有它，前两者只是两个不会自己动的函数——
v4.0 定位的核心（AI 悄悄推对方一把）在真实使用中根本不会发生。

两条设计：
    1. **tick() 是纯函数**：给定 now 就给出结果，不碰时钟、不碰网络。
       所以它能被测试（推进 ManualClock 就能测「该发的那天会发」），
       也能被 CLI 的 `--once` 模式调用。
    2. **线程用 Event.wait 而不是 Timer**：
       Timer 对象在任务堆积时会无限累积，Event 不会。
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from ..core.observe import KIND_PROACTIVE, Observed
from ..memory.carry import DELIVERED
from .gate import Outbound

LOG = logging.getLogger("tc.scheduler")


@dataclass
class Scheduler:
    """主动消息调度器。

    依赖是从外面注入的（gate / composer / states / clock），
    它自己不 import 插件层——否则 plugin -> proactive -> plugin 就成环了。
    """

    gate: Any
    composer: Any
    states: Any
    clock: Any
    users: tuple[str, ...] = ("A", "B")
    interval: int = 60
    emit: Callable[[Outbound], None] | None = None
    logger: Any = None
    # 观察模式：照常生成、照常记账，但不真的投递（v4.11）。
    observe_store: Any = None

    _stop: threading.Event = field(default_factory=threading.Event, repr=False)
    _thread: threading.Thread | None = field(default=None, repr=False)

    # ---------- 单次 tick ----------

    def tick(self, now: datetime | None = None) -> list[Outbound]:
        """跑一轮：为每个收件人判断一次，该发的发出去。

        「收件人」这个词在 v4.0 之后有了新含义：
            - 共同约定的提醒 -> 收件人就是当事人自己（AI 找他说话）；
            - **转达**         -> 收件人是对方（AI 把 A 的话带给 B）。
        """
        now = now or self.clock.now()
        out: list[Outbound] = []
        for user in self.users:
            try:
                msg = self._tick_one(user, now)
            except Exception as e:
                # 单个收件人失败不影响其他人，也不终止线程。
                LOG.exception("scheduler tick failed for %s", user)
                continue
            if msg is not None:
                out.append(msg)
                if self.emit is not None:
                    self.emit(msg)
        return out

    def _tick_one(self, user: str, now: datetime) -> Outbound | None:
        st = self.states.load(user)
        # 分量由候选的紧迫度推导，每次判定前重算。
        self.gate.accumulate(st, now)
        ok, why, candidates = self.gate.plan(st, now)
        if not ok or not candidates:
            return None

        cand = candidates[0]
        key = cand.get("key", "")
        carry_id = cand.get("carry_id")

        if carry_id:
            # 转达：正文就是那个改写版（不重写、不带依据）。
            body = cand.get("ready_text") or cand.get("text", "")
            basis = ""
            recipient = cand.get("recipient", user)
        else:
            composed = self.composer.compose(
                fact={"text": cand.get("text", ""),
                      "fact_type": cand.get("fact_type", "约定"),
                      "key": key, "file": cand.get("file", "")},
                ctx=None)
            if not composed.ok:
                LOG.info("compose failed for %s: %s", key, composed.body)
                return None
            body = composed.body
            basis = composed.basis
            recipient = user

        # ---- 观察模式：生成照旧，投递暂停 ----
        #
        # 为什么「记账照旧」：
        #     不记的话，同一件事会被反复生成，
        #     观察箱里堆满同一句话。
        #     记了它就只出现一次——这正是我们想看的：
        #     「AI 到底想说什么、为什么只说这一次」。
        if (self.observe_store is not None
                and getattr(self.observe_store, "enabled", False)):
            try:
                self.observe_store.add(Observed(
                    kind=KIND_PROACTIVE, user=user, target=recipient,
                    text=body, basis=basis,
                    note=f"观察模式（依据 {key}）"))
            except Exception:
                LOG.exception("observe add failed")
            self.gate.mark_sent(st, key, now)
            self.states.save(st)
            return None

        # 记账：去重 + 频率统计。转达也要记（它占一次主动开口）。
        self.gate.mark_sent(st, key, now)
        self.states.save(st)

        # 转达还要在**账本**里标记已送达——
        # 只记 sent_keys 的话，账本里那条还是 pending，
        # 下一轮调度会再送一遍。
        if carry_id:
            ledger = getattr(self.gate, "carries", None)
            if ledger is not None:
                ledger.update(carry_id, state=DELIVERED,
                              delivered_at=now.isoformat())

        return Outbound(user=recipient, text=body, basis=basis, key=key,
                        sent_at=now.isoformat())

    # ---------- 线程 ----------

    def start(self) -> None:
        """启动后台线程。"""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self.run, name="tc-scheduler",
                                        daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def run(self) -> None:
        """线程主循环。"""
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                LOG.exception("scheduler tick failed")
            # 用 Event.wait 而不是 Timer：
            # stop() 能立刻唤醒它，而 Timer 在堆积时会留下越攒越多的对象。
            self._stop.wait(self.interval)
