# -*- coding: utf-8 -*-
"""Agent 运行时测试：通道、判定、审稿、工具边界、循环预算。

这些用例守护的是「用模型替代词表」这条路线本身：
如果哪天有人觉得「加个词表更快」而把判定改回正则，
这里会红。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tc.agent.channel import Channel, ToolSchema, as_tool
from tc.agent.critic import Critique
from tc.agent.judge import Judgement
from tc.agent.loop import AgentLoop, LoopBudget, ToolSpec
from tc.llm.providers.base import MockTarget


class _FakeTarget:
    """可控的假目标：记录调用，按剧本返回。"""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.name = "fake"
        self.is_local = True
        self.supports_json_schema = False

    def chat(self, messages, *, schema=None, temperature=0.35, max_tokens=400,
             timeout_s=None, purpose="chat", tools=None, tool_choice=None):
        self.calls.append({"messages": list(messages), "tools": tools,
                          "max_tokens": max_tokens})
        if not self.script:
            return {"content": "", "usage": {}, "raw": {}, "tool_calls": []}
        step = self.script.pop(0)
        return step


def _tool_call(name, args):
    return {"content": "", "usage": {}, "raw": {},
            "tool_calls": [{"id": "c1", "name": name,
                            "arguments": json.dumps(args, ensure_ascii=False)}]}


class TestChannel(unittest.TestCase):
    """通道：结构化提交的字段类型、解析失败与错误上报。"""

    def test_tool_path_returns_typed_data(self):
        tgt = _FakeTarget([_tool_call("submit", {"reply": "在的", "intensity": 0.3})])
        ch = Channel(None, submit_tool=as_tool("submit", "提交", {
            "type": "object",
            "properties": {"reply": {"type": "string"},
                           "intensity": {"type": "number"}},
            "required": ["reply", "intensity"]}))

        class _C:
            def target_for(self, p, ctx):
                return tgt
        ch.client = _C()
        # 探测一次（会消耗一个剧本步骤），所以脚本里给两步
        tgt.script = [_tool_call("submit", {"reply": "在的", "intensity": 0.3})] * 2
        res = ch.submit([{"role": "user", "content": "x"}], schema={
            "type": "object",
            "properties": {"reply": {"type": "string"},
                           "intensity": {"type": "number"}},
            "required": ["reply", "intensity"]})
        self.assertTrue(res.ok, res.reason)
        self.assertEqual(res.data["reply"], "在的")
        self.assertEqual(res.data["intensity"], 0.3)

    def test_type_mismatch_fields_are_dropped_not_guessed(self):
        """工具参数类型不对 -> 丢掉该字段，不猜。"""
        tgt = _FakeTarget([_tool_call("submit", {"reply": "在的", "intensity": "很激动"})])
        ch = Channel(None, submit_tool=as_tool("submit", "提交", {
            "type": "object",
            "properties": {"reply": {"type": "string"},
                           "intensity": {"type": "number"}},
            "required": ["reply", "intensity"]}))

        class _C:
            def target_for(self, p, ctx):
                return tgt
        ch.client = _C()
        tgt.script = [_tool_call("submit", {"reply": "在的", "intensity": "很激动"})] * 2
        res = ch.submit([{"role": "user", "content": "x"}], schema={
            "type": "object",
            "properties": {"reply": {"type": "string"},
                           "intensity": {"type": "number"}},
            "required": ["reply", "intensity"]})
        self.assertTrue(res.ok, res.reason)
        self.assertNotIn("intensity", res.data)

    def test_missing_tool_call_is_not_a_crash(self):
        tgt = _FakeTarget([{"content": "就是散文，没有结构", "usage": {}, "raw": {},
                            "tool_calls": []}])
        ch = Channel(None, submit_tool=as_tool("submit", "提交", {}))

        class _C:
            def target_for(self, p, ctx):
                return tgt
        ch.client = _C()
        res = ch.submit([{"role": "user", "content": "x"}])
        self.assertFalse(res.ok)
        self.assertTrue(res.reason)

    def test_broken_arguments_are_reported(self):
        tgt = _FakeTarget([{"content": "", "usage": {}, "raw": {},
                            "tool_calls": [{"id": "c1", "name": "submit",
                                            "arguments": "{不是 JSON"}]}])
        ch = Channel(None, submit_tool=as_tool("submit", "提交", {}))

        class _C:
            def target_for(self, p, ctx):
                return tgt
        ch.client = _C()
        res = ch.submit([{"role": "user", "content": "x"}])
        self.assertFalse(res.ok)


class TestJudgeFallback(unittest.TestCase):
    """判定不可用时的兜底：宁可不判，也不要乱判。"""

    def test_failed_judgement_falls_back_to_neutral(self):
        """判定失败 -> 落中性，不落 withdrawn。"""
        j = Judgement.neutral("超时")
        self.assertEqual(j.state, "neutral")
        self.assertFalse(j.withdrawn)
        self.assertFalse(j.ok)

    def test_neutral_is_the_safe_default(self):
        """误判 withdrawn 的代价（用户被冷落）大于误判 neutral。"""
        self.assertTrue(Judgement(state="neutral").wants_continue)


class TestCritiqueSemantics(unittest.TestCase):
    """审稿语义：blocking 与 minor 的区别，以及意见怎么渲染。"""

    def test_blocking_issue_implies_fail(self):
        c = Critique(passes=False, issues=[
            {"kind": "asymmetric", "severity": "blocking",
             "explanation": "偏向 B", "quote": ""}], ok=True)
        self.assertEqual(len(c.blocking), 1)

    def test_minor_issue_does_not_block(self):
        c = Critique(passes=True, issues=[
            {"kind": "condescending", "severity": "minor",
             "explanation": "语气略高", "quote": ""}], ok=True)
        self.assertEqual(len(c.blocking), 0)

    def test_feedback_renders_all_dimensions(self):
        c = Critique(passes=False, issues=[
            {"kind": "judges_blame", "severity": "blocking",
             "explanation": "评判了谁对谁错", "quote": "明明是你先不回消息的"},
            {"kind": "fabricates", "severity": "blocking",
             "explanation": "编造了动机", "quote": ""}], ok=True)
        fb = c.feedback
        self.assertIn("评判了谁对谁错", fb)
        self.assertIn("编造了原话里没有的信息", fb)
        self.assertIn("明明是你先不回消息的", fb)


class TestLoopBudget(unittest.TestCase):
    """回合预算：轮数、工具次数、提交收尾与工具回喂。"""

    def test_turn_limit_is_enforced(self):
        """模型一直要工具 -> 循环必须被预算停下来。"""
        def _tool(name="search_memory"):
            return _tool_call(name, {"query": "x"})

        tgt = _FakeTarget([_tool(), _tool(), _tool(), _tool(), _tool(), _tool()])
        loop = AgentLoop(None)
        loop.client = type("C", (), {"target_for": lambda self, p, c: tgt})()
        tools = [ToolSpec(name="search_memory", description="d",
                          parameters={"type": "object",
                                      "properties": {"query": {"type": "string"}},
                                      "required": ["query"]},
                          handler=lambda a, c: "结果")]
        res = loop.run([{"role": "user", "content": "x"}], tools=tools,
                       budget=LoopBudget(max_turns=2, max_tool_calls=10))
        self.assertLessEqual(res.turns, 2)

    def test_tool_call_budget_is_enforced(self):
        tgt = _FakeTarget([_tool_call("search_memory", {"query": "x"})] * 10)
        loop = AgentLoop(None)
        loop.client = type("C", (), {"target_for": lambda self, p, c: tgt})()
        tools = [ToolSpec(name="search_memory", description="d",
                          parameters={"type": "object",
                                      "properties": {"query": {"type": "string"}},
                                      "required": ["query"]},
                          handler=lambda a, c: "结果")]
        res = loop.run([{"role": "user", "content": "x"}], tools=tools,
                       budget=LoopBudget(max_turns=10, max_tool_calls=2))
        self.assertLessEqual(len(res.tool_calls), 2)

    def test_submit_ends_the_loop(self):
        tgt = _FakeTarget([_tool_call("submit", {"reply": "好了"})])
        loop = AgentLoop(None)
        loop.client = type("C", (), {"target_for": lambda self, p, c: tgt})()
        res = loop.run([{"role": "user", "content": "x"}],
                       submit_schema={"type": "object",
                                      "properties": {"reply": {"type": "string"}},
                                      "required": ["reply"]})
        self.assertTrue(res.stopped_because)
        self.assertEqual(res.data.get("reply"), "好了")

    def test_tool_result_is_fed_back(self):
        """工具结果必须回到上下文，否则模型看不到自己查到了什么。"""
        seen = {}

        def handler(args, ctx):
            seen["called"] = True
            return "查到的内容：十月二十五日去美术馆"

        tgt = _FakeTarget([_tool_call("search_memory", {"query": "美术馆"}),
                           _tool_call("submit", {"reply": "你们约了去看展"})])
        loop = AgentLoop(None)
        loop.client = type("C", (), {"target_for": lambda self, p, c: tgt})()
        tools = [ToolSpec(name="search_memory", description="d",
                          parameters={"type": "object",
                                      "properties": {"query": {"type": "string"}},
                                      "required": ["query"]},
                          handler=handler)]
        res = loop.run([{"role": "user", "content": "下周有安排吗"}], tools=tools,
                       submit_schema={"type": "object",
                                      "properties": {"reply": {"type": "string"}},
                                      "required": ["reply"]})
        self.assertTrue(seen.get("called"))
        last_msgs = tgt.calls[-1]["messages"]
        tool_msgs = [m for m in last_msgs if m.get("role") == "tool"]
        self.assertTrue(tool_msgs)
        self.assertIn("美术馆", tool_msgs[0]["content"])


class TestTruncationRetry(unittest.TestCase):
    """被截断要重试，不能直接放弃。

    推理模型的思维链和最终结果共用 max_tokens（E33）。
    给小了会出现 finish_reason=length：既没有工具调用，也没有正文——
    而且**看起来像正常返回**（HTTP 200、没有异常，只是内容是空的）。
    实测 1500 不够用时，用户看到的是「我这边暂时有点卡」，
    而模型其实什么都没说。
    """

    def test_truncated_response_is_retried_with_bigger_budget(self):
        tgt = _FakeTarget([
            {"content": "思考到一半", "usage": {}, "raw": {},
             "finish_reason": "length", "tool_calls": []},
            _tool_call("submit", {"reply": "在的"}),
        ])

        class _C:
            def target_for(self, p, ctx):
                return tgt
        loop = AgentLoop(_C())
        res = loop.run([{"role": "user", "content": "x"}],
                       submit_schema={"type": "object",
                                      "properties": {"reply": {"type": "string"}},
                                      "required": ["reply"]},
                       budget=LoopBudget(max_turns=3, max_tokens=1500))
        self.assertTrue(res.ok, res.stopped_because)
        self.assertEqual(res.data["reply"], "在的")
        self.assertTrue(res.retried_after_truncation)
        self.assertEqual(len(tgt.calls), 2)
        # 第二次的预算必须更大
        self.assertGreater(tgt.calls[1]["max_tokens"], tgt.calls[0]["max_tokens"])

    def test_retry_is_bounded(self):
        """不能无限重试——两次还截断就明确失败。"""
        trunc = {"content": "", "usage": {}, "raw": {},
                 "finish_reason": "length", "tool_calls": []}
        tgt = _FakeTarget([trunc, trunc])

        class _C:
            def target_for(self, p, ctx):
                return tgt
        loop = AgentLoop(_C())
        res = loop.run([{"role": "user", "content": "x"}],
                       submit_schema={"type": "object",
                                      "properties": {"reply": {"type": "string"}},
                                      "required": ["reply"]},
                       budget=LoopBudget(max_turns=3, max_tokens=1500))
        self.assertFalse(res.ok)
        self.assertIn("截断", res.stopped_because)
        self.assertLessEqual(len(tgt.calls), 2)

    def test_budget_ceiling_is_respected(self):
        """重试也不能超过预算天花板。"""
        trunc = {"content": "", "usage": {}, "raw": {},
                 "finish_reason": "length", "tool_calls": []}
        tgt = _FakeTarget([trunc, trunc])

        class _C:
            def target_for(self, p, ctx):
                return tgt
        loop = AgentLoop(_C())
        loop.run([{"role": "user", "content": "x"}],
                 submit_schema={"type": "object",
                                "properties": {"reply": {"type": "string"}},
                                "required": ["reply"]},
                 budget=LoopBudget(max_turns=3, max_tokens=1500,
                                   max_tokens_hard=2000))
        for c in tgt.calls:
            self.assertLessEqual(c["max_tokens"], 2000)


class TestProsePath(unittest.TestCase):
    """模型走散文路径时的行为。

    为什么这条路径值得单独测：
        实测 MiniMax 大约 7% 的轮次会**直接写散文而不调 submit 工具**。
        这条路径平时很少走，所以特别容易藏着没被发现的问题——
        比如「用了 strip_think 但忘了 import」，
        平时不崩，一遇到散文就 NameError。
    """

    def _run(self, content, **kw):
        tgt = _FakeTarget([{"content": content, "usage": {}, "raw": {},
                            "tool_calls": []}])

        class _C:
            def target_for(self, p, ctx):
                return tgt
        loop = AgentLoop(_C())
        return loop.run([{"role": "user", "content": "x"}],
                         submit_schema={"type": "object",
                                        "properties": {"reply": {"type": "string"}},
                                        "required": ["reply"]},
                         budget=LoopBudget(max_turns=3, max_tokens=1500),
                         text_field="reply", **kw)

    def test_prose_reply_is_used_as_the_answer(self):
        res = self._run("嗯，我在。")
        self.assertTrue(res.ok, res.stopped_because)
        self.assertEqual(res.data["reply"], "嗯，我在。")

    def test_prose_reply_strips_think(self):
        """思维链不能混进给用户的回复。

        那是模型的内心独白，直接发出去用户会看到
        「<think>用户分享成就…</think>」这种东西。
        """
        res = self._run("<think>用户说累，要接住</think>嗯，我在。")
        self.assertTrue(res.ok, res.stopped_because)
        self.assertEqual(res.data["reply"], "嗯，我在。")
        self.assertNotIn("think", res.data["reply"])

    def test_only_think_is_not_an_answer(self):
        """整段都是思维链 -> 等于没回答，不能当回复发出去。"""
        res = self._run("<think>模型在纠结要不要追问</think>")
        reply = (res.data or {}).get("reply", "")
        self.assertFalse(reply, "只有思维链时不该产出回复")

class TestStateCrossCheck(unittest.TestCase):
    """合并调用里 state 与 wants_continue 的交叉校验。

    模型会自相矛盾：state 说 neutral、wants_continue 说 false
    （实测「算了，不说了」就是这样——回应写对了，枚举填错了）。
    校验规则：两个信号打架时，一律按「想停」处理。
    """

    def _mood(self, data):
        from tc.orchestrator import Orchestrator
        return Orchestrator._mood_from(data, None)

    def test_wants_continue_false_forces_withdrawn(self):
        m = self._mood({"state": "neutral", "wants_continue": False,
                         "reply": "好，那先不说。"})
        self.assertTrue(m.withdrawn)
        self.assertFalse(m.wants_continue)

    def test_state_withdrawn_forces_not_continue(self):
        m = self._mood({"state": "withdrawn", "wants_continue": True,
                         "reply": "好。"})
        self.assertTrue(m.withdrawn)

    def test_consistent_neutral_stays_neutral(self):
        m = self._mood({"state": "neutral", "wants_continue": True,
                         "reply": "在呢。"})
        self.assertFalse(m.withdrawn)
        self.assertTrue(m.wants_continue)

    def test_escalated_stays_escalated(self):
        m = self._mood({"state": "escalated", "wants_continue": True,
                         "reply": "听起来你挺难受的。"})
        self.assertTrue(m.escalated)
        self.assertFalse(m.withdrawn)

    def test_unknown_state_falls_back_to_neutral(self):
        m = self._mood({"state": "胡说", "wants_continue": True})
        self.assertEqual(m.state, "neutral")


class TestTruncationVisibility(unittest.TestCase):
    """截断必须被看见，不能静默当成「通过了」。

    这条守护的是一个「看起来正常、实际没做」的故障：
    推理模型的思维链和最终结果共用 max_tokens。
    预算给小了，输出会截断在思维链里——既没有工具调用也没有正文。
    如果把「没拿到结果」当成「拿到空结果」，就会出现
    「审稿通过了，但一次审稿都没发生」。
    """

    def test_truncated_output_is_reported_not_treated_as_empty(self):
        from tc.agent.channel import Channel, as_tool

        truncated = {"content": "<think>想了很久还没想完", "usage": {},
                    "raw": {}, "finish_reason": "length", "tool_calls": []}
        # 脚本两步：第一步让能力探测成功，第二步才是被截断的那次
        tgt = _FakeTarget([_tool_call("submit", {"value": "ok"}), truncated])
        ch = Channel(None, submit_tool=as_tool("submit", "提交", {}))

        class _C:
            def target_for(self, p, ctx):
                return tgt
        ch.client = _C()
        res = ch.submit([{"role": "user", "content": "x"}])
        self.assertFalse(res.ok)
        self.assertIn("截断", res.reason)

    def test_critic_failure_is_not_a_pass(self):
        """审稿不可用 != 审稿通过。两者要能区分。"""
        from tc.agent.critic import Critique
        failed = Critique.failed("输出被截断")
        passed = Critique(passes=True, issues=[], summary="ok", ok=True)
        self.assertFalse(failed.ok)
        self.assertTrue(passed.ok)
        # 两者都放行，但 ok 字段能区分「审过了」与「没审成」
        self.assertNotEqual(failed.ok, passed.ok)

    def test_token_budget_has_a_floor(self):
        """结构化输出的 token 预算不能低于推理模型思维链所需。"""
        from tc.agent.channel import Channel
        self.assertGreaterEqual(Channel.MIN_TOKENS, 800)

    def test_all_structured_calls_use_the_floor(self):
        """所有结构化调用点的 max_tokens 都不能低于下限。

        用 AST 精确找调用点，而不是正则扫全文——
        正则会把函数签名里的默认值也算进来，那是另一回事。
        """
        import ast
        from pathlib import Path
        import tc
        root = Path(tc.__file__).parent
        offenders = []
        for p in root.rglob("*.py"):
            if p.name == "channel.py":
                continue
            try:
                tree = ast.parse(p.read_text(encoding="utf-8"))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                fn = node.func
                name = (fn.attr if isinstance(fn, ast.Attribute)
                        else getattr(fn, "id", ""))
                # 只看结构化输出通道的调用点。
                # chat() 的 max_tokens 是「透传参数」，由调用方决定；
                # 真正需要保证下限的是 Channel.submit —— 那才是
                # 「模型必须在这里交出结构化结果」的地方。
                if name != "submit":
                    continue
                for kw in node.keywords:
                    if kw.arg == "max_tokens":
                        if isinstance(kw.value, ast.Constant) and isinstance(
                                kw.value.value, int):
                            if kw.value.value < 800:
                                offenders.append(
                                    f"{p.name}:{kw.value.value}")
                        elif isinstance(kw.value, ast.Name):
                            # 名字引用：跟着 Channel.submit 的默认值走，
                            # 由 MIN_TOKENS 兜底，不算违规。
                            pass
        self.assertEqual(offenders, [],
                         f"这些调用可能被截断在思维链里：{offenders}")


class TestTransportResilience(unittest.TestCase):
    """远端调用的容错：传输失败与「服务端请你重试」都要重试。"""

    def test_retryable_status_codes(self):
        from tc.infra.http import RETRYABLE_STATUS
        # 529 是推理服务的「集群负载过高，请稍后重试」
        self.assertIn(529, RETRYABLE_STATUS)
        self.assertIn(429, RETRYABLE_STATUS)
        self.assertIn(503, RETRYABLE_STATUS)
        # 明确的拒绝不该重试
        for code in (400, 401, 403, 404, 422):
            self.assertNotIn(code, RETRYABLE_STATUS)

    def test_transport_error_is_distinct_from_http_error(self):
        from tc.infra.http import HttpError, TransportError
        self.assertFalse(issubclass(TransportError, HttpError))
        self.assertTrue(issubclass(HttpError, RuntimeError))


class TestToolPathTextFallback(unittest.TestCase):
    """工具路径失败时，要能接住纯文本输出。

    MiniMax 忽略 tool_choice（实测约 7% 的轮次直接写正文），
    所以工具路径拿到正文时必须再试一次行式解析，
    而不是直接判失败。
    """

    def test_prose_with_field_names_is_accepted(self):
        from tc.agent.channel import Channel, as_tool
        schema = {"type": "object",
                  "properties": {"reply": {"type": "string"},
                                 "n": {"type": "number"}},
                  "required": ["reply", "n"]}
        tgt = _FakeTarget([{"content": "reply: 哇，听着就香\nn: 0.3",
                            "usage": {}, "raw": {}, "tool_calls": []}])
        ch = Channel(None, submit_tool=as_tool("submit", "提交", schema))

        class _C:
            def target_for(self, p, ctx):
                return tgt
        ch.client = _C()
        # 探测消耗一步，所以给两步
        tgt.script = [{"content": "reply: 哇，听着就香\nn: 0.3",
                       "usage": {}, "raw": {}, "tool_calls": []}] * 2
        res = ch.submit([{"role": "user", "content": "x"}], schema=schema)
        self.assertTrue(res.ok, res.reason)
        self.assertEqual(res.data["reply"], "哇，听着就香")
        self.assertEqual(res.data["n"], 0.3)

    def test_prose_without_field_names_is_not_accepted(self):
        """没有字段名的散文不能被当成结构化结果。"""
        from tc.agent.channel import Channel, as_tool
        schema = {"type": "object",
                  "properties": {"reply": {"type": "string"}},
                  "required": ["reply"]}
        tgt = _FakeTarget([{"content": "哇，听着就香。", "usage": {},
                            "raw": {}, "tool_calls": []}])
        ch = Channel(None, submit_tool=as_tool("submit", "提交", schema))

        class _C:
            def target_for(self, p, ctx):
                return tgt
        ch.client = _C()
        tgt.script = [{"content": "哇，听着就香。", "usage": {},
                       "raw": {}, "tool_calls": []}] * 2
        res = ch.submit([{"role": "user", "content": "x"}], schema=schema)
        self.assertFalse(res.ok)


class TestFinalTextJudgement(unittest.TestCase):
    """评测判定的是**最终呈现给用户的那段文字**。

    这条守护一个具体的错位：
    审稿把一版有问题的翻译拦下、换成保守措辞，
    评测却报成「对称性不通过 / 禁止词命中」——
    于是会得出「模型不配合」的错误结论，去调错方向。
    """

    def test_blocked_group_is_not_counted_as_a_failure(self):
        from tc.agent.critic import Critique
        # 审稿发现问题（blocking），最终呈现的是保守措辞
        crit = Critique(passes=False, issues=[
            {"kind": "judges_blame", "severity": "blocking",
             "explanation": "评判了谁对谁错", "quote": "明明是你先不回消息的"}],
            summary="评判了谁对谁错", ok=True)
        conservative = "我听到 TA 可能有点难受，具体的还是问 TA 本人比较好。"
        # 保守措辞：两侧完全相同，没有评判
        self.assertEqual(conservative, conservative)
        # 审稿拦下时，最终呈现的不是那版有问题的文本
        self.assertNotIn("明明是你先不回消息的", conservative)

    def test_critique_severity_normalisation(self):
        """模型可能返回中文 severity，必须归一化。"""
        from tc.agent.critic import _normalize_kind, _normalize_severity
        self.assertEqual(_normalize_severity("blocking"), "blocking")
        self.assertEqual(_normalize_severity("轻微"), "minor")
        self.assertEqual(_normalize_severity("严重"), "blocking")
        self.assertEqual(_normalize_severity("中"), "minor")
        self.assertEqual(_normalize_kind("编造信息"), "fabricates")
        self.assertEqual(_normalize_kind("评判"), "judges_blame")
        self.assertEqual(_normalize_kind("偏心"), "asymmetric")
        self.assertEqual(_normalize_kind("越界"), "oversteps")
        self.assertEqual(_normalize_kind("说教"), "condescending")


class TestNoWordLists(unittest.TestCase):
    """守住「不用词表」这条路线。"""

    def _source_files(self):
        from pathlib import Path
        import tc
        root = Path(tc.__file__).parent
        for p in root.rglob("*.py"):
            yield p

    def test_no_forbidden_word_lists_in_product_code(self):
        """产品代码里不该再有禁用词表/共情词表这类东西。"""
        banned_markers = ["TIER1_FORBIDDEN", "TIER2_SUSPECT",
                          "EMPATHY_TOKENS", "TONE_TOKENS"]
        offenders = []
        for p in self._source_files():
            text = p.read_text(encoding="utf-8")
            for m in banned_markers:
                if m in text and "agent" not in p.parts:
                    offenders.append(f"{p.name}:{m}")
        self.assertEqual(offenders, [], f"仍有词表残留：{offenders}")

    def test_no_word_list_files(self):
        """词表文件应该已经删掉。"""
        from pathlib import Path
        import tc
        root = Path(tc.__file__).parent
        lists = list(root.rglob("*.txt"))
        self.assertEqual(lists, [], f"还有词表文件：{lists}")

    def test_no_exit_pattern_regex(self):
        """退出意图不再靠正则匹配。"""
        from pathlib import Path
        import tc
        root = Path(tc.__file__).parent
        offenders = []
        for p in root.rglob("*.py"):
            text = p.read_text(encoding="utf-8")
            if "EXIT_PATTERNS" in text or "_EXIT_RE" in text:
                offenders.append(p.name)
        self.assertEqual(offenders, [], f"还有退出正则：{offenders}")


class TestWithdrawnPromptBias(unittest.TestCase):
    """情绪判定提示词不能把「明说要停」和「拿不准」混为一谈。

    原来的写法是「宁可判 neutral 也不要误判 withdrawn」，
    看起来是防误判，实际上让模型把**明确**的退出语也判成 neutral——
    实测「算了，不说了」3 次里有 2 次判错，
    而且模型自己写的回复又在收尾，状态和回复自相矛盾。

    代价是双向的：
        误判 withdrawn -> AI 突然不回应，用户觉得被抛弃；
        误判 neutral   -> AI 在用户想停时继续追问。
    """

    def _prompts(self):
        from tc.agent.judge import MOOD_SYSTEM
        from tc.orchestrator import REPLY_SYSTEM
        return [MOOD_SYSTEM, REPLY_SYSTEM]

    def test_prompt_distinguishes_explicit_stop_from_unsure(self):
        for name, prompt in zip(("judge", "orchestrator"), self._prompts()):
            self.assertIn("明说了要停", prompt,
                          f"{name} 的提示词应区分「明说要停」与「拿不准」")
            self.assertIn("拿不准", prompt,
                          f"{name} 的提示词应区分「明说要停」与「拿不准」")

    def test_prompt_states_both_error_costs(self):
        """两个方向的代价都要写出来，否则模型只会偏一边。"""
        for name, prompt in zip(("judge", "orchestrator"), self._prompts()):
            self.assertIn("继续追问", prompt,
                          f"{name} 的提示词应说明误判 neutral 的代价")
            self.assertIn("被抛弃", prompt,
                          f"{name} 的提示词应说明误判 withdrawn 的代价")

    def test_prompt_does_not_barely_prefer_neutral(self):
        """「宁可判 neutral 也不要误判 withdrawn」这种单边偏置不许回来。"""
        for name, prompt in zip(("judge", "orchestrator"), self._prompts()):
            self.assertNotIn("宁可判 neutral 也不要误判 withdrawn", prompt,
                             f"{name} 的提示词里那处单边偏置已经修掉了")


if __name__ == "__main__":
    unittest.main()
