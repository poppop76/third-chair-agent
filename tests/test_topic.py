# -*- coding: utf-8 -*-
"""阶段 1：L1 事实层的话题标签。

标签不是装饰——**每个标签至少有一个消费者**（docs/memory-design.md 3.1）。
topic 的消费者有两个：
    1. 按话题检索（「我们最近工作上的事怎么样」这种查询，
       目标记忆的正文里可能一个「工作」都没有，标签是唯一的入口）；
    2. 话题段聚合（L3 情景层的分段器靠它判断「换话题了」）。
所以这里钉的是：**标签写得下、读得回、检索用得上**。
"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.agent.memory import FactDecision, _split_topics     # noqa: E402
from tc.memory.store import MemoryStore                     # noqa: E402
from tc.memory.scope import make_context                    # noqa: E402

BASE = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)


class TestTopicParsing(unittest.TestCase):
    """话题标签：多标签拆分、去重、数量上限。"""

    def test_split_multiple_topics(self):
        self.assertEqual(_split_topics("工作压力、失眠"),
                         ["工作压力", "失眠"])
        self.assertEqual(_split_topics("工作压力，失眠"),
                         ["工作压力", "失眠"])
        self.assertEqual(_split_topics("工作压力, 失眠"),
                         ["工作压力", "失眠"])

    def test_empty_topic(self):
        self.assertEqual(_split_topics(""), [])
        self.assertEqual(_split_topics("   "), [])

    def test_duplicates_removed(self):
        self.assertEqual(_split_topics("工作压力、工作压力"), ["工作压力"])

    def test_capped(self):
        self.assertLessEqual(len(_split_topics("a、b、c、d、e、f")), 4)


class TestTopicRoundTrip(unittest.TestCase):
    """标签写得下、读得回。"""

    def setUp(self):
        import shutil
        self.tmp = ROOT / ".tmp_tests" / f"topic-{id(self)}"
        if self.tmp.exists():
            shutil.rmtree(self.tmp)
        self.tmp.mkdir(parents=True)
        self.store = MemoryStore(self.tmp)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_topic_is_written_into_md(self):
        e = self.store.append("shared", "事件", "今天又被领导批评了",
                               now=BASE, topic=["工作压力"])
        self.assertEqual(e.topic, ["工作压力"])
        body = self.store.files("shared")[0].read_text(encoding="utf-8")
        self.assertIn('"topic"', body)
        self.assertIn("工作压力", body)

    def test_topic_is_read_back(self):
        self.store.append("shared", "事件", "今天又被领导批评了",
                          now=BASE, topic=["工作压力", "失眠"])
        files = self.store.files("shared")
        entries = self.store.read_entries(files[0])
        self.assertEqual(entries[0].topic, ["工作压力", "失眠"])

    def test_topic_merges_on_remention(self):
        self.store.append("shared", "事件", "今天又被领导批评了",
                          now=BASE, topic=["工作压力"])
        self.store.append("shared", "事件", "今天又被领导批评了",
                          now=BASE, topic=["睡眠"])
        files = self.store.files("shared")
        entries = self.store.read_entries(files[0])
        self.assertEqual(len(files), 1, "同内容折叠成一条")
        self.assertEqual(set(entries[0].topic), {"工作压力", "睡眠"},
                         "再次提起时话题标签取并集")

    def test_vector_index_is_not_polluted(self):
        """元数据行不能进向量。

        理由和 mentions 一样：向量索引只编码**条目正文**，
        多编码一行 JSON 会让相似度算歪。
        """
        import shutil
        from tc.infra.embedder import HashEmbedder
        from tc.memory.index import VectorIndex
        self.store.append("shared", "事件", "今天又被领导批评了",
                          now=BASE, topic=["工作压力"])
        index = VectorIndex(self.store, HashEmbedder())
        index.rebuild_scope("shared")
        meta = index.load_meta(self.store.files("shared")[0])
        self.assertTrue(meta)
        for chunk in meta.chunks:
            self.assertNotIn("topic", chunk.text)
            self.assertNotIn("mentions", chunk.text)


class TestTopicIsRetrievable(unittest.TestCase):
    """标签的消费者之一：**按话题检索**。"""

    def setUp(self):
        import shutil
        from tc.infra.embedder import HashEmbedder
        from tc.memory.index import VectorIndex
        from tc.memory.retrieve import Retriever
        self.tmp = ROOT / ".tmp_tests" / f"topick-{id(self)}"
        if self.tmp.exists():
            shutil.rmtree(self.tmp)
        self.tmp.mkdir(parents=True)
        self.store = MemoryStore(self.tmp)
        self.index = VectorIndex(self.store, HashEmbedder())
        self.r = Retriever(self.store, self.index, HashEmbedder())

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_topic_word_matches_through_keyword_channel(self):
        # 正文里一个「工作」都没有，标签写着「工作压力」
        self.store.append("shared", "事件", "今天又被领导批评了",
                          now=BASE, topic=["工作压力"])
        self.index.rebuild_scope("shared")
        hits = self.r.search("工作压力", make_context("chat", "A"))
        self.assertTrue(hits, "按话题词应该召得回")
        self.assertIn("今天又被领导批评了", hits[0].text)


class TestFactDecisionCarriesTopic(unittest.TestCase):
    """话题标签要跟着判定结果一起走。"""

    def test_topic_field(self):
        d = FactDecision(topic=["工作压力"])
        self.assertEqual(d.topic, ["工作压力"])
        self.assertEqual(FactDecision().topic, [])


if __name__ == "__main__":
    unittest.main()
