# -*- coding: utf-8 -*-
"""转达的用例。

这一组守的是新定位最要紧的一条链：
    私下说的话 -> 改写 -> 审稿 -> 记账 -> 送达

以及最要紧的一条禁令：
    **私密原话不许出现在对方眼前。**
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from helpers import ROOT
from tc.llm.providers.base import MockTarget
from tc.memory.carry import (
    DELIVERED, LEAK_RATIO_LIMIT, PENDING, Carry, relay_leak_ratio,
)
from tc.plugin import ThirdChair


class TestLeakRatio(unittest.TestCase):
    def test_verbatim_is_one(self):
        raw = "他最近总不回消息，我很难过"
        self.assertEqual(relay_leak_ratio(raw, raw), 1.0)

    def test_rewrite_is_low(self):
        raw = "他最近总不回消息，我很难过"
        relay = "最近有点想跟你说说话"
        self.assertLess(relay_leak_ratio(raw, relay), LEAK_RATIO_LIMIT)

    def test_empty_relay_is_zero(self):
        self.assertEqual(relay_leak_ratio("随便什么", ""), 0.0)


class TestCarryAPI(unittest.TestCase):
    def setUp(self):
        self.chair = ThirdChair(target=MockTarget("mock", is_local=True),
                                storage=__import__(
                                    "tc.plugin.storage", fromlist=["x"]
                                ).InMemoryStorage())

    def tearDown(self):
        self.chair.close()

    def test_request_creates_ledger_entry(self):
        rec = self.chair.carry.request("他最近总不回消息", relay="最近有点想跟你说说话")
        self.assertTrue(rec.ok, rec.reason)
        self.assertEqual(rec.text, "最近有点想跟你说说话")
        out = self.chair.carry.list(user="A")
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].recipient, "B")
        self.assertEqual(out[0].state, PENDING)

    def test_verbatim_relay_is_rejected(self):
        raw = "他最近总不回消息，我很难过"
        rec = self.chair.carry.request(raw, relay=raw)
        self.assertFalse(rec.ok)
        self.assertIn("重合", rec.reason)
        self.assertEqual(self.chair.carry.list(user="A"), [])

    def test_empty_raw_is_rejected(self):
        rec = self.chair.carry.request("   ", relay="随便")
        self.assertFalse(rec.ok)

    def test_withdraw_before_delivery(self):
        rec = self.chair.carry.request("随便", relay="最近有点想跟你说说话")
        self.assertTrue(self.chair.carry.withdraw(rec.id))
        self.assertEqual(self.chair.carry.list(user="A")[0].state, "withdrawn")
        # 撤回之后不能再撤回
        self.assertFalse(self.chair.carry.withdraw(rec.id))

    def test_incoming_does_not_show_source(self):
        self.chair.carry.request("他最近总不回消息",
                                 relay="最近有点想跟你说说话")
        incoming = self.chair.carry.list(user="B", incoming=True)
        self.assertEqual(len(incoming), 1)
        self.assertNotIn("A", incoming[0].text)

    def test_model_rewrite_path(self):
        """没给 relay 时，由模型改写（mock 会返回空 -> 改不出来 -> 拒收）。"""
        rec = self.chair.carry.request("随便说点什么")
        # mock 的 submit 只对已知字段有内容，relay 是空的 ->
        # 改写失败 -> 安全地拒收，而不是把原话送出去。
        self.assertFalse(rec.ok)


class TestPromoteSemantics(unittest.TestCase):
    """promote 的语义反转：原话留在私密层，转达走另一条路。"""

    def setUp(self):
        self.chair = ThirdChair(target=MockTarget("mock", is_local=True),
                                storage=__import__(
                                    "tc.plugin.storage", fromlist=["x"]
                                ).InMemoryStorage())

    def tearDown(self):
        self.chair.close()

    def test_promoted_fact_stays_private(self):
        item = self.chair.memory.remember("我最近有点难过", fact_type="情绪",
                                           promote=True, confirmed=True)
        self.assertEqual(item.scope, "p_A")
        self.assertEqual(self.chair.memory.shared(), [])

    def test_joint_type_still_goes_shared(self):
        item = self.chair.memory.remember("10 月 25 号一起看展",
                                           fact_type="约定", confirmed=True)
        self.assertEqual(item.scope, "shared")


class TestCarryAsProactiveCandidate(unittest.TestCase):
    """转达进主动消息通道。"""

    def setUp(self):
        from tc.plugin.storage import InMemoryStorage
        self.chair = ThirdChair(target=MockTarget("mock", is_local=True),
                                storage=InMemoryStorage())
        self.now = self.chair.clock.now()

    def tearDown(self):
        self.chair.close()

    def test_pending_carry_becomes_top_candidate(self):
        rec = self.chair.carry.request("他最近总不回消息",
                                       relay="最近有点想跟你说说话")
        st = self.chair.states.load("B")
        self.chair.gate.accumulate(st, self.now)
        cands = self.chair.gate.collect_candidates(st, self.now)
        self.assertTrue(cands)
        self.assertEqual(cands[0].get("carry_id"), rec.id)
        self.assertEqual(cands[0]["text"], "最近有点想跟你说说话")

    def test_delivered_carry_is_no_longer_a_candidate(self):
        rec = self.chair.carry.request("他最近总不回消息",
                                       relay="最近有点想跟你说说话")
        self.chair.storage.carries.update(rec.id, state=DELIVERED)
        st = self.chair.states.load("B")
        cands = self.chair.gate.collect_candidates(st, self.now)
        self.assertEqual([c for c in cands if c.get("carry_id")], [])

    def test_deliver_marks_it_sent(self):
        rec = self.chair.carry.request("他最近总不回消息",
                                       relay="最近有点想跟你说说话")
        msg = self.chair.proactive.deliver(rec.id)
        self.assertTrue(msg.ok)
        self.assertEqual(self.chair.storage.carries.get(rec.id).state, DELIVERED)


if __name__ == "__main__":
    unittest.main()
