# -*- coding: utf-8 -*-
"""复核层（FormVerifier）：这段话是说给用户听的，还是模型脑子里的东西？

这个模块此前**一条测试都没有**——而它站在「闸门 + 复核」这条链路的
最后一环上：

    生成 -> 形态闸门（结构判据）-> 复核（语义判据）-> 交给用户

闸门（guard.py）只做结构判据，抓得住「协议自指」「思维链残留」这类硬伤，
抓不住「一句写得很像人话、其实是在给自己写备注」的推演。
后者只能靠语义判断，而语义判断归模型，不归词表。

这组用例守四件事：
    1. **fail-open**：复核不可用时放行。复核是**增强**，不该成为单点故障——
       复核一挂就把用户的话全吞掉，比不做复核更糟。
    2. **独立性**：复核是独立的一次调用，看不到生成过程。
       同一个模型在同一次生成里既当作者又当审稿人，会给自己的输出放行。
    3. **只判形式不判文风**：内容消极、简短、口语化都不该被判成「不是对用户说的」。
    4. **两条通路等价**：function calling 与文本协议要能得出同一个结论。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tc.agent.verifier import FORM_SYSTEM, FormVerifier   # noqa: E402
from tc.llm.providers.base import TargetError             # noqa: E402


class _FakeTarget:
    """按「有没有工具」分流应答的假目标。

    刻意做成能走通**两条**通路：
        带 tools   -> function calling 通路
        不带 tools -> 文本协议通路
    这样「同一个结论在两条通路上都成立」才测得到。

    注意探测请求（purpose="probe"）也带 tools，
    它消耗掉的是同一份 tool_payload——所以这里不需要脚本队列。
    """

    name = "fake"
    is_local = True
    supports_json_schema = False

    def __init__(self, *, tool_payload=None, text_content="",
                 fail=False, supports_tools=True):
        self.tool_payload = tool_payload
        self.text_content = text_content
        self.fail = fail
        self.supports_tools = supports_tools
        self.calls: list[dict] = []

    def chat(self, messages, *, schema=None, temperature=0.35, max_tokens=400,
             timeout_s=None, purpose="chat", tools=None, tool_choice=None):
        self.calls.append({"messages": list(messages), "purpose": purpose,
                           "tools": tools})
        if self.fail:
            raise TargetError("fake: 故意失败")
        if tools:
            if not self.supports_tools or self.tool_payload is None:
                # 探测阶段返回空工具调用 -> 通道判定「不支持工具」
                return {"content": "", "usage": {}, "tool_calls": []}
            return {"content": "", "usage": {},
                    "tool_calls": [{"id": "c1", "name": "submit",
                                    "arguments": json.dumps(
                                        self.tool_payload,
                                        ensure_ascii=False)}]}
        return {"content": self.text_content, "usage": {}}


class _FakeClient:
    """最小 client：只提供 Channel 用得到的 target_for。

    刻意**不提供** _guard——Channel 会在 client 没有 _guard 时跳过闸门，
    这样这组用例只测复核本身，不牵扯隐私/预算。
    """

    def __init__(self, target):
        self.target = target

    def target_for(self, purpose, ctx=None):
        return self.target


class TestFormVerifierToolPath(unittest.TestCase):
    """通路一：function calling。"""

    def test_direct_reply_is_accepted(self):
        tgt = _FakeTarget(tool_payload={"direct": True, "why": "直接对用户说的"})
        v = FormVerifier(_FakeClient(tgt))
        res = v.check("听起来不太顺，愿意多说点吗？", user_message="我今天挺累的")
        self.assertTrue(res.ok)
        self.assertTrue(res.direct)
        self.assertEqual(res.why, "直接对用户说的")

    def test_internal_note_is_rejected(self):
        """模型给自己写的备注：direct=false。"""
        tgt = _FakeTarget(tool_payload={"direct": False, "why": "像是写给自己的步骤"})
        v = FormVerifier(_FakeClient(tgt))
        res = v.check("先共情 -> 再问 -> 最后记", user_message="我今天挺累的")
        self.assertTrue(res.ok)
        self.assertFalse(res.direct)

    def test_missing_direct_field_defaults_to_direct(self):
        """字段缺失时按「是」处理——缺字段不等于有问题。"""
        tgt = _FakeTarget(tool_payload={"why": "说不清"})
        v = FormVerifier(_FakeClient(tgt))
        res = v.check("嗯，我听着呢。")
        self.assertTrue(res.ok)
        self.assertTrue(res.direct)


class TestFormVerifierTextPath(unittest.TestCase):
    """通路二：文本协议（供应商不支持 function calling 时）。"""

    def test_text_protocol_reaches_the_same_verdict(self):
        tgt = _FakeTarget(supports_tools=False,
                          text_content="direct: false\nwhy: 这是给自己的备注")
        v = FormVerifier(_FakeClient(tgt))
        res = v.check("先共情 -> 再问", user_message="x")
        self.assertTrue(res.ok)
        self.assertFalse(res.direct)

    def test_text_protocol_direct_true(self):
        tgt = _FakeTarget(supports_tools=False,
                          text_content="direct: true\nwhy: 是对用户说的话")
        v = FormVerifier(_FakeClient(tgt))
        res = v.check("嗯，我听着呢。")
        self.assertTrue(res.ok)
        self.assertTrue(res.direct)

    def test_think_residue_is_stripped_before_parsing(self):
        """推理模型会把答案写进 <think> 里——那也得能读出来。"""
        tgt = _FakeTarget(
            supports_tools=False,
            text_content="<think>先想想……</think>\ndirect: false\nwhy: 备注")
        v = FormVerifier(_FakeClient(tgt))
        res = v.check("先共情 -> 再问")
        self.assertTrue(res.ok)
        self.assertFalse(res.direct)


class TestFormVerifierFailOpen(unittest.TestCase):
    """复核不可用时**放行**。

    为什么：复核是增强，不是单点故障。
    闸门已经拦掉了结构性硬伤；复核挂了就该放行，
    而不是把用户说的话全吞掉、换成一句「我这边有点卡」。
    """

    def test_transport_failure_fails_open(self):
        tgt = _FakeTarget(fail=True)
        v = FormVerifier(_FakeClient(tgt))
        res = v.check("嗯，我听着呢。")
        self.assertTrue(res.direct, "复核失败时应放行")
        self.assertFalse(res.ok, "但要如实报告复核本身没跑成")

    def test_unparsable_answer_fails_open(self):
        tgt = _FakeTarget(supports_tools=False, text_content="我看不太懂这个模型")
        v = FormVerifier(_FakeClient(tgt))
        res = v.check("嗯，我听着呢。")
        self.assertTrue(res.direct)
        self.assertFalse(res.ok)

    def test_no_submission_fails_open(self):
        tgt = _FakeTarget(supports_tools=False, text_content="")
        v = FormVerifier(_FakeClient(tgt))
        res = v.check("嗯，我听着呢。")
        self.assertTrue(res.direct)
        self.assertFalse(res.ok)


class TestFormVerifierIndependence(unittest.TestCase):
    """复核必须是**独立的一次调用**。

    同一个模型在同一次生成里既当作者又当审稿人，会给自己的输出放行。
    所以复核看不到生成过程——只看到「用户说了什么」和「准备发出去的话」。
    """

    def test_verification_sees_only_the_pair(self):
        tgt = _FakeTarget(tool_payload={"direct": True, "why": "ok"})
        v = FormVerifier(_FakeClient(tgt))
        v.check("AI 准备发的话", user_message="用户说的话")

        # 目标被调用了两次：一次能力探测，一次真正的复核
        self.assertEqual(len(tgt.calls), 2)
        self.assertEqual(tgt.calls[0]["purpose"], "probe")

        submit_call = tgt.calls[1]
        self.assertEqual(submit_call["purpose"], "judge")
        msgs = submit_call["messages"]
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["role"], "system")
        self.assertEqual(msgs[0]["content"], FORM_SYSTEM)
        self.assertEqual(msgs[1]["role"], "user")

    def test_verification_carries_no_generation_context(self):
        """复核的上下文里不该有生成时的系统提示或历史轮次。"""
        tgt = _FakeTarget(tool_payload={"direct": True, "why": "ok"})
        v = FormVerifier(_FakeClient(tgt))
        v.check("AI 准备发的话", user_message="用户说的话")

        body = "\n".join(str(m.get("content", "")) for m in tgt.calls[1]["messages"])
        for leaked in ("REPLY_SYSTEM", "system:", "history"):
            self.assertNotIn(leaked, body,
                             f"复核上下文里不该出现生成期的残留：{leaked}")

    def test_verification_temperature_is_zero(self):
        """判定不该有随机性——同一段话两次复核要一样的结论。"""
        tgt = _FakeTarget(tool_payload={"direct": True, "why": "ok"})
        seen = {}

        class _C(_FakeClient):
            def target_for(self, purpose, ctx=None):
                return tgt

        v = FormVerifier(_C(tgt))
        original = tgt.chat

        def spy(messages, **kw):
            seen.update(kw)
            return original(messages, **kw)

        tgt.chat = spy
        v.check("嗯，我听着呢。")
        self.assertEqual(seen.get("temperature"), 0.0)


class TestFormVerifierPrompt(unittest.TestCase):
    """提示词本身：它规定了「只判形式，不判文风」。

    这条不是可有可无的文案检查——
    复核一旦开始按文风判，正常回复就会被大批误杀，
    用户的正常发言被换成一句莫名其妙的兜底文案。
    """

    def test_prompt_separates_form_from_style(self):
        self.assertIn("直接对用户", FORM_SYSTEM)
        self.assertIn("自己脑子里的东西", FORM_SYSTEM)

    def test_prompt_forbids_judging_by_style(self):
        self.assertIn("风格", FORM_SYSTEM)
        self.assertIn("不要", FORM_SYSTEM)

    def test_prompt_does_not_ask_for_quality_judgement(self):
        """它只判「是不是说给用户听的」，不判「这句话好不好」。"""
        self.assertIn("好不好", FORM_SYSTEM)

    def test_prompt_asks_for_submit(self):
        self.assertIn("submit", FORM_SYSTEM)


if __name__ == "__main__":
    unittest.main()