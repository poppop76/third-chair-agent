# -*- coding: utf-8 -*-
"""隐蔽提示（hint）这一组用例。

守的是新定位里最要紧、也最危险的一条链：

    私下说的话 -> 模型改写 -> **审稿** -> 投递 -> 对方那边只进 AI 内部

以及三条禁令：
    1. **提示不是转达**——对方看不到提示本身，只由他的 AI 自然地提一句；
    2. **审稿不过就不发**（照抄 / 指明来源 / 施压 / 评判）；
    3. **方向不能反**——A 收 inbox_A，B 收 inbox_B。
"""

from __future__ import annotations
import sys
from pathlib import Path

import unittest

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import ROOT  # noqa: F401  （把 src/ 放进 sys.path）
from tc.agent.critic import Critique
from tc.core.observe import KIND_HINT, OBSERVED
from tc.core.report import (
    ROUTE_ACCEPTED, ROUTE_DROPPED, ROUTE_PENDING, STATUS_READY,
    STATUS_WAITING, TARGET_HINT, Report,
)
from tc.llm.providers.base import MockTarget
from tc.memory.hint import (
    COOLDOWN_MINUTES, STATUS_READY as HINT_READY, STATUS_USED,
    Hint, HintPool, hint_block,
)
from tc.plugin import ThirdChair
from tc.plugin.storage import InMemoryStorage


class _Fact:
    """假的记忆判定结果。"""

    def __init__(self, hint: str = "", label: str = ""):
        self.hint_for_partner = hint
        # 默认给一个类别（「想让对方陪」是最常见的一类）。
        # 不给的话会走「缺类别 -> 改写器补定类别」那条路，
        # 那条路由单独的用例守着。
        if not label:
            from tc.memory.labels import LABEL_NEEDS_COMPANION
            label = LABEL_NEEDS_COMPANION
        self.hint_label = label
        self.topic = []
        self.impression = ""
        self.impression_key = ""
        self.impression_deny = False
        self.worth = True
        self.content = "随手记一句"
        self.type = "事件"
        self.subject = ""
        self.promote = False
        self.reason = ""
        self.event_date = ""
        self.ok = True


class _StubWriter:
    """把改写器固定下来。

    改写器是模型调用（真实模型另测），
    这里只测**编排层在改写结果面前的行为**。
    """

    def __init__(self, text: str = "", ok: bool = True, label: str = ""):
        self.text = text
        self.ok = ok
        self.label = label
        self.calls: list[dict] = []

    def write(self, *, topic: str, raw: str, label: str = "",
              shared=None, ctx=None):
        self.calls.append({"topic": topic, "raw": raw, "label": label,
                           "shared": list(shared or [])})
        if not self.ok:
            return _Draft("", False, "写不出来", "")
        return _Draft(self.text, True, "", label or self.label)


class _Draft:
    def __init__(self, text: str = "", ok: bool = False, reason: str = "",
                 label: str = ""):
        self.text = text
        self.ok = ok
        self.reason = reason
        self.label = label


class _SeqCritic:
    """按顺序返回不同的审稿结果。"""

    def __init__(self, results):
        self.results = list(results)
        self.i = 0

    def critique_relay(self, **kw):
        r = self.results[min(self.i, len(self.results) - 1)]
        self.i += 1
        return r

    def critique_hint(self, **kw):
        return self.critique_relay(**kw)


class _StubCritic:
    """把审稿结果固定下来。

    审稿本身是模型调用（真实模型另测），
    这里只测**编排层在审稿结果面前的行为**。
    """

    def __init__(self, result: Critique):
        self.result = result
        self.calls: list[dict] = []

    def critique_relay(self, **kw):
        self.calls.append(kw)
        return self.result

    def critique_hint(self, **kw):
        self.calls.append(kw)
        return self.result


def _ok_critique() -> Critique:
    return Critique(passes=True, issues=[], summary="没问题", ok=True)


def _bad_critique(kind: str = "copies_original") -> Critique:
    return Critique(passes=False,
                    issues=[{"kind": kind, "severity": "blocking",
                             "explanation": "有问题", "quote": "片段"}],
                    summary="有问题", ok=True)


def _chair() -> ThirdChair:
    return ThirdChair(target=MockTarget("mock", is_local=True),
                      storage=InMemoryStorage())


class TestHintPool(unittest.TestCase):
    """提示池：相关性、冷却、一次一件事、方向不能反。"""

    def setUp(self):
        self.pool = HintPool()

    def _add(self, text: str, scope: str = "p_B") -> Hint:
        return self.pool.add(Hint(text=text, to_scope=scope, from_scope="p_A"))

    def test_pick_needs_relevance(self):
        h = self._add("最近有点想跟你多待一会儿")
        got = self.pool.pick("p_B", "今天想跟你多待一会儿")
        self.assertEqual([x.id for x in got], [h.id])

    def test_irrelevant_hint_is_not_picked(self):
        self._add("最近有点想跟你多待一会儿")
        self.assertEqual(self.pool.pick("p_B", "今天加班到十点"), [])

    def test_irrelevant_hint_is_not_consumed(self):
        """不相关的不消耗——它要留着等下一个合适的时机。"""
        h = self._add("最近有点想跟你多待一会儿")
        self.pool.pick("p_B", "今天加班到十点")
        got = self.pool.pick("p_B", "今天想跟你多待一会儿")
        self.assertEqual([x.id for x in got], [h.id])

    def test_other_scope_is_invisible(self):
        """发给 A 的提示，B 看不到。"""
        self._add("最近有点想跟你多待一会儿", scope="p_A")
        self.assertEqual(self.pool.pick("p_B", "最近有点想跟你多待一会儿"), [])

    def test_mark_used_marks_it_used(self):
        h = self._add("最近有点想跟你多待一会儿")
        self.pool.mark_used("p_B", h.id)
        got = self.pool.list("p_B")
        self.assertEqual(got[0].status, STATUS_USED)
        self.assertEqual(got[0].used_count, 1)

    def test_used_hint_is_not_picked_again(self):
        """一条提示只在一个合适的时机用一次。"""
        h = self._add("最近有点想跟你多待一会儿")
        self.pool.mark_used("p_B", h.id)
        self.assertEqual(self.pool.pick("p_B", "想跟你多待一会儿"), [])

    def test_cooldown_blocks_recent_use(self):
        """刚用过的短时间内不再用（冷却）。"""
        h = self._add("最近有点想跟你多待一会儿")
        h.status = HINT_READY
        self.pool._mem["p_B"][h.id] = h
        # 手动把 last_used_at 挪到刚刚之前
        from datetime import datetime, timedelta, timezone
        h.last_used_at = (datetime.now(timezone.utc)
                           - timedelta(minutes=COOLDOWN_MINUTES - 5)).isoformat()
        self.pool._mem["p_B"][h.id] = h
        self.assertEqual(self.pool.pick("p_B", "想跟你多待一会儿"), [])

    def test_delete_removes_it(self):
        h = self._add("最近有点想跟你多待一会儿")
        self.assertTrue(self.pool.delete("p_B", h.id))
        self.assertEqual(self.pool.list("p_B"), [])


class TestHintBlockWording(unittest.TestCase):
    """提示块的措辞是产品级的：堵住两类真实失败。"""

    def setUp(self):
        self.pool = HintPool()

    def test_block_forbids_diagnosing_the_relationship(self):
        """冷启动怪感：B 没说「见面变少」，AI 不能替他下这个判断。"""
        block = hint_block([Hint(text="最近有点想跟你多待一会儿")])
        self.assertIn("下判断", block)

    def test_block_forbids_unmentioned_scenarios(self):
        """「陪我陪」指什么：AI 不能凭空提「见面 / 一起玩 / 通话」。"""
        block = hint_block([Hint(text="最近有点想跟你多待一会儿")])
        self.assertIn("凭空", block)
        self.assertIn("见面", block)

    def test_block_says_it_only_makes_the_offer_warmer(self):
        block = hint_block([Hint(text="最近有点想跟你多待一会儿")])
        self.assertIn("提议", block)

    def test_block_forbids_repeating_the_source(self):
        block = hint_block([Hint(text="最近有点想跟你多待一会儿")])
        self.assertIn("来源", block)


class TestHintBlock(unittest.TestCase):
    """提示块：给模型看的背景要说清「这是什么、怎么用」。"""

    def test_block_says_it_is_background(self):
        block = hint_block([Hint(text="最近有点想跟你多待一会儿")])
        self.assertIn("背景", block)
        self.assertIn("不是", block)

    def test_block_tells_model_not_to_reveal_source(self):
        block = hint_block([Hint(text="最近有点想跟你多待一会儿")])
        self.assertIn("来源", block)

    def test_empty_gives_empty_block(self):
        self.assertEqual(hint_block([]), "")


class TestChannelDirection(unittest.TestCase):
    """方向不能反——这是隐蔽能力的地基。"""

    def setUp(self):
        self.chair = _chair()
        self.addCleanup(self.chair.close)

    def test_a_sends_b_receives(self):
        ch = self.chair.hint_channel
        h = Hint(text="最近有点想跟你多待一会儿", to_scope="p_B",
                 from_scope="p_A")
        ch.send(h)
        got = ch.receive(self.chair.hints, me="B")
        self.assertEqual([x.text for x in got], ["最近有点想跟你多待一会儿"])

    def test_a_does_not_receive_own_hint(self):
        ch = self.chair.hint_channel
        ch.send(Hint(text="给B的", to_scope="p_B", from_scope="p_A"))
        got = ch.receive(self.chair.hints, me="A")
        self.assertEqual(got, [])

    def test_b_does_not_receive_a_to_a(self):
        """B 发给 A 的，B 自己收不到。"""
        ch = self.chair.hint_channel
        ch.send(Hint(text="给A的", to_scope="p_A", from_scope="p_B"))
        got = ch.receive(self.chair.hints, me="B")
        self.assertEqual(got, [])

    def test_receive_is_idempotent(self):
        ch = self.chair.hint_channel
        ch.send(Hint(text="给B的", to_scope="p_B", from_scope="p_A"))
        first = ch.receive(self.chair.hints, me="B")
        second = ch.receive(self.chair.hints, me="B")
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 0)

    def test_switching_user_switches_inbox(self):
        """切身份 = 换收件箱。"""
        ch = self.chair.hint_channel
        ch.me = "A"
        ch.send(Hint(text="给B的", to_scope="p_B", from_scope="p_A"))
        self.assertEqual(ch.receive(self.chair.hints, me="A"), [])
        self.assertEqual(len(ch.receive(self.chair.hints, me="B")), 1)


class TestHintProduction(unittest.TestCase):
    """审稿不过就不发——这条比什么都重要。"""

    def setUp(self):
        self.chair = _chair()
        self.addCleanup(self.chair.close)
        self.orch = self.chair.orchestrator
        self.ctx = self.chair.context(user="A", mode="private")

    def test_copies_original_is_blocked(self):
        self.orch.critic = _StubCritic(_bad_critique("copies_original"))
        report = Report(stage="turn")
        out = self.orch._produce_hint(_Fact("他总不回消息我很失落"),
                                      self.ctx, "他总不回消息我很失落",
                                      report)
        self.assertIsNone(out)
        self.assertTrue(report.has(TARGET_HINT, ROUTE_DROPPED))

    def test_names_source_is_blocked(self):
        self.orch.critic = _StubCritic(_bad_critique("names_source"))
        report = Report(stage="turn")
        out = self.orch._produce_hint(_Fact("她说她想跟你多待一会儿"),
                                      self.ctx, "随便", report)
        self.assertIsNone(out)
        self.assertEqual(self.chair.list_hints(), [])

    def test_clean_hint_is_delivered(self):
        self.orch.critic = _StubCritic(_ok_critique())
        report = Report(stage="turn")
        out = self.orch._produce_hint(_Fact("最近有点想跟你多待一会儿"),
                                      self.ctx, "随便说点什么", report)
        self.assertIsNotNone(out)
        self.assertTrue(report.has(TARGET_HINT, ROUTE_ACCEPTED))
        sent = self.chair.list_hints()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].to_scope, "p_B")

    def test_empty_hint_produces_nothing(self):
        self.orch.critic = _StubCritic(_ok_critique())
        report = Report(stage="turn")
        out = self.orch._produce_hint(_Fact(""), self.ctx, "随便", report)
        self.assertIsNone(out)
        self.assertFalse(report.has(TARGET_HINT))

    def test_mediation_mode_produces_nothing(self):
        """调解是双方在场的现场，不搞隐蔽提醒。"""
        self.orch.critic = _StubCritic(_ok_critique())
        ctx = self.chair.context(user="A", mode="mediation")
        out = self.orch._produce_hint(_Fact("最近有点想跟你多待一会儿"),
                                      ctx, "随便", Report(stage="turn"))
        self.assertIsNone(out)

    def test_critique_failure_passes(self):
        """审稿不可用时放行（审稿是质量闸，不是安全闸）。"""
        self.orch.critic = _StubCritic(Critique.failed("审稿不可用"))
        out = self.orch._produce_hint(_Fact("最近有点想跟你多待一会儿"),
                                      self.ctx, "随便", Report(stage="turn"))
        self.assertIsNotNone(out)

    def test_critique_gets_the_original_utterance(self):
        """审稿要拿到原话——不然查不出「照抄」。"""
        stub = _StubCritic(_ok_critique())
        self.orch.critic = stub
        self.orch._produce_hint(_Fact("最近有点想跟你多待一会儿"),
                                self.ctx, "我原来说的那句话", Report())
        self.assertEqual(stub.calls[0]["raw"], "我原来说的那句话")


class TestObserveMode(unittest.TestCase):
    """观察模式：照常生成、照常审稿，但不投递。"""

    def setUp(self):
        self.chair = _chair()
        self.addCleanup(self.chair.close)
        self.orch = self.chair.orchestrator
        self.ctx = self.chair.context(user="A", mode="private")
        self.orch.critic = _StubCritic(_ok_critique())

    def test_held_hint_is_not_delivered(self):
        self.chair.set_observe(True)
        report = Report(stage="turn")
        out = self.orch._produce_hint(_Fact("最近有点想跟你多待一会儿"),
                                      self.ctx, "随便", report)
        self.assertIsNone(out)
        self.assertTrue(report.has(TARGET_HINT, ROUTE_PENDING))
        self.assertEqual(self.chair.list_hints(), [])
        box = self.chair.list_observed(state=OBSERVED)
        self.assertEqual(len(box), 1)
        self.assertEqual(box[0].kind, KIND_HINT)

    def test_approve_delivers_it(self):
        self.chair.set_observe(True)
        self.orch._produce_hint(_Fact("最近有点想跟你多待一会儿"),
                                self.ctx, "随便", Report(stage="turn"))
        item = self.chair.list_observed(state=OBSERVED)[0]
        self.chair.approve_observed(item.id)
        sent = self.chair.list_hints()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].text, "最近有点想跟你多待一会儿")

    def test_discard_does_not_deliver(self):
        self.chair.set_observe(True)
        self.orch._produce_hint(_Fact("最近有点想跟你多待一会儿"),
                                self.ctx, "随便", Report(stage="turn"))
        item = self.chair.list_observed(state=OBSERVED)[0]
        self.chair.discard_observed(item.id)
        self.assertEqual(self.chair.list_hints(), [])

    def test_observe_off_by_default(self):
        self.assertFalse(self.chair.observe_enabled())


class TestHintRewriteFallback(unittest.TestCase):
    """草稿不过审稿 -> 专门的改写器重写 -> 再审一次。"""

    def setUp(self):
        self.chair = _chair()
        self.addCleanup(self.chair.close)
        self.orch = self.chair.orchestrator
        self.ctx = self.chair.context(user="A", mode="private")

    def test_rejected_draft_is_rewritten(self):
        self.orch.critic = _SeqCritic([_bad_critique("names_source"),
                                       _ok_critique()])
        self.orch.hint_writer = _StubWriter("最近你们好像有点各忙各的")
        out = self.orch._produce_hint(_Fact("对方似乎希望多待在一起"),
                                      self.ctx, "他最近都不怎么理我",
                                      Report())
        self.assertIsNotNone(out)
        self.assertEqual(out.text, "最近你们好像有点各忙各的")
        self.assertEqual(len(self.orch.hint_writer.calls), 1)

    def test_rewritten_hint_is_critiqued_again(self):
        """重写出来的那句也要过审——不然改写器就绕过了闸门。"""
        self.orch.critic = _SeqCritic([_bad_critique("names_source"),
                                       _bad_critique("copies_original")])
        self.orch.hint_writer = _StubWriter("随便一句")
        report = Report()
        out = self.orch._produce_hint(_Fact("对方似乎希望多待在一起"),
                                      self.ctx, "他最近都不怎么理我", report)
        self.assertIsNone(out)
        self.assertTrue(report.has(TARGET_HINT, ROUTE_DROPPED))

    def test_rewrite_failure_drops_it(self):
        self.orch.critic = _StubCritic(_bad_critique())
        self.orch.hint_writer = _StubWriter(ok=False)
        report = Report()
        out = self.orch._produce_hint(_Fact("随便"), self.ctx, "原话", report)
        self.assertIsNone(out)
        self.assertTrue(report.has(TARGET_HINT, ROUTE_DROPPED))

    def test_writer_gets_both_topic_and_raw(self):
        self.orch.critic = _SeqCritic([_bad_critique(), _ok_critique()])
        writer = _StubWriter("干净的提示")
        self.orch.hint_writer = writer
        self.orch._produce_hint(_Fact("大概要围绕的事"), self.ctx,
                                "我私下说的原话", Report())
        self.assertEqual(writer.calls[0]["topic"], "大概要围绕的事")
        self.assertEqual(writer.calls[0]["raw"], "我私下说的原话")


class TestSharedContext(unittest.TestCase):
    """共同记忆是判「陪我陪指什么」的唯一依据。"""

    def setUp(self):
        self.chair = _chair()
        self.addCleanup(self.chair.close)
        self.orch = self.chair.orchestrator

    def test_shared_context_is_empty_when_nothing_shared(self):
        ctx = self.chair.context(user="A", mode="private")
        self.assertEqual(self.orch._shared_context(ctx, "陪我陪"), [])

    def test_shared_context_only_has_shared_items(self):
        """私密层的条目不能当依据——对方不认识它。"""
        chair = self.chair
        chair.memory.remember("我们每周五固定一起打游戏",
                               fact_type="约定", confirmed=True)
        chair.memory.remember("我今天买了杯咖啡",
                               fact_type="事件", confirmed=True)
        ctx = chair.context(user="A", mode="private")
        got = self.orch._shared_context(ctx, "陪我陪")
        self.assertTrue(got)
        self.assertTrue(all("咖啡" not in g for g in got))

    def test_writer_gets_the_shared_context(self):
        self.chair.memory.remember("我们每周五固定一起打游戏",
                                    fact_type="约定", confirmed=True)
        self.orch.critic = _SeqCritic([_bad_critique(), _ok_critique()])
        writer = _StubWriter("干净的提示")
        self.orch.hint_writer = writer
        ctx = self.chair.context(user="A", mode="private")
        self.orch._produce_hint(_Fact("陪我陪"), ctx, "陪我陪", Report())
        self.assertTrue(writer.calls)
        self.assertTrue(any("打游戏" in s for s in writer.calls[0]["shared"]))

    def test_critique_gets_the_shared_context(self):
        self.chair.memory.remember("我们每周五固定一起打游戏",
                                    fact_type="约定", confirmed=True)
        stub = _StubCritic(_ok_critique())
        self.orch.critic = stub
        ctx = self.chair.context(user="A", mode="private")
        self.orch._produce_hint(_Fact("陪我陪"), ctx, "陪我陪", Report())
        self.assertTrue(stub.calls)
        self.assertIn("shared", stub.calls[0])
        self.assertTrue(any("打游戏" in s for s in stub.calls[0]["shared"]))


class TestHintBackground(unittest.TestCase):
    """提示在后台跑——用户的回复不等它。"""

    def setUp(self):
        self.chair = _chair()
        self.addCleanup(self.chair.close)
        self.orch = self.chair.orchestrator
        self.orch.critic = _StubCritic(_ok_critique())

    def test_job_delivers_after_wait(self):
        ctx = self.chair.context(user="A", mode="private")
        self.orch._start_hint_job(_Fact("最近有点想跟你多待一会儿"),
                                  ctx, "原话")
        self.assertTrue(self.orch.wait_for_hints(timeout=5.0))
        self.assertEqual(len(self.chair.list_hints()), 1)

    def test_empty_draft_starts_no_job(self):
        ctx = self.chair.context(user="A", mode="private")
        self.orch._start_hint_job(_Fact(""), ctx, "原话")
        self.assertTrue(self.orch.wait_for_hints(timeout=1.0))
        self.assertEqual(self.chair.list_hints(), [])

    def test_mediation_starts_no_job(self):
        ctx = self.chair.context(user="A", mode="mediation")
        self.orch._start_hint_job(_Fact("最近有点想跟你多待一会儿"),
                                  ctx, "原话")
        self.assertTrue(self.orch.wait_for_hints(timeout=1.0))
        self.assertEqual(self.chair.list_hints(), [])


class TestOffTopic(unittest.TestCase):
    """提示只能讲「他们俩之间」的事——不能讲「说话的人自己的事」。

    这是实测查出来的**跨用户泄露**：
    A 跟 AI 抱怨「今天被领导当众骂了」，AI 生成了一条提示
    「最近工作上遇到了一次当众的批评」。
    B 的 AI 读到它，转头对 B 说「是在想工作那边的事吗」——
    B 会问「你怎么知道工作上出事了」。
    """

    def test_off_topic_is_a_known_kind(self):
        from tc.agent.critic import _normalize_hint_kind
        self.assertEqual(_normalize_hint_kind("off_topic"), "off_topic")

    def test_critique_schema_has_off_topic(self):
        from tc.agent.critic import HINT_CRITIQUE_SCHEMA
        kinds = HINT_CRITIQUE_SCHEMA["properties"]["issues"]["items"][
            "properties"]["kind"]["enum"]
        self.assertIn("off_topic", kinds)

    def test_critique_system_forbids_private_affairs(self):
        from tc.agent.critic import HINT_CRITIQUE_SYSTEM
        self.assertIn("off_topic", HINT_CRITIQUE_SYSTEM)
        self.assertIn("标签", HINT_CRITIQUE_SYSTEM)
        self.assertIn("只能留状态", HINT_CRITIQUE_SYSTEM)

    def test_writer_prompt_forbids_private_affairs(self):
        from tc.agent.hint_writer import _LABEL_RULES
        from tc.memory.labels import LABEL_SELF_SETBACK
        rule = _LABEL_RULES[LABEL_SELF_SETBACK]
        self.assertIn("只写状态", rule)
        self.assertIn("不许出现", rule)

    def test_block_forbids_bring_up_private_topics(self):
        """提示块也要说清楚：不要把提示里的私事拐到用户身上。"""
        block = hint_block([Hint(text="最近工作上遇到了一次批评")])
        self.assertIn("不要复述", block)


class TestUsedHintFeedback(unittest.TestCase):
    """「用没用上」由模型回报——没用上就不能把提示烧掉。"""

    def test_reply_schema_has_used_hint(self):
        from tc.orchestrator import REPLY_SCHEMA
        self.assertIn("used_hint", REPLY_SCHEMA["properties"])

    def test_schema_field_is_not_required(self):
        """不能是必填——模型走散文路径时不会给，缺了按 false 处理。"""
        from tc.orchestrator import REPLY_SCHEMA
        self.assertNotIn("used_hint", REPLY_SCHEMA.get("required", []))

    def test_mark_shown_keeps_the_hint_alive(self):
        pool = HintPool()
        h = pool.add(Hint(text="最近有点想跟你多待一会儿", to_scope="p_B",
                          from_scope="p_A"))
        pool.mark_shown("p_B", h.id)
        got = pool.list("p_B")[0]
        self.assertEqual(got.status, STATUS_READY)
        self.assertTrue(got.last_shown_at)

    def test_shown_hint_enters_cooldown(self):
        pool = HintPool()
        h = pool.add(Hint(text="最近有点想跟你多待一会儿", to_scope="p_B",
                          from_scope="p_A"))
        pool.mark_shown("p_B", h.id)
        self.assertEqual(pool.pick("p_B", "想跟你多待一会儿"), [])

    def test_mark_used_retires_the_hint(self):
        pool = HintPool()
        h = pool.add(Hint(text="最近有点想跟你多待一会儿", to_scope="p_B",
                          from_scope="p_A"))
        pool.mark_used("p_B", h.id)
        self.assertEqual(pool.list("p_B")[0].status, STATUS_USED)


class TestHintCritiqueKinds(unittest.TestCase):
    """审稿要能查出两类新问题。"""

    def test_diagnosis_is_blocked(self):
        """对两人关系下判断 = 冷启动怪感的根源。"""
        from tc.agent.critic import _normalize_hint_kind
        self.assertEqual(_normalize_hint_kind("diagnoses"), "diagnoses")
        self.assertEqual(_normalize_hint_kind("对关系下了判断"), "diagnoses")

    def test_invention_is_blocked(self):
        """编造原话里没有的场景 = 把「陪我陪」的歧义猜死。"""
        from tc.agent.critic import _normalize_hint_kind
        self.assertEqual(_normalize_hint_kind("invents"), "invents")
        self.assertEqual(_normalize_hint_kind("凭空提到"), "invents")

    def test_critique_hint_accepts_shared_context(self):
        """审稿要拿到共同记忆，才判得出「这个场景有没有出处」。"""
        import inspect
        from tc.agent.critic import Critic
        sig = inspect.signature(Critic.critique_hint)
        self.assertIn("shared", sig.parameters)


class TestLabels(unittest.TestCase):
    """标签体系：标签是**处理指令**，也是**能不能传**的判据。"""

    def test_policies(self):
        from tc.memory.labels import (LABEL_ABOUT_US, LABEL_BLAMES_PARTNER,
                                     LABEL_JOY, LABEL_NEEDS_COMPANION,
                                     LABEL_SELF_SETBACK, TRANSMIT_DEGRADED,
                                     TRANSMIT_FULL, TRANSMIT_NONE,
                                     transmit_policy)
        self.assertEqual(transmit_policy(LABEL_NEEDS_COMPANION), TRANSMIT_FULL)
        self.assertEqual(transmit_policy(LABEL_ABOUT_US), TRANSMIT_FULL)
        self.assertEqual(transmit_policy(LABEL_JOY), TRANSMIT_FULL)
        self.assertEqual(transmit_policy(LABEL_SELF_SETBACK), TRANSMIT_DEGRADED)
        self.assertEqual(transmit_policy(LABEL_BLAMES_PARTNER), TRANSMIT_NONE)

    def test_may_transmit(self):
        from tc.memory.labels import (LABEL_BLAMES_PARTNER, LABEL_JOY,
                                     LABEL_SELF_SETBACK, may_transmit)
        self.assertFalse(may_transmit(LABEL_BLAMES_PARTNER))
        self.assertTrue(may_transmit(LABEL_SELF_SETBACK))
        self.assertTrue(may_transmit(LABEL_JOY))

    def test_block_shows_the_label_name(self):
        from tc.memory.labels import LABEL_NEEDS_COMPANION
        block = hint_block([Hint(text="最近有点想跟你多待一会儿",
                                  label=LABEL_NEEDS_COMPANION)])
        self.assertIn("想让对方陪", block)

    def test_block_shows_the_degraded_rule(self):
        """降级传递：B 那边**不知道**具体是什么事。"""
        from tc.memory.labels import LABEL_SELF_SETBACK
        block = hint_block([Hint(text="最近有点不太顺心",
                                  label=LABEL_SELF_SETBACK)])
        self.assertIn("不知道", block)
        self.assertIn("不要说具体的事", block)

    def test_label_reaches_the_hint(self):
        chair = _chair()
        self.addCleanup(chair.close)
        from tc.memory.labels import LABEL_JOY
        orch = chair.orchestrator
        orch.critic = _StubCritic(_ok_critique())
        # 提示是**改写**出来的那一句，不是对方原话本身——
        # 原话照抄会被写侧门槛拦下（见 test_verbatim_hint_is_blocked）。
        fact = _Fact("今天那事终于办成了，挺开心的")
        fact.hint_label = LABEL_JOY
        ctx = chair.context(user="A", mode="private")
        out = orch._produce_hint(fact, ctx, "今天那事终于办成了", Report())
        self.assertIsNotNone(out)
        self.assertEqual(out.label, LABEL_JOY)

    def test_blames_partner_is_blocked_by_code(self):
        """「抱怨对方」是红线：由**代码**拦下，不靠模型自觉。"""
        chair = _chair()
        self.addCleanup(chair.close)
        from tc.memory.labels import LABEL_BLAMES_PARTNER
        orch = chair.orchestrator
        orch.critic = _StubCritic(_ok_critique())
        fact = _Fact("他都不理我")
        fact.hint_label = LABEL_BLAMES_PARTNER
        ctx = chair.context(user="A", mode="private")
        report = Report(stage="hint")
        out = orch._produce_hint(fact, ctx, "他都不理我", report)
        self.assertIsNone(out)
        self.assertTrue(report.has(TARGET_HINT, ROUTE_DROPPED))
        self.assertEqual(chair.list_hints(), [])

    def test_unknown_label_is_not_delivered(self):
        """来路不明的类别不进对方的上下文。"""
        chair = _chair()
        self.addCleanup(chair.close)
        orch = chair.orchestrator
        orch.critic = _StubCritic(_ok_critique())
        fact = _Fact("随便一句")
        fact.hint_label = "something_else"
        ctx = chair.context(user="A", mode="private")
        report = Report(stage="hint")
        out = orch._produce_hint(fact, ctx, "随便一句", report)
        self.assertIsNone(out)
        self.assertTrue(report.has(TARGET_HINT, ROUTE_DROPPED))

    def test_label_survives_the_background_job(self):
        """标签要跟着走进后台任务（v4.14 修的一个真 bug）。"""
        chair = _chair()
        self.addCleanup(chair.close)
        from tc.memory.labels import LABEL_JOY
        orch = chair.orchestrator
        orch.critic = _StubCritic(_ok_critique())
        fact = _Fact("今天那事终于办成了，挺开心的")
        fact.hint_label = LABEL_JOY
        ctx = chair.context(user="A", mode="private")
        orch._start_hint_job(fact, ctx, "今天那事终于办成了")
        self.assertTrue(orch.wait_for_hints(timeout=5.0))
        hs = chair.list_hints()
        self.assertEqual(len(hs), 1)
        self.assertEqual(hs[0].label, LABEL_JOY)


class TestMissingLabel(unittest.TestCase):
    """提取器「写了内容却漏填类别」时，提示不能白丢。"""

    def setUp(self):
        self.chair = _chair()
        self.addCleanup(self.chair.close)
        self.orch = self.chair.orchestrator

    def test_writer_fills_the_missing_label(self):
        from tc.memory.labels import LABEL_JOY
        self.orch.critic = _StubCritic(_ok_critique())
        self.orch.hint_writer = _StubWriter("最近有点不太顺心",
                                            label=LABEL_JOY)
        fact = _Fact("今天那事终于办成了")
        fact.hint_label = ""          # 提取器漏填了类别
        ctx = self.chair.context(user="A", mode="private")
        out = self.orch._produce_hint(fact, ctx, "今天那事终于办成了",
                                       Report())
        self.assertIsNotNone(out)
        self.assertEqual(out.label, LABEL_JOY)

    def test_no_label_anywhere_means_not_delivered(self):
        self.orch.critic = _StubCritic(_ok_critique())
        self.orch.hint_writer = _StubWriter("随便一句", label="")
        fact = _Fact("今天那事终于办成了")
        fact.hint_label = ""
        ctx = self.chair.context(user="A", mode="private")
        report = Report(stage="hint")
        out = self.orch._produce_hint(fact, ctx, "今天那事终于办成了", report)
        self.assertIsNone(out)
        self.assertTrue(report.has(TARGET_HINT, ROUTE_DROPPED))


class TestReportStructure(unittest.TestCase):
    """结构化报告：状态是字段，不是从散文推断的。"""

    def test_status_must_be_known(self):
        with self.assertRaises(ValueError):
            Report(status="whatever")

    def test_routes_replace_same_target(self):
        r = Report()
        r.route(TARGET_HINT, scope="p_B", status=ROUTE_PENDING)
        r.route(TARGET_HINT, scope="p_B", status=ROUTE_ACCEPTED)
        self.assertEqual(len(r.routes), 1)
        self.assertEqual(r.routes[0].status, ROUTE_ACCEPTED)

    def test_fan_out_counts_accepted_routes(self):
        r = Report()
        r.route("reply", status=ROUTE_ACCEPTED)
        r.route("memory", status=ROUTE_ACCEPTED)
        r.route("hint", status=ROUTE_DROPPED)
        self.assertEqual(r.fan_out, 2)

    def test_roundtrip(self):
        r = Report(status=STATUS_WAITING, summary="等确认", user="A")
        r.route("memory", scope="p_A", status=ROUTE_PENDING)
        again = Report.from_json(r.to_json())
        self.assertEqual(again.status, STATUS_WAITING)
        self.assertEqual(again.routes[0].target, "memory")
        self.assertEqual(again.routes[0].status, ROUTE_PENDING)


class TestHintVisibility(unittest.TestCase):
    """可见性：对方看不到提示本身。"""

    def setUp(self):
        self.chair = _chair()
        self.addCleanup(self.chair.close)

    def test_sender_sees_what_they_sent(self):
        self.chair.hints.add(Hint(text="给B的提示", to_scope="p_B",
                                  from_scope="p_A"))
        got = self.chair.list_hints(user="A")
        self.assertEqual(len(got), 1)

    def test_received_hint_is_not_listed_as_sent(self):
        self.chair.hints.add(Hint(text="B发来的", to_scope="p_A",
                                  from_scope="p_B"))
        self.assertEqual(self.chair.list_hints(user="A"), [])
        self.assertEqual(len(self.chair.list_hints(user="B")), 1)

    def test_delete_removes_local_record(self):
        h = self.chair.hints.add(Hint(text="给B的提示", to_scope="p_B",
                                      from_scope="p_A"))
        self.assertTrue(self.chair.delete_hint(h.id))
        self.assertEqual(self.chair.list_hints(user="A"), [])


if __name__ == "__main__":
    unittest.main()