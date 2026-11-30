# -*- coding: utf-8 -*-
"""混合检索的打分口径。

这些用例钉住三件事：
    1. 关键词项算的是「查询被记忆覆盖」，不是反过来；
    2. 负余弦被截断（词袋语义下负相关 = 没关系）；
    3. 过滤是「或」：两个证据通道里有一个够强就保留。
"""

from __future__ import annotations
import sys
from pathlib import Path

import unittest

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import make_tempdir, remove_tempdir
from tc.core.protocol import Context
from tc.memory.retrieve import Retriever
from tc.memory.scope import make_context


class _Store:
    """最小存储：只给检索用得到的两样东西。"""

    def __init__(self, items):
        self.items = items          # [(scope, fact_type, text)]
        self.root = None

    def files(self, scope):
        return []

    def read_entries(self, path):
        return []


class _Index:
    def __init__(self, items):
        self.items = items

    def load_meta(self, path):
        return None

    def load_vecs(self, path):
        return None


class _Embedder:
    """可编排的假嵌入器：让每个文本拿到指定的余弦。"""

    def __init__(self, mapping):
        self.mapping = mapping
        self.name = "fake"
        self.model_sha256 = "fake"
        self.dim = 2

    def encode(self, texts):
        import numpy as np
        out = np.zeros((len(texts), self.dim), dtype="float32")
        for i, t in enumerate(texts):
            v = self.mapping.get(t, (0.0, 1.0))
            out[i] = (v[0], v[1])
        return out


class _Entry:
    def __init__(self, scope, fact_type, text, content_hash):
        self.scope = scope
        self.fact_type = fact_type
        self.text = text
        self.content_hash = content_hash
        self.line_start = 1


class TestKeywordScore(unittest.TestCase):
    """关键词打分：方向是「查询被覆盖了多少」，日期要加分。"""

    def test_direction_is_query_coverage(self):
        """长记忆里命中查询的两个字，应当算「完全命中」。"""
        from tc.memory.retrieve import Retriever
        r = Retriever.__new__(Retriever)
        # 「美术馆」两个字在长记忆里全都有 -> 1.0
        self.assertAlmostEqual(
            r._keyword_score("10 月 25 号一起去美术馆", "美术馆"), 1.0)
        # 一个字都不沾 -> 0
        self.assertAlmostEqual(
            r._keyword_score("10 月 25 号一起去美术馆", "她怕猫"), 0.0)

    def test_date_bonus(self):
        from tc.memory.retrieve import Retriever
        r = Retriever.__new__(Retriever)
        base = r._keyword_score("10 月 25 号", "10 月 25 号")
        self.assertGreaterEqual(base, 1.0)


class TestSearchFilter(unittest.TestCase):
    """检索过滤：向量再噪也拦不住关键词命中；负余弦要归零。"""

    def _retriever(self, items, cosines):
        """造一个可控的检索器：命中固定、余弦固定。"""
        store = _Store(items)
        emb = _Embedder({q: cosines.get(q, (0.0, 1.0)) for q in ["q"]})

        class _Idx(_Index):
            def load_meta(self, path):
                return None

        r = Retriever.__new__(Retriever)
        r.store = store
        r.embedder = emb
        r.floor = 0.35
        r.top_k = 8
        # 直接替掉两个内部方法，避开文件系统与索引。
        r._vector_hits = lambda ctx, qvec, k: [
            _Hit(scope=s, fact_type=ft, text=t, content_hash=h)
            for (s, ft, t, h) in items
        ]
        # v4.7：_drop_stale 改名为 _enrich（剔除失效 + 贴元数据）
        r._enrich = lambda hits: list(hits)
        return r

    def test_keyword_match_survives_despite_noisy_vector(self):
        items = [("shared", "约定", "10 月 25 号一起去美术馆", "h1")]
        r = self._retriever(items, {})
        # 关键词完全命中（覆盖查询 = 1.0），向量是噪声
        hits = r.search("美术馆", make_context("chat", "A"))
        self.assertEqual(len(hits), 1, hits)

    def test_unrelated_item_is_filtered(self):
        items = [("shared", "事件", "她怕猫", "h2")]
        r = self._retriever(items, {})
        hits = r.search("美术馆", make_context("chat", "A"))
        self.assertEqual(hits, [])

    def test_negative_cosine_is_clipped(self):
        # 「看展」要真的是文本里的 2-gram，否则关键词项本来就是 0，
        # 那这条用例测的就不是余弦截断而是别的东西了。
        items = [("shared", "约定", "我们一起去看展", "h3")]
        r = self._retriever(items, {})
        # 人工把余弦压成负数
        orig = r._vector_hits

        def neg(ctx, qvec, k):
            hits = orig(ctx, qvec, k)
            for h in hits:
                h.cosine = -0.9
            return hits
        r._vector_hits = neg
        hits = r.search("看展", make_context("chat", "A"))
        self.assertEqual(len(hits), 1)
        self.assertGreaterEqual(hits[0].cosine, 0.0)


class _Hit:
    def __init__(self, scope, fact_type, text, content_hash):
        self.scope = scope
        self.fact_type = fact_type
        self.text = text
        self.content_hash = content_hash
        self.line_start = 1
        self.cosine = 0.0
        self.keyword = 0.0
        self.score = 0.0


if __name__ == "__main__":
    unittest.main()
