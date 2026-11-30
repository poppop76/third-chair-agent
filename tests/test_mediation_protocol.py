"""U-29 调解协议：Step 3 硬门与状态迁移。"""

from __future__ import annotations
import sys
from pathlib import Path

import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase
from tc.memory.scope import with_mode
from tc.mediation.session import (
    MediationProtocolError, Phase, advance, create_session, join, submit,
)


def _now():
    return datetime.now(timezone.utc)


class TestMediationProtocol(unittest.TestCase):
    """调解会话：两边交齐才翻，一人份不算。"""

    def setUp(self):
        self.s = create_session(["A", "B"], _now())

    def test_starts_collecting(self):
        self.assertEqual(self.s.phase, Phase.COLLECTING)
        self.assertFalse(self.s.submitted["A"])
        self.assertFalse(self.s.submitted["B"])

    def test_submission_marks_and_moves_to_collected(self):
        submit(self.s, "A", "他根本不听我说话")
        self.assertTrue(self.s.submitted["A"])
        self.assertEqual(self.s.phase, Phase.COLLECTING)
        submit(self.s, "B", "我以为他在开玩笑")
        self.assertEqual(self.s.phase, Phase.COLLECTED)

    def test_cannot_submit_twice(self):
        submit(self.s, "A", "x")
        with self.assertRaises(MediationProtocolError):
            submit(self.s, "A", "y")

    def test_cannot_submit_empty(self):
        with self.assertRaises(MediationProtocolError):
            submit(self.s, "A", "   ")

    def test_non_member_cannot_submit(self):
        s = create_session(["A"], _now())
        with self.assertRaises(MediationProtocolError):
            submit(s, "B", "x")

    def test_join_adds_member(self):
        s = join(self.s, "B")
        self.assertIn("B", s.members)

    def test_timeout_marks_abandoned(self):
        later = _now() + timedelta(minutes=31)
        s = advance(self.s, later)
        self.assertEqual(s.phase, Phase.ABANDONED)


class TestHardGate(TempAppCase):
    """调解硬门：没交齐不许翻。"""

    def test_translate_refused_before_both_submitted(self):
        from tc.mediation.pipeline import translate_session
        from tc.mediation.session import SessionStore, submit

        store = SessionStore(self.app.memories)
        s = create_session(["A", "B"], _now())
        store.save(s)
        submit(s, "A", "他根本不听我说话")
        store.save(s)

        ctx = with_mode(self.app.context(), "mediation")
        with self.assertRaises(MediationProtocolError):
            translate_session(s, self.app.client, ctx)

    def test_translate_ok_after_both_submitted(self):
        from tc.mediation.pipeline import translate_session
        from tc.mediation.session import submit

        s = create_session(["A", "B"], _now())
        submit(s, "A", "他根本不听我说话")
        submit(s, "B", "我以为他在开玩笑")
        ctx = with_mode(self.app.context(), "mediation")
        tr = translate_session(s, self.app.client, ctx)
        self.assertIn("感受上", tr.text_for_a)
        self.assertIn("感受上", tr.text_for_b)


if __name__ == "__main__":
    unittest.main()
