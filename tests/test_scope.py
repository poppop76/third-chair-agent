"""U-11 隔离：allowed_scopes 白名单与写入门禁。"""

from __future__ import annotations
import sys
from pathlib import Path

import unittest
from dataclasses import replace

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase
from tc.memory.gate import REJECT, decide_scope
from tc.memory.scope import (
    ALLOWED, allowed_scopes, private_scope, with_mode, with_user,
)


class TestScopeTable(unittest.TestCase):
    """可见范围表：形态 + 身份 -> 允许读哪些层。"""

    def test_chat_allows_shared_and_own_private(self):
        self.assertEqual(allowed_scopes("chat", "A"), frozenset({"shared", "p_A"}))
        self.assertEqual(allowed_scopes("chat", "B"), frozenset({"shared", "p_B"}))

    def test_mediation_allows_only_shared(self):
        self.assertEqual(allowed_scopes("mediation", "A"), frozenset({"shared"}))
        self.assertEqual(allowed_scopes("mediation", "B"), frozenset({"shared"}))

    def test_unknown_mode_or_user_rejected(self):
        with self.assertRaises(ValueError):
            allowed_scopes("nope", "A")
        with self.assertRaises(ValueError):
            allowed_scopes("chat", "C")


class TestWriteGate(unittest.TestCase):
    """写入门禁：调解形态要双方确认、约定类要确认才进共享层。"""

    class F:
        def __init__(self, t, subject=None, promote=False, both=False):
            self.type = t
            self.subject = subject
            self.request_promote = promote
            self.confirmed_by_both = both
            self.belongs_to = subject

    def test_mediation_rejects_unconfirmed(self):
        ctx = type("C", (), {"mode": "mediation", "user": "A"})()
        self.assertEqual(decide_scope(self.F("约定", both=False), ctx), REJECT)

    def test_mediation_accepts_both_confirmed(self):
        ctx = type("C", (), {"mode": "mediation", "user": "A"})()
        self.assertEqual(decide_scope(self.F("约定", both=True), ctx, confirmed=True),
                         "shared")

    def test_joint_type_goes_shared_when_confirmed(self):
        ctx = type("C", (), {"mode": "chat", "user": "A"})()
        self.assertEqual(decide_scope(self.F("计划"), ctx, confirmed=True), "shared")
        self.assertEqual(decide_scope(self.F("计划"), ctx, confirmed=False), "p_A")

    def test_personal_fact_goes_to_owner_private(self):
        ctx = type("C", (), {"mode": "chat", "user": "A"})()
        self.assertEqual(decide_scope(self.F("情绪", subject="B"), ctx), "p_B")
        self.assertEqual(decide_scope(self.F("情绪", subject=None), ctx), "p_A")

    def test_private_mode_stays_private(self):
        ctx = type("C", (), {"mode": "private", "user": "A"})()
        self.assertEqual(decide_scope(self.F("情绪"), ctx), "p_A")


class TestRealIsolation(TempAppCase):
    """真隔离：A 的私密层 B 检索不到，调解形态下私密层完全不读。"""

    def test_private_entry_not_retrievable_by_other_user(self):
        self.app.store.append("p_A", "情绪", "公司那边出点事，我很累")
        self.app.index.rebuild_scope("p_A")
        ctx_b = with_user(self.app.context(), "B")
        hits = self.app.retriever.search("我很累", ctx_b)
        self.assertEqual([h for h in hits if h.scope == "p_A"], [],
                         "B 不应检索到 A 的私密层")

    def test_shared_entry_retrievable_by_both(self):
        self.app.store.append("shared", "约定", "10 月 25 日一起去美术馆")
        self.app.index.rebuild_scope("shared")
        for user in ("A", "B"):
            ctx = with_user(self.app.context(), user)
            hits = self.app.retriever.search("美术馆", ctx)
            self.assertTrue(any(h.scope == "shared" for h in hits),
                            f"{user} 应能检索到共享层")

    def test_mediation_context_never_reads_private(self):
        self.app.store.append("p_A", "情绪", "我很生气因为他不回消息")
        self.app.index.rebuild_scope("p_A")
        ctx = with_mode(self.app.context(), "mediation")
        hits = self.app.retriever.search("生气", ctx)
        self.assertEqual([h for h in hits if h.scope != "shared"], [])


if __name__ == "__main__":
    unittest.main()
