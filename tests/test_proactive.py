# -*- coding: utf-8 -*-
"""门控主动消息的数值模型与门控。

这一版重写了「思念值」的语义（见 proactive/gate.py 的模块注释）：
分量不再由沉默累积，而由**候选的紧迫度**推导。
所以这里的核心断言是三条：
    1. 没有具体的事 -> 分量 0，永远不发；
    2. 沉默本身不产生任何分量；
    3. 真正的上限是频率（每天 / 每周），对齐立项书 3.5 的「每周 1–2 次」。
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from helpers import TempAppCase
from tc.proactive.gate import ProactiveGate, StateStore, UserState
from tc.util.clock import ManualClock


class TestNumericModel(unittest.TestCase):
    def setUp(self):
        self._dirs = getattr(self, "_dirs", [])

    def _gate(self, clock, items=()):
        from helpers import make_tempdir, remove_tempdir
        from tc.config import load_config
        from tc.memory.store import MemoryStore
        root = make_tempdir("gate-")
        self._dirs.append(root)
        cfg = load_config(root)
        store = MemoryStore(root / "memories")
        for scope, fact_type, text in items:
            store.append(scope, fact_type, text)
        states = StateStore(root / "state")
        return ProactiveGate(store, states, clock, cfg)

    def tearDown(self):
        from helpers import remove_tempdir
        for d in getattr(self, "_dirs", []):
            remove_tempdir(d)

    # ---------- 分量：沉默不产生分量 ----------

    def test_silence_alone_creates_no_weight(self):
        """核心断言：没有任何要说的事时，沉默多久都不会攒出分量。"""
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        gate = self._gate(clock)
        st = UserState(user="A")
        for _ in range(600):          # 模拟 10 小时
            gate.accumulate(st, clock.now())
            clock.advance(minutes=1)
        self.assertEqual(st.pending_weight, 0.0)
        ok, why = gate.should_send(st, clock.now())
        self.assertFalse(ok, why)
        self.assertIn("没有可说的事", why)

    def test_no_candidates_means_never_send(self):
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        gate = self._gate(clock)
        st = UserState(user="A", pending_weight=100.0, threshold=30.0)
        ok, why = gate.should_send(st, clock.now())
        self.assertFalse(ok)
        self.assertIn("没有可说的事", why)

    # ---------- 分量：由候选紧迫度推导 ----------

    def test_urgent_commitment_gives_high_weight(self):
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        gate = self._gate(clock, items=[("shared", "约定", "1 月 3 日一起看展")])
        st = UserState(user="A")
        gate.accumulate(st, clock.now())
        self.assertGreaterEqual(st.pending_weight, 100.0)
        ok, why = gate.should_send(st, clock.now())
        self.assertTrue(ok, why)

    def test_far_commitment_is_below_threshold(self):
        """三个月的约定不该现在提——紧迫度不够。"""
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        gate = self._gate(clock, items=[("shared", "约定", "4 月 1 日一起看展")])
        st = UserState(user="A")
        gate.accumulate(st, clock.now())
        self.assertLess(st.pending_weight, st.threshold)
        ok, why = gate.should_send(st, clock.now())
        self.assertFalse(ok)
        self.assertIn("不够急", why)

    def test_dated_commitment_within_month_is_above_threshold(self):
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        gate = self._gate(clock, items=[("shared", "约定", "1 月 20 日一起看展")])
        st = UserState(user="A")
        gate.accumulate(st, clock.now())
        self.assertGreaterEqual(st.pending_weight, st.threshold)

    def test_undated_commitment_is_low_priority(self):
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        gate = self._gate(clock, items=[("shared", "约定", "约好一起看展")])
        st = UserState(user="A")
        gate.accumulate(st, clock.now())
        self.assertLess(st.pending_weight, st.threshold)

    # ---------- 勿扰 ----------

    def test_quiet_raises_threshold_and_sets_silence(self):
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        gate = self._gate(clock, items=[("shared", "约定", "1 月 3 日一起看展")])
        st = UserState(user="A")
        before = st.threshold
        gate.set_quiet(st, clock.now())
        self.assertGreater(st.threshold, before)
        self.assertTrue(st.quiet_until)

    def test_quiet_blocks_sending(self):
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        gate = self._gate(clock, items=[("shared", "约定", "1 月 3 日一起看展")])
        st = UserState(user="A")
        gate.accumulate(st, clock.now())
        gate.set_quiet(st, clock.now())
        ok, why = gate.should_send(st, clock.now())
        self.assertFalse(ok)
        self.assertEqual(why, "勿扰中")

    def test_quiet_expires_then_may_send(self):
        """静默期结束后，若确实有急事，可以开口。"""
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        gate = self._gate(clock, items=[("shared", "约定", "1 月 3 日一起看展")])
        st = UserState(user="A")
        gate.accumulate(st, clock.now())
        gate.set_quiet(st, clock.now())
        clock.advance(hours=25)
        gate.accumulate(st, clock.now())
        ok, why = gate.should_send(st, clock.now())
        self.assertTrue(ok, why)

    # ---------- 反馈 ----------

    def test_comfortable_feedback_lowers_threshold(self):
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        gate = self._gate(clock)
        st = UserState(user="A", threshold=40.0)
        gate.on_feedback(st, 1)
        self.assertLess(st.threshold, 40.0)

    def test_annoyed_feedback_raises_threshold(self):
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        gate = self._gate(clock)
        st = UserState(user="A", threshold=40.0)
        gate.on_feedback(st, 3)
        self.assertGreater(st.threshold, 40.0)

    def test_interaction_records_time_not_desire(self):
        """互动不再「抵消思念」——因为从来没有思念可抵消。"""
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        gate = self._gate(clock)
        st = UserState(user="A", pending_weight=60.0, threshold=30.0)
        gate.on_interaction(st, clock.now())
        self.assertEqual(st.pending_weight, 60.0)
        self.assertTrue(st.last_chat_at)

    # ---------- 频率上限 ----------

    def test_daily_and_weekly_caps(self):
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        gate = self._gate(clock, items=[("shared", "约定", "1 月 3 日一起看展")])
        st = UserState(user="A")
        gate.accumulate(st, clock.now())
        gate.mark_sent(st, "k1", clock.now())

        # 3 小时后：距上次不足最小间隔（6 小时）
        clock.advance(hours=3)
        gate.accumulate(st, clock.now())
        ok, why = gate.should_send(st, clock.now())
        self.assertFalse(ok)
        self.assertIn("间隔", why)

        # 20 小时后：间隔够了，每天 1 条还没到上限（上限 2）-> 可以发
        clock.advance(hours=17)
        gate.accumulate(st, clock.now())
        ok, why = gate.should_send(st, clock.now())
        self.assertTrue(ok, why)
        gate.mark_sent(st, "k2", clock.now())

        # 再过 20 小时：本周已发 2 条 -> 撞每周上限
        # （每日窗口只算到 1 条，所以拦住它的是周上限，
        #   这正是「每周 1–2 次」那条约定该起的作用）
        clock.advance(hours=20)
        gate.accumulate(st, clock.now())
        ok, why = gate.should_send(st, clock.now())
        self.assertFalse(ok)
        self.assertIn("每周上限", why)

    def test_chat_cooldown_blocks_immediate_followup(self):
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        gate = self._gate(clock, items=[("shared", "约定", "1 月 3 日一起看展")])
        st = UserState(user="A")
        gate.accumulate(st, clock.now())
        gate.on_interaction(st, clock.now())
        ok, why = gate.should_send(st, clock.now())
        self.assertFalse(ok)
        self.assertIn("刚聊过", why)


class TestStateMigration(unittest.TestCase):
    def test_old_state_file_with_missing_value_is_readable(self):
        """旧状态文件存的是 missing_value（思念值），要能读进来。"""
        st = UserState.from_json({
            "user": "A", "missing_value": 42.0, "threshold": 30.0,
            "sent_keys": [], "feedback": {},
        })
        self.assertEqual(st.pending_weight, 42.0)

    def test_new_field_wins(self):
        st = UserState.from_json({
            "user": "A", "pending_weight": 7.0, "missing_value": 42.0,
        })
        self.assertEqual(st.pending_weight, 7.0)


class TestCandidates(TempAppCase):
    def test_only_joint_types_become_candidates(self):
        self.app.store.append("shared", "约定", "10 月 25 日一起看展")
        self.app.store.append("shared", "情绪", "今天心情不好")
        st = self.app.states.load("A")
        cands = self.app.proactive.collect_candidates(st, self.app.clock.now())
        texts = [c["text"] for c in cands]
        self.assertIn("10 月 25 日一起看展", texts)
        self.assertNotIn("今天心情不好", texts)

    def test_sent_keys_are_deduped(self):
        self.app.store.append("shared", "约定", "10 月 25 日一起看展")
        st = self.app.states.load("A")
        cands = self.app.proactive.collect_candidates(st, self.app.clock.now())
        st.sent_keys = [c["key"] for c in cands]
        again = self.app.proactive.collect_candidates(st, self.app.clock.now())
        self.assertEqual(again, [])

    def test_private_layer_is_never_a_candidate(self):
        self.app.store.append("p_A", "约定", "只给 A 的秘密约定")
        st = self.app.states.load("A")
        cands = self.app.proactive.collect_candidates(st, self.app.clock.now())
        self.assertEqual(cands, [])


if __name__ == "__main__":
    unittest.main()
