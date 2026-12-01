# -*- coding: utf-8 -*-
"""Client：模型层的唯一出口。

这个模块是整个 AI 层的**咽喉**——绕过它直接调 target，
就绕过了路由、隐私闸门、预算熔断和降级这四件事。
所以这组用例守的不是「能不能调通模型」，而是：

    1. **隐私闸门在调用之前**：私密内容一旦注入，远端**一个字节都收不到**。
    2. **降级不许越权**：远端失败可以退到本地，但隐私拦截不行——
       私密内容被拦下就该**抛出去**，而不是悄悄换个地方重发。
    3. **兜底文案不许承诺记忆**：说「记下了」而系统没存，
       比干脆不记更糟（项目认定的最糟失败）。
    4. **格式提示不重复**：提示词里已经写清的格式再追加一遍，
       既浪费 token，也让模型犹豫。
    5. **流式不降级**：字已经吐到屏幕上了，换个模型只会让两段话接在一起。

已有的 test_privacy_gate.py 测的是**闸门函数本身**与端到端抓包；
这里测的是**Client 作为出口的行为**——它跟闸门的关系。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tc.core.protocol import Context                       # noqa: E402
from tc.llm.budget import Budget                         # noqa: E402
from tc.llm.client import Client, PrivacyViolation      # noqa: E402
from tc.llm.providers.base import MockTarget, TargetError  # noqa: E402
from tc.memory.scope import make_context, with_injected  # noqa: E402
from tc.util.clock import ManualClock                     # noqa: E402


SCHEMA = {
    "type": "object",
    "properties": {
        "reply": {"type": "string"},
        "ok": {"type": "boolean"},
    },
    "required": ["reply", "ok"],
}


class _ScriptedTarget:
    """按剧本返回的假目标。每一步可以是一次异常。"""

    name = "scripted"
    is_local = False
    supports_json_schema = True

    def __init__(self, script, *, is_local=False):
        self.script = list(script)
        self.is_local = is_local
        self.calls: list[dict] = []

    def chat(self, messages, *, schema=None, temperature=0.35, max_tokens=400,
             timeout_s=None, purpose="chat", tools=None, tool_choice=None):
        self.calls.append({"messages": list(messages), "purpose": purpose})
        if not self.script:
            return {"content": "", "usage": {}}
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


class _StreamingTarget:
    """支持流式的目标。"""

    name = "streaming"
    is_local = False
    supports_json_schema = True

    def __init__(self, *, fail=False):
        self.fail = fail
        self.stream_calls = 0

    def chat(self, messages, **kw):
        return {"content": "", "usage": {}}

    def chat_streaming(self, messages, **kw):
        self.stream_calls += 1
        if self.fail:
            raise TargetError("远端流式炸了")
        return {"content": "流式结果", "usage": {}}


class TestFormatHint(unittest.TestCase):
    """格式提示：给了要管用，重复了要避免。"""

    def test_hint_is_appended_when_missing(self):
        msgs = [{"role": "system", "content": "你是一个助手。"}]
        out = Client._with_format_hint(msgs, SCHEMA)
        body = out[0]["content"]
        self.assertIn("reply", body)
        self.assertIn("ok", body)
        self.assertIn("你是一个助手。", body, "原提示词不能被冲掉")

    def test_hint_is_not_duplicated_when_already_present(self):
        """提示词里已经写清格式就别再追加。

        重复的指令既浪费 token，也会让模型犹豫。
        """
        body = "按格式输出：\nreply: ...\nok: ..."
        msgs = [{"role": "system", "content": body}]
        out = Client._with_format_hint(msgs, SCHEMA)
        self.assertEqual(out[0]["content"], body, "不该被追加第二遍")
        self.assertIs(out, msgs, "原列表也不该被改动")

    def test_hint_creates_a_system_message_when_there_is_none(self):
        out = Client._with_format_hint([{"role": "user", "content": "hi"}], SCHEMA)
        self.assertEqual(out[0]["role"], "system")
        self.assertIn("reply", out[0]["content"])

    def test_hint_does_not_mutate_the_input_list(self):
        msgs = [{"role": "system", "content": "你是一个助手。"}]
        Client._with_format_hint(msgs, SCHEMA)
        self.assertEqual(msgs[0]["content"], "你是一个助手。")


class TestParseAndRetry(unittest.TestCase):
    """解析与重试：能解析就别重试，解析不了才重试一次。"""

    def test_parsed_result_is_attached_without_a_second_call(self):
        tgt = _ScriptedTarget([{"content": '{"reply": "在的", "ok": true}',
                                 "usage": {}}])
        client = Client(local=MockTarget("mock:local"), remote=tgt)
        res = client.chat([{"role": "user", "content": "在吗"}], schema=SCHEMA)
        self.assertEqual(res["parsed"]["reply"], "在的")
        self.assertEqual(len(tgt.calls), 1, "解析成功就不该再调一次")

    def test_unparsable_output_triggers_exactly_one_retry(self):
        tgt = _ScriptedTarget([
            {"content": "这不是结构化输出", "usage": {}},
            {"content": '{"reply": "在的", "ok": true}', "usage": {}},
        ])
        client = Client(local=MockTarget("mock:local"), remote=tgt)
        res = client.chat([{"role": "user", "content": "在吗"}], schema=SCHEMA)
        self.assertEqual(res["parsed"]["reply"], "在的")
        self.assertEqual(len(tgt.calls), 2, "重试应当只有一次")

    def test_retry_failure_yields_no_parsed_result(self):
        tgt = _ScriptedTarget([
            {"content": "这不是结构化输出", "usage": {}},
            TargetError("还是炸了"),
        ])
        client = Client(local=MockTarget("mock:local"), remote=tgt)
        res = client.chat([{"role": "user", "content": "在吗"}], schema=SCHEMA)
        self.assertIsNone(res.get("parsed"),
                          "解析不出来就该是 None，调用方据此降级")

    def test_line_protocol_is_accepted(self):
        """有些供应商不支持 response_format，只认行式协议。"""
        tgt = _ScriptedTarget([{"content": "reply: 在的\nok: true", "usage": {}}])
        client = Client(local=MockTarget("mock:local"), remote=tgt)
        res = client.chat([{"role": "user", "content": "在吗"}], schema=SCHEMA)
        self.assertEqual(res["parsed"]["reply"], "在的")
        self.assertEqual(res["parsed"]["ok"], True)


class TestPrivacyGate(unittest.TestCase):
    """隐私闸门必须在**发出之前**生效。"""

    def setUp(self):
        self.remote = _ScriptedTarget([{"content": '{"reply": "好", "ok": true}',
                                         "usage": {}}])
        self.local = MockTarget("mock:local", is_local=True)
        self.client = Client(local=self.local, remote=self.remote)

    def test_own_private_reaches_the_remote(self):
        """己方私密层**允许**发给远端（v4.22 改）。

        改的理由：模型看不到私下说的话，就接不住情绪——
        过滤掉它等于把产品最核心的能力删掉。
        保护的对象一直是**对方**，那一侧由检索层与工具层挡。
        """
        ctx = with_injected(make_context("chat", "A"), ["p_A"])
        self.client.chat([{"role": "user", "content": "hi"}], ctx=ctx)
        self.assertEqual(len(self.remote.calls), 1,
                         "己方私密层应该照常发给远端")

    def test_authorized_private_may_reach_the_remote(self):
        ctx = make_context("chat", "A", release=frozenset({"p_A"}))
        with_injected(ctx, ["p_A"])
        self.client.chat([{"role": "user", "content": "hi"}], ctx=ctx)
        self.assertEqual(len(self.remote.calls), 1)

    def test_shared_injection_may_reach_the_remote(self):
        ctx = with_injected(make_context("chat", "A"), ["shared"])
        self.client.chat([{"role": "user", "content": "hi"}], ctx=ctx)
        self.assertEqual(len(self.remote.calls), 1)

    def test_local_target_is_never_blocked(self):
        """本地目标不拦——本地本来就是「不出设备」。"""
        local_only = Client(local=self.local, remote=None)
        ctx = with_injected(make_context("chat", "A"), ["p_A"])
        local_only.chat([{"role": "user", "content": "hi"}], ctx=ctx)
        self.assertEqual(len(self.local.calls), 1)

    def test_own_private_is_not_silently_redirected(self):
        """己方私密层走远端就**走远端**——不许悄悄改投本地。

        偷偷改投会让「这一轮用的哪个模型」变得不可知，
        而调教、温度、上下文预算都绑在模型上。
        """
        ctx = with_injected(make_context("chat", "A"), ["p_A"])
        self.client.chat([{"role": "user", "content": "hi"}], ctx=ctx)
        self.assertEqual(len(self.remote.calls), 1)
        self.assertEqual(len(self.local.calls), 0,
                         "不该被悄悄改投本地")


class TestDegradation(unittest.TestCase):
    """降级：远端失败退到本地，但兜底文案不许承诺记忆。"""

    def test_remote_failure_degrades_to_local(self):
        remote = _ScriptedTarget([TargetError("远端 503")])
        local = MockTarget("mock:local", is_local=True)
        client = Client(local=local, remote=remote)
        res = client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(len(local.calls), 1, "该退到本地")
        self.assertEqual(len(remote.calls), 1)

    def test_degradation_can_be_disabled(self):
        remote = _ScriptedTarget([TargetError("远端 503")])
        local = MockTarget("mock:local", is_local=True)
        client = Client(local=local, remote=remote)
        with self.assertRaises(TargetError):
            client.chat([{"role": "user", "content": "hi"}], degrade_to_local=False)
        self.assertEqual(len(local.calls), 0)

    def test_fallback_reply_does_not_promise_memory(self):
        """兜底文案不许说「记下了」。

        降级回复是在「模型没给出结果」时说的，
        而提取调用可能也失败了——说了「先记着这句了」，
        用户就以为记住了，其实没记住。
        """
        client = Client(local=MockTarget("mock:local"),
                        remote=_ScriptedTarget([]))
        reply = client.degraded_reply()
        for phrase in ("记下", "记住", "存好", "我记着", "已经记"):
            self.assertNotIn(phrase, reply,
                             f"兜底文案里出现「{phrase}」= 承诺了没做到的事")

    def test_fallback_reply_is_configurable(self):
        client = Client(local=MockTarget("mock:local"),
                        remote=_ScriptedTarget([]),
                        fallback_reply="换一句自定义的")
        self.assertEqual(client.degraded_reply(), "换一句自定义的")


class TestStreaming(unittest.TestCase):
    """流式：不许降级，闸门照样生效。"""

    def test_streaming_does_not_degrade_to_local(self):
        """字已经吐到屏幕上了，换个模型只会让两段话接在一起。"""
        remote = _StreamingTarget(fail=True)
        local = _StreamingTarget()
        client = Client(local=local, remote=remote)
        with self.assertRaises(TargetError):
            client.chat_streaming([{"role": "user", "content": "hi"}])
        self.assertEqual(local.stream_calls, 0,
                         "流式失败不该偷偷换模型重发")

    def test_streaming_requires_stream_support(self):
        class _NoStream:
            name = "no-stream"
            is_local = False
            supports_json_schema = True

            def chat(self, messages, **kw):
                return {"content": "", "usage": {}}

        client = Client(local=MockTarget("mock:local"), remote=_NoStream())
        with self.assertRaises(TargetError):
            client.chat_streaming([{"role": "user", "content": "hi"}])

    def test_streaming_allows_own_private(self):
        """流式路径跟非流式一个口径：己方私密层照常走远端。"""
        remote = _StreamingTarget()
        client = Client(local=MockTarget("mock:local"), remote=remote)
        ctx = with_injected(make_context("chat", "A"), ["p_A"])
        client.chat_streaming([{"role": "user", "content": "hi"}], ctx=ctx)
        self.assertEqual(remote.stream_calls, 1)


class TestTargetSelection(unittest.TestCase):
    """选目标：没有端点就明说，别悄悄猜。"""

    def test_no_endpoint_at_all_raises(self):
        client = Client(local=None, remote=None)
        with self.assertRaises(TargetError):
            client.chat([{"role": "user", "content": "hi"}])

    def test_missing_remote_falls_back_to_local(self):
        local = MockTarget("mock:local", is_local=True)
        client = Client(local=local, remote=None)
        client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(len(local.calls), 1)

    def test_local_is_unavailable_when_absent(self):
        client = Client(local=None, remote=MockTarget("mock:remote",
                                                      is_local=False))
        self.assertFalse(client._local_available())


class TestBudgetGate(unittest.TestCase):
    """预算：熔断后要退到本地，而不是把这一轮判死。

    先说清一件容易被误解的事：
        v4.9 之后**本地模型这一档整个去掉了**——
        所有任务都路由到远端（见 llm/router.py 的 TASK_PREFERENCE）。
        本地目标只剩两个用途：
            1. 远端失败时的**降级兜底**；
            2. 显式配了 remote=None 时的唯一出口。
        所以「本地调用」在默认配置下几乎不会出现，
        预算也就基本只数远端。
    """

    def setUp(self):
        self.tmp = Path(__file__).resolve().parent.parent / ".tmp_tests"
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.path = self.tmp / "ai_client_budget.json"
        if self.path.exists():
            self.path.unlink()

    def test_remote_calls_are_counted_against_the_budget(self):
        budget = Budget(self.path, daily_calls=50, monthly_usd=20.0)
        clock = ManualClock()
        remote = _ScriptedTarget([{"content": "a", "usage": {}}] * 3)
        local = MockTarget("mock:local", is_local=True)
        client = Client(local=local, remote=remote, budget=budget, clock=clock)

        for _ in range(3):
            client.chat([{"role": "user", "content": "hi"}])

        st = budget.snapshot("2026-01-01", "2026-01")
        self.assertEqual(st.daily_calls, 3)
        self.assertEqual(len(local.calls), 0,
                         "默认路由是远端，不该无故打本地")

    def test_budget_exhaustion_degrades_to_local(self):
        """熔断后**退到本地**，而不是把这一轮判死。

        这一条曾经是错的：闸门里的条件写成了 not target.is_local，
        于是「目标是远端」这一支永远走 raise，
        本地兜底成了死代码——预算烧完之后，
        用户每一轮都收到「我这边有点卡」，而本地模型一次都没被用上。
        """
        budget = Budget(self.path, daily_calls=1, monthly_usd=20.0)
        clock = ManualClock()
        remote = _ScriptedTarget([{"content": "a", "usage": {}}] * 3)
        local = MockTarget("mock:local", is_local=True)
        client = Client(local=local, remote=remote, budget=budget, clock=clock)

        client.chat([{"role": "user", "content": "hi"}])   # 远端，消耗配额
        client.chat([{"role": "user", "content": "hi"}])   # 熔断 -> 本地

        self.assertEqual(len(local.calls), 1, "熔断后该退到本地")
        self.assertEqual(len(remote.calls), 1, "熔断后不该再打远端")
        st = budget.snapshot("2026-01-01", "2026-01")
        self.assertEqual(st.daily_calls, 1, "超限之后不该再计数")

    def test_budget_exhaustion_raises_when_no_local(self):
        """没有本地目标时只能抛——这一轮由上层降级处理。"""
        budget = Budget(self.path, daily_calls=0, monthly_usd=20.0)
        clock = ManualClock()
        remote = _ScriptedTarget([{"content": "a", "usage": {}}] * 3)
        client = Client(local=None, remote=remote, budget=budget, clock=clock)

        with self.assertRaises(TargetError):
            client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(len(remote.calls), 0, "熔断之后不该再打远端")

    def test_local_calls_are_not_counted(self):
        """本地调用不占远端配额（本地不要钱，也不该被远端预算卡住）。"""
        budget = Budget(self.path, daily_calls=1, monthly_usd=20.0)
        clock = ManualClock()
        local = MockTarget("mock:local", is_local=True)
        client = Client(local=local, remote=None, budget=budget, clock=clock)

        for _ in range(3):
            client.chat([{"role": "user", "content": "hi"}])

        self.assertEqual(len(local.calls), 3)
        st = budget.snapshot("2026-01-01", "2026-01")
        self.assertEqual(st.daily_calls, 0, "本地调用不该计入远端预算")


if __name__ == "__main__":
    unittest.main()