# -*- coding: utf-8 -*-
"""转达改写（RelayWriter）：把私下说的话变成对方能接住的一句话。

这个模块此前**没有直接测试**——已有的用例测的是
「转达泄漏率」（carry.py）与「转达审稿」（critic.critique_relay），
中间这一步「模型到底怎么改写的」是空白的。

改写有四条规矩（写在 RELAY_SYSTEM 里，这里逐条钉住）：
    1. 不照抄原话；
    2. 不指明是谁说的；
    3. 不评判对方、不替对方表态；
    4. 说成对方看了知道该做什么的样子。

第 1、2 条最要紧：
    照抄 = 私密原话被送到对方眼前，整个承诺就破了；
    指明来源 = 「隐蔽」失效，对方会觉得被监视。

还有一条**兜底**规矩：
    实在改不出来就交空字符串——留空是安全的选择，照抄原话不是。
    所以「空结果」必须是一个**被承认的失败**，不是异常。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tc.agent.channel import ChannelResult                # noqa: E402
from tc.agent.relay import RELAY_SYSTEM, RelayWriter       # noqa: E402
from tc.llm.client import Client, PrivacyViolation         # noqa: E402
from tc.llm.providers.base import MockTarget, TargetError  # noqa: E402
from tc.memory.scope import make_context, with_injected     # noqa: E402


class _FakeTarget:
    """按剧本应答的假目标。"""

    name = "fake"
    is_local = True
    supports_json_schema = False

    def __init__(self, *, payload=None, text="", fail=False):
        self.payload = payload
        self.text = text
        self.fail = fail
        self.calls: list[dict] = []

    def chat(self, messages, *, schema=None, temperature=0.35, max_tokens=400,
             timeout_s=None, purpose="chat", tools=None, tool_choice=None):
        self.calls.append({"messages": list(messages), "purpose": purpose})
        if self.fail:
            raise TargetError("fake: 故意失败")
        if tools:
            if self.payload is None:
                return {"content": "", "usage": {}, "tool_calls": []}
            return {"content": "", "usage": {},
                    "tool_calls": [{"id": "c1", "name": "submit",
                                    "arguments": json.dumps(self.payload,
                                                            ensure_ascii=False)}]}
        return {"content": self.text, "usage": {}}


class _FakeClient:
    def __init__(self, target):
        self.target = target

    def target_for(self, purpose, ctx=None):
        return self.target


class TestRelayWriterBasics(unittest.TestCase):
    """基本行为：成功、空输入、空结果、失败。"""

    def test_successful_rewrite_returns_the_text(self):
        tgt = _FakeTarget(payload={"relay": "最近有点想跟你说说话。"})
        w = RelayWriter(_FakeClient(tgt))
        res = w.write("他最近总不回消息，我有点难过，但又不好意思说。")
        self.assertTrue(res.ok, res.reason)
        self.assertEqual(res.text, "最近有点想跟你说说话。")

    def test_empty_input_is_rejected_without_a_call(self):
        tgt = _FakeTarget(payload={"relay": "随便"})
        w = RelayWriter(_FakeClient(tgt))
        res = w.write("")
        self.assertFalse(res.ok)
        self.assertIn("原话为空", res.reason)
        self.assertEqual(len(tgt.calls), 0, "空原话不该白发一次请求")

    def test_whitespace_only_input_is_rejected(self):
        tgt = _FakeTarget(payload={"relay": "随便"})
        w = RelayWriter(_FakeClient(tgt))
        self.assertFalse(w.write("   \n\t ").ok)

    def test_empty_rewrite_is_an_acknowledged_failure(self):
        """模型交白卷时，**留空是安全的选择**。

        所以这不是异常，是一个如实的失败——上层据此拒收这条转达，
        而不是把原话直接送出去。

        注意失败原因因通路而异：
            工具通路里，空串会被 schema 清洗层丢掉（空串不可用），
            于是报「提交内容不符合 schema」；
            文本通路上，报「输出无法解析为结构化结果」。
        两条路的**安全性质**是一样的：失败、无内容、不抛异常。
        所以这条用例断言性质，不断言文案。
        """
        tgt = _FakeTarget(payload={"relay": ""})
        w = RelayWriter(_FakeClient(tgt))
        res = w.write("他最近总不回消息")
        self.assertFalse(res.ok)
        self.assertEqual(res.text, "", "空结果不该带出任何内容")
        self.assertTrue(res.reason, "失败也要说清楚为什么")

    def test_missing_relay_field_is_an_acknowledged_failure(self):
        """通道说「提交成功」但字段没有内容——也当成失败。

        这条覆盖的是 RelayWriter 自己那层判断：
        通道返回 ok=True 但 relay 为空时，writer 要自己认出「没拿到」。
        """
        class _BlankChannel:
            def submit(self, messages, **kw):
                return ChannelResult(data={}, ok=True)

        w = RelayWriter(_FakeClient(_FakeTarget()), channel=_BlankChannel())
        res = w.write("他最近总不回消息")
        self.assertFalse(res.ok)
        self.assertIn("没有给出可送达的版本", res.reason)
        self.assertEqual(res.text, "")

    def test_transport_failure_is_reported_not_raised(self):
        tgt = _FakeTarget(fail=True)
        w = RelayWriter(_FakeClient(tgt))
        res = w.write("他最近总不回消息")
        self.assertFalse(res.ok)
        self.assertTrue(res.reason, "失败也要说清楚为什么")

    def test_no_reply_yields_no_text(self):
        """失败时绝不能把原话当「改写结果」返回。"""
        tgt = _FakeTarget(fail=True)
        w = RelayWriter(_FakeClient(tgt))
        res = w.write("他最近总不回消息")
        self.assertEqual(res.text, "", "失败时不能把任何内容带出去")

    def test_relay_is_sent_through_the_channel(self):
        """改写是一次**结构化调用**，走通道拿类型正确的字段。"""
        tgt = _FakeTarget(payload={"relay": "最近有点想跟你说说话。"})
        w = RelayWriter(_FakeClient(tgt))
        w.write("他最近总不回消息")
        self.assertTrue(tgt.calls)
        body = "\n".join(str(m.get("content", "")) for m in tgt.calls[-1]["messages"])
        self.assertIn("他最近总不回消息", body, "原话要交给模型改写")


class TestRelayPrompt(unittest.TestCase):
    """提示词本身：四条规矩与兜底规矩都要在。"""

    def test_prompt_forbids_copying_the_original(self):
        self.assertIn("不照抄原话", RELAY_SYSTEM)

    def test_prompt_forbids_naming_the_source(self):
        self.assertIn("不指明是谁说的", RELAY_SYSTEM)

    def test_prompt_forbids_judging_the_partner(self):
        self.assertIn("不评判对方", RELAY_SYSTEM)

    def test_prompt_requires_an_actionable_invitation(self):
        self.assertIn("接住", RELAY_SYSTEM)

    def test_prompt_limits_the_length(self):
        self.assertIn("30", RELAY_SYSTEM)

    def test_prompt_makes_emptiness_the_safe_default(self):
        """改不出来就交空——留空安全，照抄不安全。"""
        self.assertIn("空字符串", RELAY_SYSTEM)

    def test_prompt_does_not_ask_for_a_transcription(self):
        self.assertNotIn("逐字", RELAY_SYSTEM)


class TestRelayPrivacy(unittest.TestCase):
    """私密原话不许出网。"""

    def test_own_private_context_reaches_the_remote(self):
        """转达改写走远端时，己方私密层照常可见（v4.22 改）。

        转达这件事本身已经是「用户点头让对方知道」，
        它用的就是用户自己那层内容。
        """
        remote = _FakeTarget(payload={"relay": "最近有点想跟你说说话。"})
        remote.is_local = False
        remote.name = "fake-remote"
        client = Client(local=MockTarget("mock:local", is_local=True),
                        remote=remote)
        w = RelayWriter(client)
        ctx = with_injected(make_context("chat", "A"), ["p_A"])
        res = w.write("他最近总不回消息", ctx=ctx)
        self.assertTrue(res.ok, res.reason)
        self.assertGreaterEqual(len(remote.calls), 1,
                                "改写请求应该发出去了")

    def test_authorized_private_may_be_rewritten_remotely(self):
        remote = _FakeTarget(payload={"relay": "最近有点想跟你说说话。"})
        remote.is_local = False
        client = Client(local=MockTarget("mock:local", is_local=True),
                        remote=remote)
        w = RelayWriter(client)
        ctx = make_context("chat", "A", release=frozenset({"p_A"}))
        with_injected(ctx, ["p_A"])
        res = w.write("他最近总不回消息", ctx=ctx)
        self.assertTrue(res.ok, res.reason)


if __name__ == "__main__":
    unittest.main()