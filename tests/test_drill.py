# -*- coding: utf-8 -*-
"""阶段 4：分级下钻的增益与停止条件。

要钉住的性质：
    ① 增益是**算出来的**（纯计算，不涉及模型）
    ② 五个停止条件各自会触发
    ③ 每一次下钻都留痕（可解释比聪明重要）
    ④ 情景层的内容在工具输出里被标成**原话**（不是事实）
"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.memory.drill import (                       # noqa: E402
    STOP_ALL_DONE, STOP_ANSWERED, STOP_BUDGET, STOP_EVIDENCE, STOP_LIMIT,
    STOP_LOW_GAIN, STOP_SATURATED, STOP_SPAN, DrillController, DrillLevel,
    estimate_tokens,
)

NOW = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)


class _Item:
    """最小的召回项（鸭子类型）。"""

    def __init__(self, text, created_at=None, evidence=1, meta=None,
                 cosine=0.0, keyword=0.0):
        self.text = text
        self.created_at = created_at or NOW.isoformat()
        self.evidence_count = evidence
        self.cosine = cosine
        self.keyword = keyword
        self.metadata = {"created_at": self.created_at,
                         "evidence_count": evidence, **(meta or {})}


def _level(name, items):
    return DrillLevel(name, lambda q, ctx: list(items))


class TestTokenEstimate(unittest.TestCase):
    """token 估算：中文一字一个，英文四字一个。"""

    def test_cjk_counts_one_per_char(self):
        self.assertEqual(estimate_tokens("今天被批评"), 5)

    def test_ascii_counts_four_per_token(self):
        self.assertEqual(estimate_tokens("abcd"), 1)
        self.assertEqual(estimate_tokens("abcdefgh"), 2)

    def test_empty(self):
        self.assertEqual(estimate_tokens(""), 0)


class TestStopConditions(unittest.TestCase):
    """五个停止条件。"""

    def _run(self, levels, **kw):
        c = DrillController(**kw)
        return c.run("q", None, levels)

    def test_evidence_enough_stops_at_first_level(self):
        """L1 就给够三条独立证据 -> 不往下查。"""
        items = [_Item(f"事实{i}", created_at=(NOW - timedelta(days=i)).isoformat())
                 for i in range(3)]
        r = self._run([_level("L1 事实", items),
                       _level("L2 印象", [_Item("不该被查到")])])
        self.assertEqual(r.stop_reason, STOP_EVIDENCE)
        self.assertEqual(len(r.trace), 1, "不该下钻到第二层")
        self.assertNotIn("不该被查到", [i.text for i in r.items])

    def test_thin_first_level_drills_down(self):
        """L1 只有一条 -> 继续往下。"""
        items = [_Item("只有一条事实")]
        r = self._run([_level("L1 事实", items),
                       _level("L2 印象", [_Item("一条印象", evidence=3)])])
        self.assertEqual(len(r.trace), 2, "应该下钻到第二层")
        self.assertEqual(r.stop_reason, STOP_EVIDENCE)
        self.assertIn("一条印象", [i.text for i in r.items])

    def test_budget_stops(self):
        c = DrillController(budget_tokens=10)
        r = c.run("q", None, [_level("L1 事实",
                                     [_Item("很长很长很长很长很长的事实" * 3)])])
        self.assertEqual(r.stop_reason, STOP_BUDGET)

    def test_hard_limit_stops(self):
        c = DrillController(hard_limit=2, evidence_min=99)
        r = c.run("q", None, [_level("L1 事实",
                                     [_Item(f"f{i}") for i in range(5)])])
        self.assertEqual(r.stop_reason, STOP_LIMIT)
        self.assertLessEqual(len(r.items), 2)

    def test_span_stops(self):
        """已覆盖的时间跨度够长 -> 不用再往前挖。"""
        c = DrillController(max_span_days=30, evidence_min=99)
        r = c.run("q", None, [_level(
            "L1 事实",
            [_Item("老事实", created_at=(NOW - timedelta(days=200)).isoformat()),
             _Item("新事实", created_at=NOW.isoformat())])])
        self.assertEqual(r.stop_reason, STOP_SPAN)

    def test_low_gain_stops(self):
        """这一层的内容和已有内容重复 -> 增益不足 -> 停。"""
        c = DrillController(min_gain=0.5, evidence_min=99)
        r = c.run("q", None, [
            _level("L1 事实", [_Item("我们说好下周去看展")]),
            _level("L2 印象", [_Item("我们说好下周去看展")]),
        ])
        self.assertEqual(r.stop_reason, STOP_LOW_GAIN)
        self.assertLess(r.trace[-1].gain, 0.5)

    def test_empty_level_continues_drilling(self):
        """**空结果不是「增益不足」。**

        这是这个控制器最要命的错法：
            L1 没记、印象也没有（增益 = 0），
            但 L3 的原话里可能有。
            把空结果当成增益不足，会让下钻在最该继续的时候停下。
        """
        c = DrillController(min_gain=0.15, evidence_min=99)
        r = c.run("q", None, [
            _level("L1 事实", []),
            _level("L2 印象", []),
            _level("L3 情景", [_Item("当时说的原话")]),
        ])
        self.assertEqual(len(r.trace), 3, "空层不该让下钻停下")
        self.assertIn("当时说的原话", [i.text for i in r.items])

    def test_empty_layer_does_not_count_as_low_gain(self):
        c = DrillController(min_gain=0.15, evidence_min=99)
        r = c.run("q", None, [_level("L1 事实", []),
                               _level("L2 印象", [_Item("有内容")])])
        self.assertNotEqual(r.stop_reason, STOP_LOW_GAIN)

    def test_all_done_stops_at_last_level(self):
        r = self._run([_level("L1 事实", [_Item("只有一条")])])
        self.assertEqual(r.stop_reason, STOP_ALL_DONE)


class TestStopsWhenAnswered(unittest.TestCase):
    """「读到哪停：够回答就停」——设计稿写死的那条。

    v4.9 实测：L1 已经给出了确定答案，控制器却继续下钻到 L3，
    **把 60 token 的原文噪音塞进了上下文**。
    根因是「够回答」一直没被翻译成可算的量。
    """

    def test_strong_hit_in_first_level_stops(self):
        c = DrillController(strong_floor=0.52, evidence_min=99)
        r = c.run("q", None, [
            _level("L1 事实", [_Item("我们说好下周去看展", keyword=0.9)]),
            _level("L2 印象", [_Item("不该被查到", keyword=0.9)]),
        ])
        self.assertEqual(r.stop_reason, STOP_ANSWERED)
        self.assertEqual(len(r.trace), 1, "不该下钻")
        self.assertNotIn("不该被查到", [i.text for i in r.items])

    def test_weak_hit_continues(self):
        c = DrillController(strong_floor=0.52, evidence_min=99)
        r = c.run("q", None, [
            _level("L1 事实", [_Item("有点相关", keyword=0.3)]),
            _level("L2 印象", [_Item("印象", keyword=0.8)]),
        ])
        self.assertEqual(len(r.trace), 2, "弱命中不该停")

    def test_cosine_also_counts(self):
        c = DrillController(strong_floor=0.52, evidence_min=99)
        r = c.run("q", None, [
            _level("L1 事实", [_Item("语义上很像", cosine=0.8)]),
            _level("L2 印象", [_Item("不该被查到")]),
        ])
        self.assertEqual(r.stop_reason, STOP_ANSWERED)

    def test_saturated_level_stops(self):
        """本层给满了（返回条数 == top_k）-> 没必要再挖。"""
        c = DrillController(strong_floor=0.99, evidence_min=99)
        items = [_Item(f"f{i}") for i in range(3)]
        lvl = DrillLevel("L1 事实", lambda q, ctx: list(items), top_k=3)
        r = c.run("q", None, [lvl, _level("L2 印象", [_Item("不该被查到")])])
        self.assertEqual(r.stop_reason, STOP_SATURATED)
        self.assertEqual(len(r.trace), 1)


class TestGainIsComputed(unittest.TestCase):
    """增益是**算出来的**，不是模型说的。"""

    def test_new_content_has_high_gain(self):
        c = DrillController(min_gain=0.15, evidence_min=99)
        r = c.run("q", None, [
            _level("L1 事实", [_Item("我们说好下周去看展")]),
            _level("L2 印象", [_Item("她似乎不太喜欢被追问，问了就岔开话题")]),
        ])
        self.assertGreater(r.trace[-1].gain, 0.8)

    def test_duplicate_content_has_low_gain(self):
        c = DrillController(min_gain=0.15, evidence_min=99)
        r = c.run("q", None, [
            _level("L1 事实", [_Item("我们说好下周去看展")]),
            _level("L2 印象", [_Item("我们说好下周去看展")]),
        ])
        self.assertLess(r.trace[-1].gain, 0.2)

    def test_trace_is_kept(self):
        """每次下钻都要留痕。"""
        c = DrillController()
        r = c.run("q", None, [_level("L1 事实", [_Item("一条")])])
        self.assertTrue(r.trace)
        self.assertEqual(c.last_trace, r, "最近一次下钻要能被取到")
        self.assertIn("L1", r.summary())


class TestDrillInTool(unittest.TestCase):
    """工具层：走下钻，且情景层内容被标成原话。"""

    def test_episode_is_marked_as_quote(self):
        import shutil
        from tc.agent.tools import memory_tools
        from tc.memory.drill import DrillController
        from tc.memory.scope import make_context
        from tc.plugin.storage import FileStorage
        root = ROOT / ".tmp_tests" / f"drill-{id(self)}"
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        try:
            fs = FileStorage(root)
            fs.episodes.append_turn(
                "p_A", topic="生日",
                user_text="下周二是她的生日，我订了个蛋糕",
                assistant_text="听着挺上心的",
                now=NOW)
            tools = {t.name: t for t in memory_tools(
                fs, store=fs, drill=DrillController())}
            # 情景层在 p_A（私密）-> 未授权时**不进**工具输出（v4.9 闸门）
            out = tools["search_memory"].handler(
                {"query": "生日 蛋糕"}, make_context("chat", "A"))
            # 注意：查询词本身会出现在「没找到」那句话里，
            # 所以要查的是**原文的独特片段**，不是查询词。
            self.assertNotIn("下周二是她的生日", out,
                             "未授权的私密层不该给模型")
            # 授权后才进，而且必须标成原话
            out2 = tools["search_memory"].handler(
                {"query": "生日 蛋糕"},
                make_context("chat", "A", release=frozenset({"p_A"})))
            self.assertIn("原话", out2, "情景层必须标成原话")
            self.assertIn("蛋糕", out2)
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
