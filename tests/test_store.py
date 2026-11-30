"""记忆层：写入、读取、删除、增量索引。"""

from __future__ import annotations
import sys
from pathlib import Path

import unittest

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase
from tc.memory.index import FileState, VectorIndex


class TestStore(TempAppCase):
    """MD 真相源：文件格式、条目解析、重复陈述折叠。"""

    def test_append_creates_file_with_frontmatter(self):
        e = self.app.store.append("shared", "约定", "10 月 25 日一起去美术馆")
        self.assertTrue(e.content_hash)
        text = e and self.app.store.files("shared")[0].read_text(encoding="utf-8")
        self.assertIn("scope: shared", text)
        self.assertIn("- [约定] 10 月 25 日一起去美术馆", text)

    def test_read_entries_parses_type_and_hash(self):
        self.app.store.append("shared", "计划", "11 月旅行预算 3000")
        entries = self.app.store.read_entries(self.app.store.files("shared")[0])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].fact_type, "计划")
        self.assertEqual(entries[0].text, "11 月旅行预算 3000")

    def test_append_same_text_twice_folds_into_one_entry(self):
        """重复陈述会**折叠**，不是建两个文件。

        为什么（v4.7）：
            用户说三次「我最近很累」，如果落三个文件，
            检索会召回三条一模一样的、score 完全相同的，
            而且模型看不出用户说过三次——
            「你上周也说过」这句话就说不出来了。
            而次数本身是有价值的信息（提三次 = 这事很重要）。

            折叠做在 MD 层（可见、可控、可审计），
            不能做在向量层（不可见，会静默丢信息）。
        """
        self.app.store.append("shared", "约定", "同一个约定")
        self.app.store.append("shared", "约定", "同一个约定")
        self.app.store.append("shared", "约定", "同一个约定")
        files = self.app.store.files("shared")
        self.assertEqual(len(files), 1, "折叠后只应该有一个文件")
        entries = self.app.store.read_entries(files[0])
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertEqual(e.mentions, 3, "提了三次就要记三次")
        self.assertEqual(len(e.mentioned_at), 3)

    def test_folded_entry_keeps_text_and_dates(self):
        """折叠不能改内容，也不能丢时间。"""
        from datetime import datetime, timedelta, timezone
        base = datetime(2026, 3, 1, tzinfo=timezone.utc)
        self.app.store.append("p_A", "情绪", "我最近特别累", now=base)
        self.app.store.append("p_A", "情绪", "我最近特别累",
                             now=base + timedelta(days=10))
        files = self.app.store.files("p_A")
        entries = self.app.store.read_entries(files[0])
        e = entries[0]
        self.assertEqual(e.text, "我最近特别累")
        self.assertTrue(e.created_at.startswith("2026-03-01"))
        self.assertIn("2026-03-11", e.mentioned_at)

    def test_different_text_creates_separate_entries(self):
        """不同的内容不受折叠影响。"""
        self.app.store.append("shared", "约定", "同一个约定")
        self.app.store.append("shared", "约定", "另一个约定")
        self.assertEqual(len(self.app.store.files("shared")), 2)

    def test_remove_by_content_hash(self):
        e = self.app.store.append("p_A", "情绪", "今天有点难受")
        ok = self.app.store.remove("p_A", e.content_hash)
        self.assertTrue(ok)
        entries = []
        for f in self.app.store.files("p_A"):
            entries += self.app.store.read_entries(f)
        self.assertEqual(entries, [])

    def test_remove_unknown_hash_returns_false(self):
        self.assertFalse(self.app.store.remove("shared", "deadbeef"))


class TestIndex(TempAppCase):
    """向量索引：MD 变了要标过期，重建要归一化。"""

    def test_state_stale_when_md_changes(self):
        self.app.store.append("shared", "约定", "一起去看展")
        f = self.app.store.files("shared")[0]
        self.assertEqual(self.app.index.check(f), FileState.STALE)
        self.app.index.rebuild_file(f)
        self.assertEqual(self.app.index.check(f), FileState.IN_SYNC)

    def test_rebuild_marks_in_sync_and_embeds(self):
        self.app.store.append("shared", "约定", "一起去看展")
        f = self.app.store.files("shared")[0]
        meta = self.app.index.rebuild_file(f)
        self.assertEqual(meta.count, 1)
        self.assertEqual(meta.model_sha256, self.app.embedder.model_sha256)
        vecs = self.app.index.load_vecs(f)
        self.assertIsNotNone(vecs)
        self.assertEqual(vecs.shape, (1, self.app.embedder.dim))

    def test_sync_all_rebuilds_outdated(self):
        self.app.store.append("shared", "约定", "一起去看展")
        stats = self.app.index.sync_all()
        self.assertGreaterEqual(stats["rebuilt"], 1)

    def test_vectors_are_normalized(self):
        import numpy as np
        self.app.store.append("shared", "约定", "一起去看展")
        f = self.app.store.files("shared")[0]
        self.app.index.rebuild_file(f)
        v = np.asarray(self.app.index.load_vecs(f))[0]
        self.assertAlmostEqual(float(np.linalg.norm(v)), 1.0, places=4)


if __name__ == "__main__":
    unittest.main()
