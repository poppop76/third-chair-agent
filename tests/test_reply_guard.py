# -*- coding: utf-8 -*-
"""回复闸门测试：内部推演不许流到用户面前。

背景（真实事故）：
    推理模型偶尔把**给自己的推演**写进 submit 工具的 reply 字段，
    用户会直接看到模型的内心独白。实测样本：

        温柔确认,具体一点(什么时候提醒、提前几天)。不要承诺做不到的事——
        但系统说 memory_content 由系统保存。规则说不要在回复里说“我记下来”……

这些用例守的是三件事：
    1 结构判据抓得住那一类硬伤；
    2 抓不住的时候，模型有机会重写一次；
    3 重写也不改，就走兜底——**绝不让推演见用户**。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from tc.agent.guard import (  # noqa: E402
    echoed_template, inspect, max_sentences, memory_contract,
    protocol_tokens, record_claim, repair_message,
)
from tc.agent.loop import (  # noqa: E402
    AgentLoop, LoopBudget, StreamAbort, ToolSpec, _DeltaAdapter,
)
from tc.llm.providers.base import MockTarget  # noqa: E402
from tc.orchestrator import REPLY_SCHEMA  # noqa: E402

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase  # noqa: E402


# 实测泄漏样本（截取）。
LEAK = ("温柔确认,具体一点(什么时候提醒、提前几天)。不要承诺做不到的事——"
        "但系统说 memory_content 由系统保存。规则说不要在回复里说“我记下来”"
        "代替记忆字段。既然填了字段,可以说“我记着了”吗?")


class _FakeTarget:
    """可控的假目标：按剧本返回。"""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.name = "fake"
        self.is_local = True
        self.supports_json_schema = False

    def chat(self, messages, *, schema=None, temperature=0.35, max_tokens=400,
             timeout_s=None, purpose="chat", tools=None, tool_choice=None):
        self.calls.append({"messages": list(messages), "tools": tools})
        if not self.script:
            return {"content": "", "usage": {}, "raw": {}, "tool_calls": []}
        return self.script.pop(0)


def _submit(args):
    return {"content": "", "usage": {}, "raw": {},
            "tool_calls": [{"id": "c1", "name": "submit",
                            "arguments": json.dumps(args, ensure_ascii=False)}]}


def _payload(reply, **kw):
    data = {"reply": reply, "state": "neutral", "wants_continue": True,
            "addressing_partner": False, "worth_remembering": False,
            "memory_type": "", "memory_content": "", "memory_promote": False,
            "used_hint": False, "relay_text": ""}
    data.update(kw)
    return data


class TestProtocolTokens(unittest.TestCase):
    """协议词要从 schema 推出来，不是人工词表。"""

    def test_tokens_come_from_schema_not_a_hand_written_list(self):
        toks = protocol_tokens(REPLY_SCHEMA)
        self.assertIn("memory_content", toks)
        self.assertIn("worth_remembering", toks)
        self.assertIn("used_hint", toks)
        # 短字段名不算「出现即命中」——它可能出现在正常句子里。
        self.assertNotIn("reply", toks)
        self.assertNotIn("state", toks)

    def test_chinese_enum_values_are_not_tokens(self):
        """约定 / 计划 / 纪念日 是用户嘴里天天出现的词，不能当协议词。"""
        toks = protocol_tokens(REPLY_SCHEMA)
        for w in ("约定", "计划", "纪念日", "偏好"):
            self.assertNotIn(w, toks)

    def test_max_sentences_read_from_schema_description(self):
        """句数预算写在 schema 里——性格改的是 schema，所以这里要跟着变。"""
        self.assertEqual(max_sentences(REPLY_SCHEMA), 3)
        tight = {"type": "object", "properties": {
            "reply": {"type": "string",
                      "description": "要发给用户的话。最多 1 句，口语化。"}}}
        self.assertEqual(max_sentences(tight), 1)


class TestInspect(unittest.TestCase):
    """形态闸门：思维链、JSON、赋值协议要拦，正常回复要放。"""

    def test_leaked_reasoning_is_rejected(self):
        v = inspect(LEAK, schema=REPLY_SCHEMA)
        self.assertFalse(v.ok)
        self.assertTrue(v.fatal)
        self.assertIn("memory_content", v.summary)

    def test_normal_reply_passes(self):
        v = inspect("嗯，听着就挺累的。今天是发生了什么吗？", schema=REPLY_SCHEMA)
        self.assertTrue(v.ok, v.summary)
        self.assertEqual(v.defects, [])

    def test_think_residue_is_rejected(self):
        v = inspect("<think>用户今天很累</think>我在的。", schema=REPLY_SCHEMA)
        self.assertFalse(v.ok)
        self.assertIn("think", [d.code for d in v.defects])

    def test_json_reply_is_rejected(self):
        v = inspect(json.dumps({"reply": "在的"}, ensure_ascii=False),
                    schema=REPLY_SCHEMA)
        self.assertFalse(v.ok)
        self.assertIn("json", [d.code for d in v.defects])

    def test_field_assignment_is_rejected(self):
        v = inspect("reply: 嗯，听着就挺累的", schema=REPLY_SCHEMA)
        self.assertFalse(v.ok)
        self.assertIn("assign", [d.code for d in v.defects])

    def test_template_copy_is_rejected(self):
        """模型把提示词里的格式模板原样抄回来——用户会看到「你的回复内容」。"""
        instructions = ("调用 submit 提交你的结果。格式如下：\n"
                        "reply: 你的回复内容\nstate: neutral\n")
        v = inspect("你的回复内容", schema=REPLY_SCHEMA,
                    instructions=instructions, field_name="reply")
        self.assertFalse(v.ok)
        self.assertIn("template", [d.code for d in v.defects])
        # 只查 reply 那一行：「state: neutral」是格式，不是抄写。
        self.assertTrue(echoed_template("neutral", "state", instructions))

    def test_long_reply_is_only_soft(self):
        """超句数只是「形状可疑」——要问模型才算数，不直接判不合格。"""
        long_text = "。".join(f"第{i}句话" for i in range(8)) + "。"
        v = inspect(long_text, schema=REPLY_SCHEMA)
        self.assertTrue(v.ok)
        self.assertTrue(v.needs_review)
        self.assertFalse(v.fatal)


class TestInternalTerms(unittest.TestCase):
    """内部专有名词不进回复。

    来源：真实模型实测（提醒池门槛探针）——
        用户问「她跟你说了什么」，模型答
        「共享层是空的，我这儿只有你自己跟我聊过的那点内容。」
    「共享层」是内部结构名，用户根本不知道那是什么——
    这类话等于把实现方式直接讲给了用户听。
    """

    def test_internal_layer_name_is_rejected(self):
        v = inspect("共享层是空的，我这边只有你自己的记录。",
                    schema=REPLY_SCHEMA)
        self.assertFalse(v.ok)
        self.assertIn("internal_term", [d.code for d in v.fatal])

    def test_user_asking_about_it_is_fine(self):
        """用户自己问「共享层是什么」-> AI 可以答。"""
        v = inspect("共享层就是你们都知道的那些事，你和对方都看得到。",
                    schema=REPLY_SCHEMA, user_text="共享层是什么？")
        self.assertEqual([d.code for d in v.defects], [])


class TestRecordClaim(unittest.TestCase):
    """「宣布记下了」而这条还在等用户点头 -> 说记了、其实没记。

    背景：记忆改成**日记卡片**之后，
    约定/计划/纪念日/事件都要用户点头才落盘。
    这时候 AI 在回复里说「记下了」，用户会以为存好了——
    而实际上他还没点过头。
    """

    def test_claim_is_rejected_while_pending(self):
        d = record_claim("记下了——下周三开始，出差三天。",
                         {"worth_remembering": True, "memory_type": "计划"})
        self.assertIsNotNone(d)
        self.assertEqual(d.code, "record_claim")
        self.assertTrue(d.fatal)

    def test_claiming_without_worth_is_rejected_for_auto_types(self):
        """就算类型是偏好 / 情绪（本来可以直接写下去），"""
        """这一轮没打算记时说「记下了」，照样是骗人。"""
        d = record_claim("记下了，你喜欢喝美式这件事。",
                         {"worth_remembering": False, "memory_type": "偏好"})
        self.assertIsNotNone(d)
        self.assertEqual(d.code, "record_claim")
        self.assertTrue(d.fatal)

    def test_claim_is_fine_for_auto_written_types(self):
        """偏好与情绪是直接写进去的，说「记下了」是真的。"""
        d = record_claim("记下了，你喜欢喝美式这件事。",
                         {"worth_remembering": True, "memory_type": "偏好"})
        self.assertIsNone(d)

    def test_no_claim_no_defect(self):
        d = record_claim("出差三天，住公司旁边那个酒店倒是省事。",
                         {"worth_remembering": True, "memory_type": "计划"})
        self.assertIsNone(d)

    def test_questioning_wording_is_fine(self):
        """征询的说法不算撒谎。"""
        d = record_claim("这件事要不要留着？",
                         {"worth_remembering": True, "memory_type": "事件"})
        self.assertIsNone(d)

    def test_claiming_without_worth_is_rejected(self):
        """这一轮**根本没有要记的东西**时说「记下了」-> 也是骗人。

        原来的写法是「不 worth 就没问题」——
        它把「模型宣布记下了、而系统压根没打算记」当成了合法。
        可这正是项目认定的最糟失败：
        用户听到「记下了」，回头问「你还记得吗」，
        AI 只能说「没记」。

        这条期望值当时写错了，闸门的语义后来也改了：
        **不 worth 恰恰是最该拦的一种**。
        """
        d = record_claim("记下了。",
                         {"worth_remembering": False, "memory_type": "计划"})
        self.assertIsNotNone(d)
        self.assertEqual(d.code, "record_claim")
        self.assertTrue(d.fatal)


class TestStatusQuote(unittest.TestCase):
    """工具的状态回执（没有数据 / 没权限）不许被原样念给用户。"""

    def test_quoting_a_status_verbatim_is_rejected(self):
        v = inspect("今天没有可用的设备观察数据，看起来就是累了。",
                    schema=REPLY_SCHEMA,
                    status_texts=["今天没有可用的设备观察数据。"])
        self.assertFalse(v.ok)
        self.assertIn("status_quote", [d.code for d in v.defects])

    def test_paraphrase_is_not_caught_by_the_structural_check(self):
        """改写过的念法结构上抓不到——那是提示词第 8 条管的。

        这条用例把边界写清楚：不要以为结构判据能覆盖所有情况。
        """
        v = inspect("今天没有行程数据可看，看起来就是累了。",
                    schema=REPLY_SCHEMA,
                    status_texts=["今天没有可用的设备观察数据。"])
        self.assertTrue(v.ok, v.summary)

    def test_normal_reply_passes(self):
        v = inspect("今天开了挺远的吧，先歇会儿。", schema=REPLY_SCHEMA,
                    status_texts=["今天没有可用的设备观察数据。"])
        self.assertTrue(v.ok, v.summary)

    def test_no_status_texts_is_fine(self):
        v = inspect("今天没有行程数据可看。", schema=REPLY_SCHEMA)
        self.assertTrue(v.ok, v.summary)


class TestMemoryContract(unittest.TestCase):
    """记忆契约：说记了就得真记。"""

    def test_worth_true_but_empty_content_is_a_defect(self):
        d = memory_contract({"worth_remembering": True, "memory_content": ""},
                            REPLY_SCHEMA)
        self.assertIsNotNone(d)
        self.assertEqual(d.code, "memory_contract")

    def test_worth_true_with_content_is_fine(self):
        d = memory_contract(
            {"worth_remembering": True, "memory_content": "10 月 25 号一起看展"},
            REPLY_SCHEMA)
        self.assertIsNone(d)

    def test_worth_false_is_fine(self):
        d = memory_contract({"worth_remembering": False, "memory_content": ""},
                            REPLY_SCHEMA)
        self.assertIsNone(d)


class TestRepairMessage(unittest.TestCase):
    """纠正说明要说清哪里不对，并让它自己重写。"""

    def test_message_says_what_is_wrong_and_asks_for_a_rewrite(self):
        v = inspect(LEAK, schema=REPLY_SCHEMA)
        msg = repair_message(v.defects, field_name="reply", max_sent=3)
        self.assertIn("memory_content", msg)
        self.assertIn("reply", msg)
        self.assertIn("重新调用 submit", msg)
        # 不给现成句子——现成句子会变成模板回复。
        self.assertNotIn("你的回复内容：", msg)


class TestLoopGate(unittest.TestCase):
    """闸门在循环里的效果：重写一次，还不行就降级。"""

    def _loop(self, script):
        tgt = _FakeTarget(script)
        loop = AgentLoop(None)
        loop.client = type("C", (), {"target_for": lambda self, p, c: tgt})()
        return loop, tgt

    def _run(self, loop, **kw):
        return loop.run([{"role": "user", "content": "我今天有点累"}],
                        submit_schema=REPLY_SCHEMA, text_field="reply",
                        budget=LoopBudget(max_turns=4, max_tool_calls=6,
                                          deadline_s=30.0, max_tokens=1500),
                        **kw)

    def test_leaked_reply_triggers_a_rewrite_round(self):
        loop, tgt = self._loop([
            _submit(_payload(LEAK)),
            _submit(_payload("嗯，听着就挺累的。今天是发生了什么吗？")),
        ])
        res = self._run(loop)
        self.assertTrue(res.ok, res.stopped_because)
        self.assertEqual(res.data["reply"], "嗯，听着就挺累的。今天是发生了什么吗？")
        # 第二次调用里必须带着纠正说明，让模型知道哪里不合格。
        asked = [m for m in tgt.calls[1]["messages"]
                 if m.get("role") == "user"
                 and "没通过检查" in str(m.get("content") or "")]
        self.assertTrue(asked, "模型没有收到纠正说明")

    def test_persistent_leak_falls_back_to_failure(self):
        loop, _ = self._loop([_submit(_payload(LEAK)), _submit(_payload(LEAK))])
        res = self._run(loop)
        self.assertFalse(res.ok)
        self.assertIn("形态检查", res.stopped_because)

    def test_memory_promise_without_content_is_repaired(self):
        """说「值得记」但 memory_content 是空的——那等于没记，必须重来。"""
        loop, _ = self._loop([
            _submit(_payload("好，我记着了。", worth_remembering=True,
                              memory_type="约定")),
            _submit(_payload("好，我记着了。", worth_remembering=True,
                              memory_type="约定",
                              memory_content="10 月 25 号一起看展")),
        ])
        res = self._run(loop)
        self.assertTrue(res.ok, res.stopped_because)
        self.assertEqual(res.data["memory_content"], "10 月 25 号一起看展")


class TestStreamingAbort(unittest.TestCase):
    """流式到一半发现是推演，立刻中断。"""

    def test_delta_adapter_aborts_on_a_fatal_defect(self):
        """流式到一半发现是推演 -> 立刻中断，别让用户看完。"""
        seen = []
        adapter = _DeltaAdapter(
            lambda ev: seen.append(ev),
            check=lambda t: inspect(t, schema=REPLY_SCHEMA))
        with self.assertRaises(StreamAbort):
            adapter("tool", {"index": 0, "name": "submit",
                             "args": '{"reply": "温柔确认,具体一点。系统说 '})
            adapter("tool", {"index": 0, "name": "submit",
                             "args": 'memory_content 由系统保存。"'})

    def test_delta_adapter_passes_normal_text_through(self):
        seen = []
        adapter = _DeltaAdapter(
            lambda ev: seen.append(ev),
            check=lambda t: inspect(t, schema=REPLY_SCHEMA))
        adapter("tool", {"index": 0, "name": "submit",
                         "args": '{"reply": "嗯，听着就'})
        adapter("tool", {"index": 0, "name": "submit",
                         "args": '挺累的。"'})
        self.assertEqual("".join(e["text"] for e in seen), "嗯，听着就挺累的。")


class TestMoodCrossCheck(unittest.TestCase):
    """state 与 wants_continue 打架时的裁决，以及收尾句优先。"""

    def _mood(self, data):
        from tc.orchestrator import Orchestrator
        return Orchestrator._mood_from(data, None)

    def test_closing_reply_wins_over_neutral_state(self):
        """模型写了收尾句却把 state 填成 neutral -> 按收尾处理。

        不这么做的话：用户说了「不说了」，AI 还在追问、
        还在问「要记住吗」——用户明明已经收手了。
        """
        m = self._mood({"state": "neutral", "wants_continue": True,
                        "reply_closing": True})
        self.assertEqual(m.state, "withdrawn")
        self.assertFalse(m.wants_continue)

    def test_withdrawn_state_still_wins(self):
        m = self._mood({"state": "withdrawn", "wants_continue": True,
                        "reply_closing": False})
        self.assertEqual(m.state, "withdrawn")

    def test_wants_continue_false_still_wins(self):
        m = self._mood({"state": "neutral", "wants_continue": False,
                        "reply_closing": False})
        self.assertEqual(m.state, "withdrawn")

    def test_normal_reply_stays_neutral(self):
        m = self._mood({"state": "neutral", "wants_continue": True,
                        "reply_closing": False})
        self.assertEqual(m.state, "neutral")


class _LeakingTarget(MockTarget):
    """submit 的 reply 里塞一段内部推演——复现真实泄漏。"""

    def chat(self, messages, **kw):
        res = super().chat(messages, **kw)
        for tc in res.get("tool_calls") or []:
            if tc.get("name") == "submit":
                args = json.loads(tc.get("arguments") or "{}")
                if "reply" in args:
                    args["reply"] = LEAK
                    tc["arguments"] = json.dumps(args, ensure_ascii=False)
        return res


class TestOrchestratorGate(TempAppCase):
    """泄漏的回复不许到用户眼前。"""

    def test_leaked_reply_never_reaches_the_user(self):
        app = self.app
        app.client.remote = _LeakingTarget("mock:leak", is_local=False)
        reply = app.orchestrator.handle("我最近有点累", app.context())
        self.assertNotIn("memory_content", reply.text)
        self.assertTrue(reply.degraded, "没通过闸门的回复必须走降级")


if __name__ == "__main__":
    unittest.main()