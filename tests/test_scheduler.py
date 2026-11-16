# -*- coding: utf-8 -*-
"""调度器的用例。

这一组守的是「AI 主动开口」这条链真的闭上了：
    gate 决定能不能 -> compose 决定说什么 -> scheduler 决定什么时候说。

没有 scheduler，前两者只是两个不会自己动的函数。
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from tc.llm.providers.base import MockTarget
from tc.memory.carry import DELIVERED, PENDING
from tc.plugin import ThirdChair
from tc.util.clock import ManualClock


class TestScheduler(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.clock = ManualClock(self.now)
        self.chair = ThirdChair(target=MockTarget("mock", is_local=True),
                                clock=self.clock)

    def tearDown(self):
        self.chair.close()

    def _scheduler(self, **kw):
        return self.chair.make_scheduler(**kw)

    # ---------- 没有话可说就不说 ----------

    def test_nothing_said_without_candidates(self):
        sched = self._scheduler()
        out = sched.tick(self.now)
        self.assertEqual(out, [])

    def test_nothing_said_when_only_quiet(self):
        st = self.chair.states.load("A")
        self.chair.gate.set_quiet(st, self.now)
        self.chair.states.save(st)
        sched = self._scheduler()
        self.assertEqual(sched.tick(self.now), [])

    # ---------- 共同约定的提醒 ----------

    def test_shared_commitment_is_sent_to_both(self):
        """共同约定的提醒是**双方各收一条**。

        为什么不是只提醒一个人：谁该被提醒，由「共同」决定，
        不由 AI 判断——AI 自己挑一个人提醒，那就是在选边站。
        """
        self.chair.memory.write("shared", "1 月 3 日一起去看展", fact_type="约定")
        sched = self._scheduler()
        out = sched.tick(self.now)
        self.assertEqual(len(out), 2)
        self.assertEqual(sorted(o.user for o in out), ["A", "B"])
        self.assertTrue(out[0].text)

    # ---------- 转达：送给对方，且只送一次 ----------

    def test_pending_carry_is_delivered_to_recipient(self):
        rec = self.chair.carry.request("他最近总不回消息",
                                       relay="最近有点想跟你说说话")
        self.assertTrue(rec.ok, rec.reason)
        sched = self._scheduler()
        out = sched.tick(self.now)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].user, "B", "转达应当送给收件人 B")
        self.assertEqual(out[0].text, "最近有点想跟你说说话")
        # 账本里标记已送达
        self.assertEqual(self.chair.storage.carries.get(rec.id).state, DELIVERED)

    def test_carry_is_not_delivered_twice(self):
        rec = self.chair.carry.request("他最近总不回消息",
                                       relay="最近有点想跟你说说话")
        sched = self._scheduler()
        sched.tick(self.now)
        out = sched.tick(self.now)
        self.assertEqual(out, [], "已送达的不该再送一遍")

    def test_carry_goes_to_its_own_recipient_only(self):
        """给 A 调度时，不该把「要送给 B 的转达」当成 A 的候选。"""
        self.chair.carry.request("他最近总不回消息",
                                 relay="最近有点想跟你说说话")   # A -> B
        st_a = self.chair.states.load("A")
        cands_a = self.chair.gate.collect_candidates(st_a, self.now)
        self.assertEqual([c for c in cands_a if c.get("carry_id")], [],
                         "A 不该看到要送给 B 的转达")

    # ---------- 频率上限 ----------

    def test_frequency_cap_holds(self):
        for i in range(3):
            self.chair.memory.write("shared", f"1 月 3 日约定 {i}",
                                    fact_type="约定")
        sched = self._scheduler()
        # 第一轮：每天 2 条的上限还没到，两人各一条
        first = sched.tick(self.now)
        self.assertEqual(len(first), 2)
        # 同一天再来：撞每日上限
        second = sched.tick(self.now + timedelta(hours=1))
        self.assertEqual(second, [], "撞了每日上限就不该再发")

    # ---------- 线程 ----------

    def test_start_and_stop(self):
        sched = self._scheduler(interval=1)
        sched.start()
        thread = sched._thread
        self.assertIsNotNone(thread)
        self.assertTrue(thread.is_alive())
        sched.stop()
        self.assertFalse(thread.is_alive())
        self.assertIsNone(sched._thread, "停掉之后线程引用应清空")


if __name__ == "__main__":
    unittest.main()
