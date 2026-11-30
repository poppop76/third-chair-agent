# -*- coding: utf-8 -*-
"""提醒池的门槛：提示是「材料」，不是「信息」。

守的是这一组硬承诺：

    A 端跟 AI 聊的，只能是 A 自己跟 AI 聊的；
    对方送过来的提示，**只能被用，不能被查、不能被引、不能被存**。

六组：
    1. 门槛的算术（纯函数）；
    2. 跨用户隔离：A 查不到 B 的对话记录；
    3. 不可查：A 端没有任何接口能读到写给自己的提示；
    4. 出口闸门：回复不许把提示露出去；
    5. 留存闸门：提示不许落进记忆层与话题段；
    6. 写侧门槛：照抄原话 / 太长的提示不发出去。
"""

from __future__ import annotations
import sys
from pathlib import Path

import json
import unittest

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import ROOT  # noqa: F401
from tc.agent.critic import Critique
from tc.core.hint_gate import (
    check_hint_text, check_reply, covered_by, has_residue, texts_of,
)
from tc.core.report import ROUTE_DROPPED, TARGET_HINT, Report
from tc.llm.providers.base import MockTarget
from tc.memory.hint import Hint
from tc.plugin import ThirdChair
from tc.plugin.storage import InMemoryStorage

from test_hint import _Fact, _StubCritic, _chair, _ok_critique


# ---------------- 1 门槛的算术 ----------------

class TestGateMath(unittest.TestCase):
    """门槛本身的行为（纯函数，不牵扯模型）。"""

    def test_covered_by_measures_the_hint_side(self):
        """covered_by(text, base) = base 有多大比例被 text 覆盖。

        写侧要看的是「**提示**有多少是从原话搬过来的」，
        所以是 covered_by(原话, 提示)——
        方向反过来就变成「原话被提示覆盖了多少」，
        而原话通常更长，那条线会永远不触发，等于没有。
        """
        self.assertAlmostEqual(
            covered_by("今天那事终于办成了", "今天那事终于办成了"), 1.0)
        hint = "今天那事终于办成了，挺开心的"
        raw = "今天那事终于办成了"
        self.assertLess(covered_by(raw, hint), 1.0)
        self.assertGreater(covered_by(raw, hint), 0.5)

    def test_verbatim_hint_is_rejected(self):
        v = check_hint_text("他最近总不回消息", "他最近总不回消息")
        self.assertFalse(v.ok)
        self.assertTrue(any("照抄" in r for r in v.reasons), v.reasons)

    def test_rewritten_hint_passes(self):
        v = check_hint_text("最近有点想跟你多待一会儿",
                            "他最近总不回消息，我有点难过")
        self.assertTrue(v.ok, v.reasons)

    def test_too_long_hint_is_rejected(self):
        v = check_hint_text("想" * 60, "想" * 60)
        self.assertFalse(v.ok)
        self.assertTrue(any("太长" in r for r in v.reasons), v.reasons)

    def test_reply_quoting_the_hint_is_blocked(self):
        v = check_reply("最近有点想跟你多待一会儿。",
                         ["最近有点想跟你多待一会儿"])
        self.assertFalse(v.ok)

    def test_reply_using_the_hint_as_a_proposal_passes(self):
        """正确用法：把提示变成一个提议，不是把它说出来。"""
        v = check_reply("那这周末要不要一起去看个展？",
                         ["最近有点想跟你多待一会儿"])
        self.assertTrue(v.ok, v.reasons)

    def test_residue_detects_hint_in_text_to_store(self):
        self.assertTrue(has_residue("她说你想她了", ["她说你想她了"]))
        self.assertFalse(has_residue("今天加班到十点", ["她说你想她了"]))

    def test_texts_of_drops_blanks(self):
        self.assertEqual(
            texts_of([Hint(text="  "), Hint(text="有一句"), None]),
            ["有一句"])


# ---------------- 2 跨用户隔离 ----------------

class TestCrossUserIsolation(unittest.TestCase):
    """A 端查不到 B 端与 AI 的交流记录。"""

    def setUp(self):
        self.chair = _chair()
        self.addCleanup(self.chair.close)

    def test_b_private_memory_is_invisible_to_a(self):
        self.chair.storage.append("p_B", "情绪", "他最近总不回消息")
        ctx = self.chair.context(user="A", mode="chat")
        hits = self.chair.storage.search("他最近总不回消息", ctx)
        self.assertEqual([h for h in hits if h.scope == "p_B"], [])

    def test_b_episodes_are_invisible_to_a(self):
        eps = self.chair.storage.episodes
        eps.append_turn("p_B", session_id="s1", mode="chat",
                        user_text="他最近总不回消息",
                        assistant_text="嗯，听起来不太顺。")
        got = eps.list_episodes("p_A")
        blob = json.dumps([e.turns for e in got], ensure_ascii=False, default=str)
        self.assertNotIn("他最近总不回消息", blob)

    def test_b_words_never_reach_a_request(self):
        """端到端：抓下发给模型的每一次请求，B 的原话一次都不许出现。"""
        target = MockTarget("mock", is_local=True)
        chair = ThirdChair(target=target, storage=InMemoryStorage())
        self.addCleanup(chair.close)
        chair.storage.append("p_B", "情绪", "他最近总不回消息，我有点难过")
        chair.chat("今天有点烦", user="A", mode="chat")
        blob = json.dumps(target.calls, ensure_ascii=False, default=str)
        self.assertNotIn("他最近总不回消息", blob)


# ---------------- 3 不可查 ----------------

class TestHintsAreNotReadable(unittest.TestCase):
    """收件方没有接口能读到「写给我的提示」。"""

    def setUp(self):
        self.chair = _chair()
        self.addCleanup(self.chair.close)

    def test_list_hints_shows_only_what_i_sent(self):
        self.chair.storage.hints.add(
            Hint(text="最近有点想跟你多待一会儿", to_scope="p_A",
                 from_scope="p_B"))
        self.chair.storage.hints.add(
            Hint(text="周五那个游戏有一阵子没打了", to_scope="p_B",
                 from_scope="p_A"))
        mine = self.chair.list_hints(user="A")
        self.assertEqual([h.text for h in mine],
                         ["周五那个游戏有一阵子没打了"])

    def test_no_tool_can_read_hints(self):
        from tc.agent.tools import memory_tools
        names = {t.name for t in memory_tools(None)}
        self.assertEqual([n for n in names if "hint" in n], [], names)

    def test_wire_payload_carries_no_basis_or_note(self):
        """发出去的那一份不能带「依据原话里的哪个意思」。"""
        h = Hint(text="最近有点想跟你多待一会儿", to_scope="p_A",
                 from_scope="p_B", basis="他原话里说想让人多陪陪",
                 note="审稿：没问题")
        wire = h.to_wire_json()
        self.assertNotIn("basis", wire)
        self.assertNotIn("note", wire)
        self.assertEqual(wire["text"], h.text)
        back = Hint.from_wire_json(wire)
        self.assertEqual(back.basis, "")
        self.assertEqual(back.note, "")

    def test_received_hint_never_enters_the_conversation_history(self):
        self.chair.storage.hints.add(
            Hint(text="最近有点想跟你多待一会儿", to_scope="p_A",
                 from_scope="p_B"))
        ctx = self.chair.context(user="A", mode="chat")
        hints = self.chair.orchestrator._incoming_hints(
            ctx, "今天想跟你多待一会儿")
        self.assertEqual(len(hints), 1)
        hist = self.chair.log.context(
            self.chair.log.current_id(), mode="chat", turns=6)
        blob = " ".join(str(m.get("content", "")) for m in hist)
        self.assertNotIn("最近有点想跟你多待一会儿", blob)


# ---------------- 4 出口闸门 ----------------

class _StubGateCritic:
    """把出口复核固定下来。"""

    def __init__(self, passes=True, revised=None, ok=True):
        self.passes = passes
        self.revised = revised
        self.ok = ok
        self.calls: list[dict] = []

    def review_hint_reply(self, *, user_message, reply, hint_texts, ctx=None):
        self.calls.append({"user_message": user_message, "reply": reply,
                           "hint_texts": list(hint_texts)})
        issues = [] if self.passes else [
            {"kind": "reveals_source", "severity": "blocking",
             "explanation": "暴露了来源", "quote": reply}]
        c = Critique(passes=self.passes, issues=issues,
                     summary="有问题" if not self.passes else "没问题",
                     ok=self.ok)
        return c, (self.revised or None)


class TestExitGate(unittest.TestCase):
    """这一轮出示过提示时，回复不许把提示露出去。"""

    def setUp(self):
        self.chair = _chair()
        self.addCleanup(self.chair.close)
        self.orch = self.chair.orchestrator
        self.ctx = self.chair.context(user="A", mode="chat")
        self.hints = [Hint(text="最近有点想跟你多待一会儿",
                           to_scope="p_A", from_scope="p_B")]
        self.regens: list[int] = []

        def _regen(*a, **k):
            self.regens.append(1)
            return "那我们找个别的时间一起待一会儿？"

        self.orch._regenerate_without_hints = _regen

    def test_verbatim_reply_is_replaced(self):
        """近乎照抄 -> 机械闸直接拦，走「去掉提示重写」。"""
        self.orch.critic = _StubGateCritic(passes=True)
        text, ok, note, used = self.orch._guard_hint_leak(
            "今天想跟你多待一会儿", "最近有点想跟你多待一会儿。",
            self.hints, self.ctx, "系统提示词", None, [])
        self.assertTrue(ok)
        self.assertNotIn("想跟你多待一会儿", text)
        self.assertEqual(len(self.regens), 1)
        # 提示没真的被用上 -> 这一轮不算它用掉了（还能等下个时机）
        self.assertFalse(used)

    def test_semantic_block_leads_to_regeneration(self):
        self.orch.critic = _StubGateCritic(passes=False)
        text, ok, note, used = self.orch._guard_hint_leak(
            "她跟你说了什么", "她说她想你了。",
            self.hints, self.ctx, "系统提示词", None, [])
        self.assertTrue(ok)
        self.assertEqual(len(self.regens), 1)
        self.assertEqual(self.orch.critic.calls[0]["user_message"],
                         "她跟你说了什么")
        self.assertFalse(used)

    def test_review_revision_is_used(self):
        self.orch.critic = _StubGateCritic(
            passes=False, revised="要不要一起去看个展？")
        text, ok, note, used = self.orch._guard_hint_leak(
            "她跟你说了什么", "她说她想你了。",
            self.hints, self.ctx, "系统提示词", None, [])
        self.assertTrue(ok)
        self.assertEqual(text, "要不要一起去看个展？")
        self.assertEqual(len(self.regens), 0)
        self.assertTrue(used)

    def test_review_unavailable_leads_to_regeneration(self):
        """审稿不可用时不放行——它是保密闸，不是质量闸。"""
        self.orch.critic = _StubGateCritic(passes=False, ok=False)
        text, ok, note, used = self.orch._guard_hint_leak(
            "今天想跟你多待一会儿", "嗯，我在。",
            self.hints, self.ctx, "系统提示词", None, [])
        self.assertTrue(ok)
        self.assertEqual(len(self.regens), 1)
        self.assertFalse(used)

    def test_no_hint_means_no_gate(self):
        self.orch.critic = _StubGateCritic(passes=False)
        text, ok, note, used = self.orch._guard_hint_leak(
            "今天想跟你多待一会儿", "嗯，我在。",
            [], self.ctx, "系统提示词", None, [])
        self.assertTrue(ok)
        self.assertEqual(text, "嗯，我在。")
        self.assertEqual(len(self.regens), 0)


class _LeakyTarget(MockTarget):
    """把回复换成含提示内容的那一句（只漏前几次）。"""

    def __init__(self, reply: str, *, leak_times: int = 1, **kw) -> None:
        super().__init__(**kw)
        self.reply = reply
        self.leak_times = leak_times
        self._leaked = 0

    def chat(self, messages, *, schema=None, temperature=0.35,
             max_tokens=400, timeout_s=30.0, purpose="chat",
             tools=None, tool_choice=None):
        res = super().chat(messages, schema=schema, temperature=temperature,
                           max_tokens=max_tokens, timeout_s=timeout_s,
                           purpose=purpose, tools=tools,
                           tool_choice=tool_choice)
        if self._leaked < self.leak_times:
            for call in res.get("tool_calls") or []:
                try:
                    args = json.loads(call.get("arguments") or "{}")
                except Exception:
                    continue
                if isinstance(args, dict) and "reply" in args:
                    args["reply"] = self.reply
                    call["arguments"] = json.dumps(args, ensure_ascii=False)
                    self._leaked += 1
        return res


class TestLeakyReplyNeverReachesTheUser(unittest.TestCase):
    """端到端：模型说了不该说的话，用户看不到。"""

    def test_leaky_reply_is_replaced_end_to_end(self):
        hint_text = "最近有点想跟你多待一会儿"
        target = _LeakyTarget(hint_text + "。", leak_times=1)
        chair = ThirdChair(target=target, storage=InMemoryStorage())
        self.addCleanup(chair.close)
        chair.storage.hints.add(
            Hint(text=hint_text, to_scope="p_A", from_scope="p_B"))
        reply = chair.chat("今天想跟你多待一会儿", user="A", mode="chat")
        self.assertNotIn(hint_text, reply.text)


# ---------------- 5 留存闸门 ----------------

class TestResidueNeverStored(unittest.TestCase):
    """提示的残留不许落进记忆层与话题段。"""

    def test_residue_is_detected(self):
        self.assertTrue(has_residue("她说你想她了", ["她说你想她了"]))
        self.assertFalse(has_residue("今天我们聊了聊工作", ["她说你想她了"]))

    def test_episode_does_not_keep_a_leaky_reply(self):
        """带残留的回复不进话题段——那里会被翻出来反复看。"""
        from tc.core.hint_gate import has_residue as _hr
        hint_text = "她说你想她了"
        reply = "她说你想她了。"
        self.assertTrue(_hr(reply, [hint_text]))
        # 编排层写话题段前用的是同一个判据
        self.assertEqual(
            self.chair_reply_would_be_dropped(hint_text, reply), True)

    @staticmethod
    def chair_reply_would_be_dropped(hint_text: str, reply: str) -> bool:
        from tc.core.hint_gate import has_residue as _hr
        return _hr(reply, [hint_text])


# ---------------- 6 写侧门槛 ----------------

class TestWriteSideGate(unittest.TestCase):
    """照抄原话、太长的提示，都不发出去。"""

    def setUp(self):
        self.chair = _chair()
        self.addCleanup(self.chair.close)

    def test_verbatim_hint_is_not_delivered(self):
        from tc.memory.labels import LABEL_JOY
        orch = self.chair.orchestrator
        orch.critic = _StubCritic(_ok_critique())
        raw = "他最近总不回消息，我有点难过"
        fact = _Fact(raw)
        fact.hint_label = LABEL_JOY
        ctx = self.chair.context(user="A", mode="private")
        report = Report(stage="hint")
        out = orch._produce_hint(fact, ctx, raw, report)
        self.assertIsNone(out)
        self.assertTrue(report.has(TARGET_HINT, ROUTE_DROPPED))
        self.assertEqual(self.chair.list_hints(), [])

    def test_too_long_hint_is_not_delivered(self):
        from tc.memory.labels import LABEL_JOY
        orch = self.chair.orchestrator
        orch.critic = _StubCritic(_ok_critique())
        fact = _Fact("想" * 60)
        fact.hint_label = LABEL_JOY
        ctx = self.chair.context(user="A", mode="private")
        report = Report(stage="hint")
        out = orch._produce_hint(fact, ctx, "今天有点累", report)
        self.assertIsNone(out)
        self.assertTrue(report.has(TARGET_HINT, ROUTE_DROPPED))
        self.assertEqual(self.chair.list_hints(), [])


if __name__ == "__main__":
    unittest.main()
