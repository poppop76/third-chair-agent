# -*- coding: utf-8 -*-
"""记忆的展示视图 / 导出 / 彻底删除。

存储形态的结论（见 memory/vault.py）：
    MD 是真相源，向量只是检索索引，**不引入数据库**。
    前端要显示原文、要改、要导出——拿到的都必须是原文。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from tc.memory.vault import display_view, export_bundle, wipe_scope  # noqa: E402

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase  # noqa: E402


class _Item:
    def __init__(self, **kw):
        self.text = kw.get("text", "")
        self.fact_type = kw.get("fact_type", "事件")
        self.content_hash = kw.get("content_hash", "h")
        self.scope = kw.get("scope", "p_A")
        self.owner = kw.get("owner", "A")
        self.created_at = kw.get("created_at", "2026-01-01")
        self.last_updated = kw.get("last_updated", "2026-01-02")
        self.mentions = kw.get("mentions", 1)
        self.topic = kw.get("topic", [])


class TestDisplayView(unittest.TestCase):
    """列表视图：分页、过滤、带上原文。"""

    def _items(self):
        return [
            _Item(text="周末一起去看展", fact_type="约定", content_hash="a1",
                  scope="shared", created_at="2026-01-01",
                  last_updated="2026-01-03", mentions=2, topic=["展"]),
            _Item(text="今天很累", content_hash="b1", scope="p_A",
                  last_updated="2026-01-02"),
            _Item(text="他最近老加班", content_hash="c1", scope="p_A",
                  last_updated="2026-01-05"),
        ]

    def test_view_has_paging_and_total(self):
        v = display_view(self._items(), limit=2, offset=0)
        self.assertEqual(v["total"], 3)
        self.assertEqual(len(v["items"]), 2)
        # 最新的排前面
        self.assertEqual(v["items"][0]["text"], "他最近老加班")

    def test_filter_by_kind_scope_and_time(self):
        items = self._items()
        self.assertEqual(display_view(items, kinds=["约定"])["total"], 1)
        self.assertEqual(display_view(items, scopes=["p_A"])["total"], 2)
        self.assertEqual(display_view(items, since="2026-01-04")["total"], 1)
        self.assertEqual(display_view(items, query="看展")["total"], 1)

    def test_view_carries_the_original_text(self):
        """前端显示的是**原文**，不是向量、不是行号。"""
        v = display_view(self._items())
        row = [r for r in v["items"] if r["id"] == "a1"][0]
        self.assertEqual(row["text"], "周末一起去看展")
        self.assertEqual(row["type"], "约定")
        self.assertEqual(row["scope"], "shared")
        self.assertEqual(row["topics"], ["展"])


class TestExportBundle(unittest.TestCase):
    """导出包：按层分组，带上原文。"""

    def test_bundle_groups_by_scope_and_keeps_text(self):
        b = export_bundle([_Item(text="甲", content_hash="a", scope="p_A"),
                           _Item(text="乙", content_hash="b", scope="shared")])
        self.assertEqual(b["counts"], {"p_A": 1, "shared": 1})
        self.assertEqual(b["memories"]["p_A"][0]["text"], "甲")
        json.dumps(b, ensure_ascii=False)   # 必须能序列化


class TestWipe(TempAppCase):
    """彻底删除：层与索引一起没。"""

    def test_wipe_removes_the_layer_and_its_index(self):
        app = self.app
        app.store.append("p_A", "约定", "周末一起去看展")
        app.store.append("shared", "约定", "十号一起吃饭")
        app.index.rebuild_scope("p_A")
        app.index.rebuild_scope("shared")
        rep = wipe_scope(app.store, app.index, "p_A")
        self.assertEqual(rep["entries"], 1)
        self.assertEqual(rep["files"], 1)
        self.assertEqual(len(app.store.list_scope_entries("p_A")), 0)
        # 别的层不受影响
        self.assertEqual(len(app.store.list_scope_entries("shared")), 1)

    def test_plugin_export_and_wipe(self):
        chair = self.app.chair
        chair.memory.write("p_A", "这是我的私密记忆", fact_type="事件")
        bundle = chair.memory.export_all()
        self.assertGreaterEqual(bundle["counts"].get("p_A", 0), 1)
        texts = [i["text"] for v in bundle["memories"].values() for i in v]
        self.assertIn("这是我的私密记忆", texts)

        rep = chair.memory.wipe()
        self.assertTrue(rep["scopes"])
        left = chair.memory.list()
        self.assertEqual([i.text for i in left if i.text == "这是我的私密记忆"], [])


if __name__ == "__main__":
    unittest.main()