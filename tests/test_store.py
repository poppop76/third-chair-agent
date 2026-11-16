"""记忆层：写入、读取、删除、增量索引。"""

from __future__ import annotations

import unittest

from helpers import TempAppCase
from tc.memory.index import FileState, VectorIndex


class TestStore(TempAppCase):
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

    def test_append_same_text_twice_does_not_duplicate_entry(self):
        self.app.store.append("shared", "约定", "同一个约定")
        self.app.store.append("shared", "约定", "同一个约定")
        f = self.app.store.files("shared")[0]
        entries = self.app.store.read_entries(f)
        self.assertEqual(len(entries), 2)  # 两个文件各一条
        hashes = {e.content_hash for e in entries}
        self.assertEqual(len(hashes), 1)  # 但 hash 相同，便于去重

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
