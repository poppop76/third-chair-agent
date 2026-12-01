# -*- coding: utf-8 -*-
"""L3 情景层：话题段。

这一层的产品意义很具体：
    用户问「上次那次你还记得吗」，AI 要是只能背出**结论**，
    那它记的是信息，不是**这段经历**。
    话题段留的就是「当时怎么说」的原文。

要钉住的性质：
    分段（三条判据）· 只归本人 · 能按话题/关键词找回 · 落盘能读回来
    · 文件版与内存版行为一致（否则测的跟跑的不是一个东西）
"""
from __future__ import annotations

import shutil
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.memory.episode import (                     # noqa: E402
    IDLE_MINUTES, REASON_EXPLICIT, REASON_IDLE, REASON_OPEN, REASON_TOPIC,
    EpisodeStore, InMemoryEpisodeStore,
)

NOW = datetime(2026, 11, 20, 14, 30, tzinfo=timezone.utc)


class TestSegmentation(unittest.TestCase):
    """三条封段判据。"""

    def setUp(self):
        self.s = InMemoryEpisodeStore()

    def test_same_topic_continues_the_same_episode(self):
        a = self.s.append_turn("p_A", topic="工作压力", user_text="累了",
                               now=NOW)
        b = self.s.append_turn("p_A", topic="工作压力", user_text="更累了",
                               now=NOW + timedelta(minutes=5))
        self.assertEqual(a.id, b.id, "同一个话题应该是同一段")
        self.assertEqual(len(self.s.list_episodes("p_A")), 1)

    def test_topic_switch_seals_the_segment(self):
        a = self.s.append_turn("p_A", topic="工作压力", user_text="累了",
                               now=NOW)
        b = self.s.append_turn("p_A", topic="旅行计划", user_text="周末去哪",
                               now=NOW + timedelta(minutes=5))
        self.assertNotEqual(a.id, b.id, "换话题要开新段")
        # 断言**存下来的**状态，而不是手里那个对象：
        # 存储层每次都从真相源读一份新的，内存里那个引用不会跟着变。
        eps = self.s.list_episodes("p_A")
        self.assertEqual(eps[0].closed_reason, REASON_TOPIC)
        self.assertEqual(len(eps), 2)

    def test_idle_timeout_seals_the_segment(self):
        a = self.s.append_turn("p_A", topic="工作压力", user_text="累了",
                               now=NOW)
        later = NOW + timedelta(minutes=IDLE_MINUTES + 5)
        b = self.s.append_turn("p_A", topic="工作压力", user_text="还在吗",
                               now=later)
        self.assertNotEqual(a.id, b.id, "空闲太久要开新段")
        eps = self.s.list_episodes("p_A")
        self.assertEqual(eps[0].closed_reason, REASON_IDLE)

    def test_explicit_end_seals_the_segment(self):
        a = self.s.append_turn("p_A", topic="工作压力", user_text="先不聊了",
                               closed=True, now=NOW)
        eps = self.s.list_episodes("p_A")
        self.assertEqual(eps[0].closed_reason, REASON_EXPLICIT)
        self.assertFalse(eps[0].is_open)
        # 下一轮开新段
        b = self.s.append_turn("p_A", topic="工作压力", user_text="我又来了",
                               now=NOW + timedelta(minutes=2))
        self.assertNotEqual(a.id, b.id)

    def test_no_topic_does_not_split(self):
        """话题为空时不该乱切段——没有信息就别乱判断。"""
        a = self.s.append_turn("p_A", topic="", user_text="嗯", now=NOW)
        b = self.s.append_turn("p_A", topic="", user_text="嗯嗯",
                               now=NOW + timedelta(minutes=3))
        self.assertEqual(a.id, b.id)


class TestVisibility(unittest.TestCase):
    """话题段是「谁和 AI 的对话」就归谁。"""

    def setUp(self):
        self.s = InMemoryEpisodeStore()
        self.s.append_turn("p_A", topic="工作压力", user_text="我的秘密",
                           now=NOW)

    def test_b_cannot_see_as_episodes(self):
        self.assertEqual(self.s.list_episodes("p_B"), [])
        self.assertEqual(self.s.search("p_B", "工作压力"), [])

    def test_a_sees_own(self):
        self.assertEqual(len(self.s.list_episodes("p_A")), 1)

    def test_shared_scope_is_rejected(self):
        """印象层没有 shared，话题段也一样。"""
        with self.assertRaises(ValueError):
            self.s.append_turn("shared", topic="x", user_text="y", now=NOW)


class TestRetrieval(unittest.TestCase):
    """话题段检索：按话题、按关键词，以及查不到。"""

    def setUp(self):
        self.s = InMemoryEpisodeStore()
        self.s.append_turn(
            "p_A", topic="工作压力",
            user_text="今天又被领导批评了", assistant_text="听着就挺难受的",
            now=NOW)
        self.s.append_turn(
            "p_A", topic="生日",
            user_text="下周二是她的生日", assistant_text="订蛋糕了吗",
            now=NOW + timedelta(days=2))

    def test_search_by_topic(self):
        hits = self.s.search("p_A", "工作压力")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0][0].topic, "工作压力")

    def test_search_by_keyword_finds_original_text(self):
        hits = self.s.search("p_A", "领导批评")
        self.assertEqual(len(hits), 1)
        self.assertIn("今天又被领导批评了", hits[0][0].user_texts[0])

    def test_search_miss_returns_nothing(self):
        self.assertEqual(self.s.search("p_A", "量子力学"), [])


class TestFileRoundTrip(unittest.TestCase):
    """MD 真相源：写下去要能原样读回来。"""

    def setUp(self):
        self.tmp = ROOT / ".tmp_tests" / f"ep-{id(self)}"
        if self.tmp.exists():
            shutil.rmtree(self.tmp)
        self.tmp.mkdir(parents=True)
        self.s = EpisodeStore(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_round_trip(self):
        self.s.append_turn("p_A", topic="工作压力", session_id="s1",
                           mode="chat",
                           user_text="今天又被领导批评了",
                           assistant_text="听着就挺难受的\\n要不要说说具体的事",
                           now=NOW)
        eps = self.s.list_episodes("p_A")
        self.assertEqual(len(eps), 1)
        ep = eps[0]
        self.assertEqual(ep.topic, "工作压力")
        self.assertEqual(ep.session_id, "s1")
        self.assertEqual(len(ep.turns), 2)
        self.assertIn("听着就挺难受的", ep.turns[1].text)
        self.assertIn("要不要说说具体的事", ep.turns[1].text,
                      "多行正文要完整读回来")

    def test_file_is_human_readable(self):
        self.s.append_turn("p_A", topic="工作压力", user_text="累了",
                           now=NOW)
        path = next(self.tmp.rglob("*.md"))
        body = path.read_text(encoding="utf-8")
        self.assertIn("topic: 工作压力", body)
        self.assertIn("## ", body)
        self.assertIn("累了", body)

    def test_delete(self):
        ep = self.s.append_turn("p_A", topic="x", user_text="y", now=NOW)
        self.assertTrue(self.s.delete("p_A", ep.id))
        self.assertEqual(self.s.list_episodes("p_A"), [])
        self.assertFalse(self.s.delete("p_A", ep.id))

    def test_memory_and_file_behave_the_same(self):
        """两版必须行为一致——否则测的是内存版、跑的是文件版。"""
        mem = InMemoryEpisodeStore()
        for store in (self.s, mem):
            a = store.append_turn("p_A", topic="t", user_text="u", now=NOW)
            b = store.append_turn("p_A", topic="t2", user_text="u2",
                                   now=NOW + timedelta(minutes=1))
            self.assertNotEqual(a.id, b.id)
            eps = store.list_episodes("p_A")
            self.assertEqual(eps[0].closed_reason, REASON_TOPIC)
            self.assertEqual(len(eps), 2)
            self.assertEqual(len(store.search("p_A", "t2")), 1)


class TestQuoteGuard(unittest.TestCase):
    """翻出来的原话必须标成**引语**。

    为什么：实测（v4.9）模型会把「用户当时问过什么」当成事实——
        上一组用例里用户问「我们那套房在几楼？」，
        模型翻到这段原话后，答成「只查到你们有一套共同的房子」，
        而记忆里根本没有这条——**幻觉是这么来的**。
    所以工具输出必须明确说：这是**当时说过的原话**，是引语，不是事实。
    """

    def test_output_marks_it_as_a_quote(self):
        import shutil
        from tc.agent.tools import memory_tools
        from tc.memory.scope import make_context
        from tc.plugin.storage import FileStorage
        root = ROOT / ".tmp_tests" / f"quote-{id(self)}"
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        try:
            fs = FileStorage(root)
            fs.episodes.append_turn("p_A", topic="房子",
                                     user_text="我们那套房在几楼？",
                                     assistant_text="我没记到楼层。",
                                     now=NOW)
            tools = {t.name: t for t in memory_tools(fs, store=fs)}
            out = tools["recall_episodes"].handler(
                {"query": "房子"},
                make_context("chat", "A", release=frozenset({"p_A"})))
            self.assertIn("原话", out)
            self.assertIn("不是事实", out)
        finally:
            shutil.rmtree(root, ignore_errors=True)


class TestDegradedReplyDoesNotPromiseMemory(unittest.TestCase):
    """降级回复**不许承诺记忆**。

    「先记着这句了」属于项目认定的最糟失败：
    **嘴上答应、实际没记**——用户以为记住了，其实没记住。
    """

    def test_fallback_has_no_memory_promise(self):
        from tc.llm.client import Client
        from tc.llm.providers.base import MockTarget
        c = Client(local=MockTarget("mock", is_local=True))
        text = c.degraded_reply()
        self.assertNotIn("记着", text)
        self.assertNotIn("记下", text)
        self.assertNotIn("记住", text)


class TestToolAndVisibilityGate(unittest.TestCase):
    """工具层：只能翻到自己的话题段。"""

    def test_tool_returns_original_text_and_respects_scope(self):
        import shutil
        from tc.agent.tools import memory_tools
        from tc.memory.scope import make_context
        from tc.plugin.storage import FileStorage
        root = ROOT / ".tmp_tests" / f"eptool-{id(self)}"
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        try:
            fs = FileStorage(root)
            fs.episodes.append_turn("p_A", topic="工作压力",
                                     user_text="今天又被领导批评了",
                                     assistant_text="听着就挺难受的",
                                     now=NOW)
            tools = {t.name: t for t in memory_tools(fs, store=fs)}
            # 情景层在 p_A（私密）-> 开关关着时不给
            out0 = tools["recall_episodes"].handler(
                {"query": "工作压力"}, make_context("chat", "A"))
            self.assertNotIn("今天又被领导批评了", out0,
                             "开关关着时私密层不该给模型")
            # 开关打开后才给
            out = tools["recall_episodes"].handler(
                {"query": "工作压力"},
                make_context("chat", "A", release=frozenset({"p_A"})))
            self.assertIn("今天又被领导批评了", out)
            out_b = tools["recall_episodes"].handler(
                {"query": "工作压力"},
                make_context("chat", "B", release=frozenset({"p_B"})))
            self.assertNotIn("今天又被领导批评了", out_b,
                             "B 不该看到 A 的话题段")
            out_b = tools["recall_episodes"].handler(
                {"query": "工作压力"},
                make_context("chat", "B", release=frozenset({"p_B"})))
            self.assertNotIn("今天又被领导批评了", out_b,
                             "B 不该看到 A 的话题段")
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
