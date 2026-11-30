# -*- coding: utf-8 -*-
"""约会模式的用例。

守的是三件事：
    1. **结束不等于还原**——权限要等系统回报；
    2. **不记快照就还原不了**——baseline 必须在提权前取；
    3. **过期也要还原**——不能因为没人点「结束」就把提权留着。
"""

from __future__ import annotations
import sys
from pathlib import Path

import unittest
from datetime import datetime, timedelta, timezone

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import ROOT  # noqa: F401  （把 src/ 放进 sys.path）
from tc.memory.date_mode import (
    DEFAULT_MINUTES, PERM_ELEVATED, PERM_RESTORED, STATE_ACTIVE,
    STATE_ENDED, STATE_RESTORED, DateModeStore,
)


class TestDateMode(unittest.TestCase):
    """约会模式：结束不等于还原，必须等系统回报。"""

    def setUp(self):
        self.store = DateModeStore()

    def test_start_is_active(self):
        s = self.store.start("A", "B", minutes=60)
        self.assertEqual(s.state, STATE_ACTIVE)
        self.assertEqual(s.permissions, PERM_ELEVATED)
        self.assertIsNotNone(self.store.active("A"))
        self.assertIsNotNone(self.store.active("B"))

    def test_end_is_not_restore(self):
        """结束之后权限**还在提权状态**，等系统回报。"""
        s = self.store.start("A", "B", minutes=60)
        ended = self.store.end("A")
        self.assertEqual(ended.state, STATE_ENDED)
        self.assertEqual(ended.permissions, PERM_ELEVATED)
        self.assertTrue(ended.needs_restore)
        self.assertEqual(len(self.store.pending_restore()), 1)

    def test_mark_restored_clears_pending(self):
        s = self.store.start("A", "B", minutes=60)
        self.store.end("A")
        self.store.mark_restored(s.id)
        self.assertEqual(self.store.pending_restore(), [])
        again = self.store.get(s.id)
        self.assertEqual(again.permissions, PERM_RESTORED)
        self.assertEqual(again.state, STATE_RESTORED)

    def test_expiry_also_needs_restore(self):
        """到期也要还原——不能因为没人点「结束」就把提权留着。"""
        s = self.store.start("A", "B", minutes=60)
        # 手动把到期时间推到过去
        past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        s.expires_at = past
        self.store._save(s)
        self.assertIsNone(self.store.active("A"))
        pending = self.store.pending_restore()
        self.assertEqual(len(pending), 1)

    def test_baseline_is_kept(self):
        """不记快照就还原不了——快照必须留着。"""
        base = {"location": "while_in_use", "motion": False}
        s = self.store.start("A", "B", baseline=base)
        again = self.store.get(s.id)
        self.assertEqual(again.baseline, base)

    def test_other_user_cannot_see(self):
        self.store.start("A", "B", minutes=60)
        self.assertIsNone(self.store.active("C"))

    def test_default_minutes(self):
        self.assertEqual(DEFAULT_MINUTES, 180)

    def test_clear(self):
        self.store.start("A", "B", minutes=60)
        self.assertGreaterEqual(self.store.clear(), 1)
        self.assertEqual(self.store.list(), [])


class TestDateModeFacade(unittest.TestCase):
    """约会模式的对外接口。"""

    def setUp(self):
        from tc.llm.providers.base import MockTarget
        from tc.plugin import ThirdChair
        from tc.plugin.storage import InMemoryStorage
        self.chair = ThirdChair(target=MockTarget("m", is_local=True),
                                storage=InMemoryStorage())

    def tearDown(self):
        self.chair.close()

    def test_start_and_end(self):
        s = self.chair.start_date_mode(minutes=30)
        self.assertIsNotNone(self.chair.date_mode())
        self.chair.end_date_mode()
        self.assertIsNone(self.chair.date_mode())
        self.assertEqual(len(self.chair.date_mode_pending_restore()), 1)

    def test_mark_restored(self):
        s = self.chair.start_date_mode(minutes=30)
        self.chair.end_date_mode()
        self.chair.mark_date_mode_restored(s.id)
        self.assertEqual(self.chair.date_mode_pending_restore(), [])


class TestStayLayering(unittest.TestCase):
    """停留时序：本地存全（带锚点），共享只给时长。"""

    def setUp(self):
        from tc.memory.observation import ObservationStore, Stay
        self.store = ObservationStore()
        self.Stay = Stay

    def test_local_stay_has_the_anchor(self):
        self.store.add_stay(self.Stay(user="A", date="2026-11-25",
                                       place="work",
                                       start="2026-11-25T09:12:00",
                                       end="2026-11-25T19:40:00", minutes=628))
        got = self.store.stays("A", days=30)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].place, "work")

    def test_shared_stay_has_no_anchor(self):
        """共享层里没有锚点——「TA 家」一旦共享，对方就能推出住址。"""
        self.store.shared_user = "B"
        self.store.add_stay(self.Stay(user="A", date="2026-11-25",
                                       place="work",
                                       start="2026-11-25T09:12:00",
                                       end="2026-11-25T19:40:00", minutes=628))
        shared = self.store.shared_stays()
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared[0].place, "")
        self.assertEqual(shared[0].minutes, 628)

    def test_no_shared_stay_without_opt_in(self):
        self.store.add_stay(self.Stay(user="A", date="2026-11-25",
                                       place="work",
                                       start="2026-11-25T09:12:00",
                                       end="2026-11-25T19:40:00", minutes=628))
        self.assertEqual(self.store.shared_stays(), [])

    def test_daily_has_longest_stay(self):
        self.store.add_stay(self.Stay(user="A", date="2026-11-25",
                                       place="work",
                                       start="2026-11-25T09:12:00",
                                       end="2026-11-25T19:40:00", minutes=628))
        d = self.store.daily("A", "2026-11-25")
        self.assertEqual(d.stays, 1)
        self.assertEqual(d.longest_stay_min, 628)


if __name__ == "__main__":
    unittest.main()