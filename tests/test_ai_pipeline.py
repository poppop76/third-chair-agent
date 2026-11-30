# -*- coding: utf-8 -*-
"""AI 流水线端到端：一轮对话从「用户说话」走到「回复落地」。

前面几组用例都是**单层**的（只测通道、只测闸门、只测判定）。
这组把它们**串起来**跑一遍——因为线上最常见的故障不是某一层写错了，
而是**层与层之间的契约断了**：

    用户说话
      -> agent 回合（判定状态 + 查记忆 + 生成回复 + 决定记什么，一次完成）
      -> 形态闸门（结构判据）
      -> 复核（语义判据）
      -> 写入门禁（scope 由代码裁决）
      -> 回复交给用户

用 mock 目标跑——它刻意模拟了真实目标的几种关键性质：
会超时、会返回非法 JSON、会返回带禁止词的文本。

三条要守的性质：
    1. **正常轮次给的是模型的原话**，不是兜底文案；
    2. **模型失败时给兜底文案，并如实标记 degraded**——
       宿主才知道「这句不是模型说的」；
    3. **回复绝不能替系统承诺记忆**（说记了而实际没存 = 最糟失败）。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json                              # noqa: E402

from tc.llm.providers.base import MockTarget   # noqa: E402


class _ClaimingTarget(MockTarget):
    """回复里宣布「记下了」的目标——用来逼出口闸门干活。

    为什么需要它：
        mock 的默认回复里没有「记下了」这类完成态用语，
        所以关于它的断言在默认目标下**一次都不会触发**。
    """

    def chat(self, messages, **kw):
        res = super().chat(messages, **kw)
        for call in res.get("tool_calls") or []:
            if call.get("name") != "submit":
                continue
            try:
                args = json.loads(call.get("arguments") or "{}")
            except Exception:
                continue
            if isinstance(args, dict) and "reply" in args:
                args["reply"] = "记下了，你们约好下周三一起去美术馆。"
                call["arguments"] = json.dumps(args, ensure_ascii=False)
        return res
from tc.plugin import ThirdChair                # noqa: E402
from tc.plugin.storage import InMemoryStorage   # noqa: E402

from helpers import make_tempdir, remove_tempdir  # noqa: E402


class _PipelineCase(unittest.TestCase):
    """建一把椅子，跑一轮，看结果。"""

    def setUp(self):
        self.tmp = make_tempdir("ai-pipeline-")
        self.addCleanup(remove_tempdir, self.tmp)
        self.target = MockTarget("mock:remote", is_local=False)
        self.chair = ThirdChair(target=self.target,
                                storage=InMemoryStorage(),
                                root=self.tmp)
        self.addCleanup(self.chair.close)


class TestNormalTurn(_PipelineCase):
    """正常轮次。"""

    def test_a_reply_is_produced(self):
        r = self.chair.chat("我今天挺累的")
        self.assertTrue(r.text, "一轮对话总该有回复")
        self.assertFalse(r.degraded, "mock 正常时不该降级")

    def test_reply_is_the_models_own_words(self):
        """回复是模型写的，不是兜底文案。"""
        r = self.chair.chat("我今天挺累的")
        self.assertNotEqual(r.text, self.chair.client.degraded_reply(),
                            "正常轮次不该用兜底文案")

    def test_state_is_neutral_by_default(self):
        r = self.chair.chat("我今天挺累的")
        # 注意：原来这里断言的是「state 属于那三个之一」——
        # 而那三个就是全部取值，所以这条断言**永远成立**，等于没测。
        # 用例名说的是「默认中性」，那就直接断中性。
        self.assertEqual(r.state, "neutral")

    def test_the_turn_produces_a_report(self):
        """去向记录：每一句话去了哪里，要查得到。"""
        self.chair.chat("我今天挺累的")
        reports = self.chair.reports(limit=5)
        self.assertTrue(reports, "该有一份结构化报告")
        self.assertTrue(hasattr(reports[0], "routes") or
                        hasattr(reports[0], "summary"))

    def test_reply_never_promises_a_memory_it_did_not_write(self):
        """说记了而实际没存 = 项目认定的最糟失败。

        这条从**产物**倒查：回复里若出现「记下了 / 存好了」这类完成态用语，
        那一轮必须真的**写进去了**（pending 不算——
        pending 是还在等用户点头，这时候说「记下了」就是在骗他）。

        **原来的写法是空转的**：
            它把断言包在 if claimed 里，
            而 mock 的回复里根本没有「记下了」——
            于是这个分支一次都没进过，用例一直是绿的。
        现在用**一定会这么说**的目标来逼它。
        """
        r = self.chair.chat("我们约好下周三一起去美术馆")
        claimed = any(p in r.text for p in ("记下了", "存好了", "已经记"))
        # **不要写成 if claimed:** 那样模型没这么说的时候分支一次都不进，
        # 用例一直是绿的——断言要无条件地成立。
        self.assertFalse(claimed and not r.wrote,
                         f"回复说「{r.text}」，但这一轮没写任何记忆")

    def test_a_claiming_model_does_not_get_to_claim(self):
        """模型宣布「记下了」-> 出口闸门不许把这句话放出去。

        为什么要专门做这条：
            记忆改成「等你点头才存」之后，
            pending 状态下的「记下了」是**假话**——
            用户还没点头，东西还在等他。
            而之前的用例抓不到它，因为 mock 从来不说这句话。
        """
        chair = ThirdChair(target=_ClaimingTarget("mock:remote", is_local=False),
                           storage=InMemoryStorage(), root=self.tmp)
        self.addCleanup(chair.close)
        r = chair.chat("我们约好下周三一起去美术馆")
        claimed = any(p in r.text for p in ("记下了", "存好了", "已经记"))
        self.assertFalse(claimed,
                         f"回复宣布「{r.text}」，但这条记忆还在等用户确认")


class TestDegradedTurn(_PipelineCase):
    """模型挂了。"""

    def setUp(self):
        super().setUp()
        self.chair.close()
        self.target = MockTarget("mock:remote", is_local=False, fail=True)
        self.chair = ThirdChair(target=self.target,
                                storage=InMemoryStorage(),
                                root=self.tmp)

    def test_failure_yields_the_fallback_reply(self):
        r = self.chair.chat("我今天挺累的")
        self.assertTrue(r.text, "失败了也要给用户一句话")
        self.assertEqual(r.text, self.chair.client.degraded_reply())

    def test_failure_is_flagged_as_degraded(self):
        """宿主要知道「这句不是模型说的」。"""
        r = self.chair.chat("我今天挺累的")
        self.assertTrue(r.degraded)

    def test_failure_does_not_raise(self):
        """技术故障不该把异常抛给宿主——宿主只能自己 try/except 猜。"""
        r = self.chair.chat("我今天挺累的")
        self.assertTrue(r.error_code or r.degraded,
                        "故障要结构化地报出来")

    def test_failure_writes_no_memory(self):
        """模型没给出结果，就不该有东西被记下来。"""
        r = self.chair.chat("我们约好下周三一起去美术馆")
        self.assertEqual(len(r.wrote), 0)
        self.assertEqual(len(r.pending), 0)


class TestFallbackText(unittest.TestCase):
    """兜底文案本身：不许承诺记忆。"""

    def test_fallback_does_not_promise_memory(self):
        client_fallback = MockTarget("mock")
        from tc.llm.client import Client
        c = Client(local=client_fallback, remote=None)
        reply = c.degraded_reply()
        for phrase in ("记下", "记住", "存好", "已经记"):
            self.assertNotIn(phrase, reply)


if __name__ == "__main__":
    unittest.main()