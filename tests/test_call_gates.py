# -*- coding: utf-8 -*-
"""调用闸门测试：预算与隐私必须在**每条**远端路径上生效。

实测出来的洞（修之前）：
    agent 循环直接调 target，绕过了 client——
    于是配置里写的「每天 N 次远程调用」从来没有人执行，
    隐私闸门（_assert_privacy）在主对话路径上也没生效。
    闸门收进 client._guard() 之后，这些用例就是它的护栏。
"""

from __future__ import annotations

import json
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from tc.agent.loop import AgentLoop, LoopBudget, ToolSpec  # noqa: E402
from tc.memory.scope import make_context  # noqa: E402
from tc.llm.budget import Budget  # noqa: E402
from tc.llm.client import Client, PrivacyViolation, TargetError  # noqa: E402
from tc.orchestrator import REPLY_SCHEMA  # noqa: E402

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase, make_tempdir, remove_tempdir  # noqa: E402


def _submit(args):
    return {"content": "", "usage": {}, "raw": {},
            "tool_calls": [{"id": "c1", "name": "submit",
                            "arguments": json.dumps(args, ensure_ascii=False)}]}


class _FakeTarget:
    """可控的假远端。"""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0
        self.name = "fake:remote"
        self.is_local = False
        self.supports_json_schema = False

    def chat(self, messages, *, schema=None, temperature=0.35, max_tokens=400,
             timeout_s=None, purpose="chat", tools=None, tool_choice=None):
        self.calls += 1
        if not self.script:
            return {"content": "", "usage": {}, "raw": {}, "tool_calls": []}
        return self.script.pop(0)


def _reply(text="嗯，听着就挺累的。今天是发生了什么吗？"):
    return _submit({"reply": text, "state": "neutral", "wants_continue": True,
                    "addressing_partner": False, "worth_remembering": False,
                    "memory_type": "", "memory_content": "",
                    "memory_promote": False, "used_hint": False,
                    "relay_text": ""})


class TestBudgetGate(unittest.TestCase):
    """预算闸门：每一轮都计数，超了就不许发出去。"""

    def setUp(self):
        self.tmp = make_tempdir()
        self.addCleanup(remove_tempdir, self.tmp)

    def _client(self, script, **budget_kw):
        tgt = _FakeTarget(script)
        budget = Budget(self.tmp / "budget.json", **budget_kw)
        client = Client(local=None, remote=tgt, budget=budget)
        return client, tgt, budget

    def test_agent_loop_counts_against_the_budget(self):
        client, tgt, budget = self._client([_reply()], daily_calls=10)
        loop = AgentLoop(client)
        res = loop.run([{"role": "user", "content": "我有点累"}],
                       submit_schema=REPLY_SCHEMA, text_field="reply",
                       budget=LoopBudget(max_turns=2, deadline_s=20))
        self.assertTrue(res.ok, res.stopped_because)
        today = client._today()
        st = budget.snapshot(today, today[:7])
        self.assertGreaterEqual(st.daily_calls, 1,
                                "agent 循环的调用没有被计入预算")

    def test_budget_exhaustion_blocks_the_call(self):
        client, tgt, budget = self._client([_reply()], daily_calls=0)
        loop = AgentLoop(client)
        res = loop.run([{"role": "user", "content": "我有点累"}],
                       submit_schema=REPLY_SCHEMA, text_field="reply",
                       budget=LoopBudget(max_turns=2, deadline_s=20))
        self.assertFalse(res.ok)
        self.assertIn("预算", res.stopped_because)
        self.assertEqual(tgt.calls, 0, "熔断之后不该再打远端")


class _FlakyTarget:
    """前 n 次调用失败（可重试 / 不可重试），之后正常。"""

    def __init__(self, fail_times=1, *, retryable=True, script=None):
        self.fail_times = fail_times
        self.retryable = retryable
        self.script = list(script or [])
        self.calls = 0
        self.seen_tools = []
        self.name = "fake:flaky"
        self.is_local = False
        self.supports_json_schema = False

    def chat(self, messages, *, schema=None, temperature=0.35, max_tokens=400,
             timeout_s=None, purpose="chat", tools=None, tool_choice=None):
        self.calls += 1
        names = [t["function"]["name"] for t in (tools or [])]
        self.seen_tools.append(names)
        if self.calls <= self.fail_times:
            from tc.llm.providers.base import TargetError
            raise TargetError("远端抖了一下", retryable=self.retryable)
        if self.script:
            return self.script.pop(0)
        return {"content": "", "usage": {}, "raw": {}, "tool_calls": []}


class TestCallRetry(unittest.TestCase):
    """网络抖了要重试；请求本身有问题就别白试。"""

    def _loop(self, tgt):
        loop = AgentLoop(None)
        loop.client = type("C", (), {"target_for": lambda self, p, c: tgt})()
        return loop

    def _run(self, loop, **kw):
        from tc.agent.loop import ToolSpec
        tools = [ToolSpec(name="search_memory", description="d",
                          parameters={"type": "object",
                                      "properties": {"query": {"type": "string"}},
                                      "required": ["query"]},
                          handler=lambda a, c: "结果")]
        return loop.run([{"role": "user", "content": "我有点累"}],
                        tools=tools,
                        submit_schema=REPLY_SCHEMA, text_field="reply",
                        budget=LoopBudget(max_turns=3, deadline_s=20), **kw)

    def test_retryable_failure_is_retried(self):
        tgt = _FlakyTarget(fail_times=1, retryable=True,
                           script=[_submit({"reply": "在的。", "state": "neutral",
                                             "wants_continue": True,
                                             "reply_closing": False,
                                             "addressing_partner": False,
                                             "worth_remembering": False,
                                             "memory_type": "", "memory_content": "",
                                             "memory_promote": False,
                                             "used_hint": False,
                                             "relay_text": ""})])
        loop = self._loop(tgt)
        res = self._run(loop)
        self.assertTrue(res.ok, res.stopped_because)
        self.assertEqual(tgt.calls, 2, "可重试的失败应该原样再试一次")

    def test_non_retryable_failure_is_not_retried(self):
        tgt = _FlakyTarget(fail_times=1, retryable=False)
        loop = self._loop(tgt)
        res = self._run(loop)
        self.assertFalse(res.ok)
        self.assertEqual(tgt.calls, 1, "不可重试的失败不该再试")

    def test_tool_turns_are_capped(self):
        """工具回合封顶之后，剩下的回合只能 submit——省往返。"""
        tool_call = {"content": "", "usage": {}, "raw": {},
                     "tool_calls": [{"id": "c1", "name": "search_memory",
                                     "arguments": json.dumps({"query": "x"})}]}
        tgt = _FlakyTarget(fail_times=0, script=[tool_call] * 6)
        loop = self._loop(tgt)
        res = self._run(loop)
        # 第 1 回合有工具；第 2 回合起只有 submit。
        self.assertEqual(sorted(tgt.seen_tools[0]), ["search_memory", "submit"])
        self.assertEqual(tgt.seen_tools[1], ["submit"])
        self.assertLessEqual(res.turns, 3)

    def test_empty_result_allows_one_more_lookup(self):
        """全是「没找到」-> 允许再查一轮（那叫迭代检索，不是打转）。"""
        tool_call = {"content": "", "usage": {}, "raw": {},
                     "tool_calls": [{"id": "c1", "name": "search_memory",
                                     "arguments": json.dumps({"query": "x"})}]}
        tgt = _FlakyTarget(fail_times=0, script=[tool_call] * 6)
        loop = self._loop(tgt)

        from tc.agent.loop import ToolSpec
        tools = [ToolSpec(name="search_memory", description="d",
                          parameters={"type": "object",
                                      "properties": {"query": {"type": "string"}},
                                      "required": ["query"]},
                          handler=lambda a, c: "@@status@@没有找到相关记忆。")]
        res = loop.run([{"role": "user", "content": "我有点累"}],
                       tools=tools, submit_schema=REPLY_SCHEMA,
                       text_field="reply",
                       budget=LoopBudget(max_turns=4, deadline_s=20))
        # 拿到的是「没找到」-> 第 2 回合仍然可以查。
        self.assertEqual(sorted(tgt.seen_tools[1]), ["search_memory", "submit"])


    def test_empty_tool_output_does_not_count_as_material(self):
        """工具返回空串 -> 不算「拿到材料」，还能再查一轮。

        空串是「这一趟白跑」，不是「查到了东西」。
        把它算成材料会让模型被立刻收口交卷——
        而它其实一个字都没拿到。
        """
        tool_call = {"content": "", "usage": {}, "raw": {},
                     "tool_calls": [{"id": "c1", "name": "search_memory",
                                     "arguments": json.dumps({"query": "x"})}]}
        tgt = _FlakyTarget(fail_times=0, script=[tool_call] * 6)
        loop = self._loop(tgt)

        from tc.agent.loop import ToolSpec
        tools = [ToolSpec(name="search_memory", description="d",
                          parameters={"type": "object",
                                      "properties": {"query": {"type": "string"}},
                                      "required": ["query"]},
                          handler=lambda a, c: "")]
        loop.run([{"role": "user", "content": "我有点累"}],
                 tools=tools, submit_schema=REPLY_SCHEMA,
                 text_field="reply",
                 budget=LoopBudget(max_turns=4, deadline_s=20))
        self.assertEqual(sorted(tgt.seen_tools[1]), ["search_memory", "submit"])


class TestCancel(unittest.TestCase):
    """用户中途又发话 -> 立刻中止这一轮（不走兜底文案）。"""

    def test_should_stop_aborts_the_turn(self):
        from tc.agent.loop import ToolSpec
        tool_call = {"content": "", "usage": {}, "raw": {},
                     "tool_calls": [{"id": "c1", "name": "search_memory",
                                     "arguments": json.dumps({"query": "x"})}]}
        tgt = _FlakyTarget(fail_times=0, script=[tool_call] * 4)
        loop = AgentLoop(None)
        loop.client = type("C", (), {"target_for": lambda self, p, c: tgt})()
        tools = [ToolSpec(name="search_memory", description="d",
                          parameters={"type": "object",
                                      "properties": {"query": {"type": "string"}},
                                      "required": ["query"]},
                          handler=lambda a, c: "结果")]
        res = loop.run([{"role": "user", "content": "我有点累"}],
                       tools=tools, submit_schema=REPLY_SCHEMA,
                       text_field="reply",
                       budget=LoopBudget(max_turns=4, deadline_s=20),
                       should_stop=lambda: True)
        self.assertTrue(res.cancelled)
        self.assertEqual(res.stopped_because, "已取消")
        self.assertEqual(tgt.calls, 0, "一开始就停，不该发任何请求")

    def test_cancel_is_not_a_failure(self):
        """取消不是失败：不该有兜底文案，也不该把 ok 置成 False。"""
        from tc.orchestrator import Orchestrator, classify_error
        code, detail = classify_error("已取消")
        self.assertEqual(code, "", "取消不是技术故障")


class TestErrorClassification(unittest.TestCase):
    """技术故障要能被宿主层单独报出来。"""

    def test_technical_failures_are_classified(self):
        from tc.orchestrator import classify_error
        cases = [
            ("调用失败: 连不上", "provider"),
            ("预算熔断：日调用上限 300 已达", "budget"),
            ("私密上下文禁止发往远端", "privacy"),
            ("输出被截断（max_tokens 不足）", "truncated"),
            ("回复未通过形态检查（……）", "quality"),
        ]
        for reason, want in cases:
            code, detail = classify_error(reason)
            self.assertEqual(code, want, reason)
            self.assertTrue(detail, reason)

    def test_conversation_state_is_not_a_technical_failure(self):
        from tc.orchestrator import classify_error
        self.assertEqual(classify_error("已提交"), ("", ""))
        self.assertEqual(classify_error("模型以散文作答（按正文采用）"), ("", ""))


class TestPrivacyGate(unittest.TestCase):
    """隐私闸门：没授权的私密层不许出网，授权了就放行。"""

    def test_own_private_injection_may_reach_the_remote(self):
        """己方私密层被注入时，回合照常走远端（v4.22 改）。"""
        tgt = _FakeTarget([_reply()])
        client = Client(local=None, remote=tgt)
        loop = AgentLoop(client)
        ctx = make_context("private", "A")
        ctx.injection.note("p_A", 1)
        res = loop.run([{"role": "user", "content": "我有点累"}],
                       ctx=ctx, submit_schema=REPLY_SCHEMA, text_field="reply",
                       budget=LoopBudget(max_turns=2, deadline_s=20))
        self.assertTrue(res.ok, res.stopped_because)
        self.assertEqual(tgt.calls, 1)

    def test_authorized_private_injection_is_allowed(self):
        tgt = _FakeTarget([_reply()])
        client = Client(local=None, remote=tgt)
        loop = AgentLoop(client)
        ctx = make_context("private", "A", release=frozenset({"p_A"}))
        ctx.injection.note("p_A", 1)
        res = loop.run([{"role": "user", "content": "我有点累"}],
                       ctx=ctx, submit_schema=REPLY_SCHEMA, text_field="reply",
                       budget=LoopBudget(max_turns=2, deadline_s=20))
        self.assertTrue(res.ok, res.stopped_because)


class _SlowDecider:
    """慢到超时的记忆提取器。"""

    def __init__(self, seconds=5.0):
        self.seconds = seconds

    def decide(self, message, *, ctx=None, history=None):
        time.sleep(self.seconds)
        return None


class TestExtractTimeout(TempAppCase):
    """提取超时：慢的那一次不许拖住整轮。"""

    def test_slow_extraction_does_not_block_the_turn(self):
        """回复已经好了，就不该为了慢的记忆提取让用户干等。"""
        app = self.app
        app.orchestrator.decider = _SlowDecider(seconds=5.0)
        app.orchestrator.fact_timeout_s = 0.5
        t0 = time.perf_counter()
        reply = app.orchestrator.handle("我今天有点累", app.context())
        el = time.perf_counter() - t0
        self.assertTrue(reply.text)
        self.assertLess(el, 3.0, f"整轮等了 {el:.1f}s，不该被提取器拖住")


def _call(name, args):
    """造一个工具调用。"""
    return {"content": "", "usage": {}, "raw": {},
            "tool_calls": [{"id": "c1", "name": name,
                            "arguments": json.dumps(args, ensure_ascii=False)}]}


class TestDuplicateSearch(unittest.TestCase):
    """反打转：同一件事不许反复查。"""

    def _run(self, script, handler_calls):
        class _T:
            name = "fake"
            is_local = True
            supports_json_schema = False

            def chat(self, messages, *, schema=None, temperature=0.35,
                     max_tokens=400, timeout_s=None, purpose="chat",
                     tools=None, tool_choice=None):
                return script.pop(0) if script else {
                    "content": "", "usage": {}, "raw": {}, "tool_calls": []}

        tgt = _T()
        loop = AgentLoop(None)
        loop.client = type("C", (), {"target_for": lambda self, p, c: tgt})()
        tools = [ToolSpec(name="search_memory", description="d",
                          parameters={"type": "object",
                                      "properties": {"query": {"type": "string"}},
                                      "required": ["query"]},
                          handler=handler_calls)]
        return loop.run([{"role": "user", "content": "他之前跟我说过什么"}],
                        tools=tools, submit_schema=REPLY_SCHEMA,
                        text_field="reply",
                        budget=LoopBudget(max_turns=4, max_tool_calls=6,
                                          deadline_s=20))

    def test_identical_query_is_refused(self):
        ran = []

        def handler(args, ctx):
            ran.append(args)
            return "@@status@@没有找到。"

        res = self._run([_call("search_memory", {"query": "他说过什么"}),
                         _call("search_memory", {"query": "他说过什么"})],
                        handler)
        self.assertEqual(len(ran), 1, "同样的查询不该跑第二次")
        self.assertEqual(len(res.skipped_tool_calls), 1)

    def test_narrower_query_is_refused(self):
        """「他」是「他说过什么」的子串 -> 同一件事查得更窄。"""
        ran = []

        def handler(args, ctx):
            ran.append(args)
            return "@@status@@没有找到。"

        res = self._run([_call("search_memory", {"query": "他说过什么"}),
                         _call("search_memory", {"query": "他"})],
                        handler)
        self.assertEqual(len(ran), 1, "换个更短的词不算换了一件事")
        self.assertEqual(len(res.skipped_tool_calls), 1)

    def test_different_query_is_allowed(self):
        """互不包含 -> 是另一件事，放行。"""
        ran = []

        def handler(args, ctx):
            ran.append(args)
            return "@@status@@没有找到。"

        res = self._run([_call("search_memory", {"query": "他说过什么"}),
                         _call("search_memory", {"query": "我们 之前"})],
                        handler)
        self.assertEqual(len(ran), 2, "不同的事要能各查一次")
        self.assertEqual(res.skipped_tool_calls, [])


if __name__ == "__main__":
    unittest.main()


if __name__ == "__main__":
    unittest.main()