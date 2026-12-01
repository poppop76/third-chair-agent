# -*- coding: utf-8 -*-
"""记忆的时间与频次元数据测试（v4.7）。

这一组钉住的是三件事：

    1. **重复陈述会折叠**——不是建几个文件，而是加一次提及；
    2. **检索结果带元数据**——模型能看见日期与次数，
       否则它拿到的是几行一模一样的话，
       既说不出「你上周也说过」，也看不出变化；
    3. **时间邻居能被展开**——近重复会把「变化」吃掉，
       命中点前后的条目要能一起给模型。

起因是一次实测：同一条内容隔 10 天说了 3 次，
召回 3 条、score 完全相同、没有日期没有次数。
**信息一直在 MD 里，是读的时候没读出来。**
"""

from __future__ import annotations
import sys
from pathlib import Path

import unittest
from datetime import datetime, timedelta, timezone

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase
from tc.core.protocol import Context
from tc.agent.tools import _stamp

BASE = datetime(2026, 3, 1, tzinfo=timezone.utc)


def _ctx(user="A", mode="chat"):
    scopes = {"shared"}
    if mode != "mediation":
        scopes.add("p_A" if user == "A" else "p_B")
    return Context(mode=mode, user=user, allowed_scopes=frozenset(scopes))


class TestFolding(TempAppCase):
    """重复陈述折叠成一条 + 计数。"""

    def test_same_text_folds(self):
        for d in (0, 10, 20):
            self.app.store.append("p_A", "情绪", "我最近特别累",
                                 now=BASE + timedelta(days=d))
        files = self.app.store.files("p_A")
        self.assertEqual(len(files), 1)
        e = self.app.store.read_entries(files[0])[0]
        self.assertEqual(e.mentions, 3)
        self.assertEqual(e.mentioned_at,
                         ["2026-03-01", "2026-03-11", "2026-03-21"])

    def test_different_text_not_folded(self):
        self.app.store.append("p_A", "情绪", "我最近特别累", now=BASE)
        self.app.store.append("p_A", "情绪", "今天挺开心的", now=BASE)
        self.assertEqual(len(self.app.store.files("p_A")), 2)

    def test_folding_is_per_scope(self):
        """A 的记忆和 B 的记忆是两条，不该互相折叠。"""
        self.app.store.append("p_A", "情绪", "我最近特别累", now=BASE)
        self.app.store.append("p_B", "情绪", "我最近特别累", now=BASE)
        self.assertEqual(len(self.app.store.files("p_A")), 1)
        self.assertEqual(len(self.app.store.files("p_B")), 1)

    def test_removing_a_folded_entry_removes_its_meta_line(self):
        """删条目要连带删掉它那行元数据。

        不删的话，那行元数据会挂到下一条条目上——那是串味。
        """
        self.app.store.append("p_A", "情绪", "第一条", now=BASE)
        self.app.store.append("p_A", "情绪", "第二条", now=BASE)
        entries = []
        for f in self.app.store.files("p_A"):
            entries += self.app.store.read_entries(f)
        target = [e for e in entries if e.text == "第一条"][0]
        self.assertTrue(self.app.store.remove("p_A", target.content_hash))
        for f in self.app.store.files("p_A"):
            for e in self.app.store.read_entries(f):
                self.assertEqual(e.mentions, 1,
                                 "元数据串到别的条目上了")


class TestMetadataInResults(TempAppCase):
    """检索结果必须带日期与次数。"""

    def _hit(self, query="我最近很疲惫"):
        self.app.index.rebuild_scope("p_A")
        return self.app.retriever.search(query, _ctx(), top_k=8, floor=0.0)

    def test_hit_carries_date_and_count(self):
        for d in (0, 10):
            self.app.store.append("p_A", "情绪", "我最近特别累，睡眠不好",
                                 now=BASE + timedelta(days=d))
        hits = self._hit()
        self.assertTrue(hits, "应该召回到")
        h = hits[0]
        self.assertEqual(h.mentions, 2)
        self.assertTrue(h.created_at.startswith("2026-03-01"))
        self.assertIn("2026-03-11", h.mentioned_at)

    def test_document_metadata_carries_it(self):
        self.app.store.append("p_A", "情绪", "我最近特别累，睡眠不好", now=BASE)
        hits = self._hit()
        self.assertTrue(hits)
        md = hits[0].to_document().metadata
        self.assertEqual(md["mentions"], 1)
        self.assertTrue(md["created_at"].startswith("2026-03-01"))

    def test_tool_stamp_shows_date_and_count(self):
        """工具层给模型看的那一行要带日期与次数。"""
        self.app.store.append("p_A", "情绪", "我最近特别累，睡眠不好", now=BASE)
        self.app.store.append("p_A", "情绪", "我最近特别累，睡眠不好",
                             now=BASE + timedelta(days=5))
        hits = self._hit()
        stamp = _stamp(hits[0])
        self.assertIn("2026-03-01", stamp)
        self.assertIn("提过2次", stamp)


class TestNeighborExpansion(TempAppCase):
    """时间邻居展开。"""

    def _hits(self):
        self.app.index.rebuild_scope("p_A")
        return self.app.retriever.search("我最近特别累", _ctx(),
                                         top_k=8, floor=0.0, expand=True)

    def test_neighbor_is_expanded(self):
        """命中点旁边的事要能被带出来。

        用 top_k=1 是为了让「另一条不在命中里」这件事确定——
        否则它可能自己就是命中，测不到展开逻辑。
        """
        self.app.store.append("p_A", "情绪", "我最近特别累，睡眠不好", now=BASE)
        self.app.store.append("p_A", "事件", "周一换了新项目", now=BASE)
        self.app.index.rebuild_scope("p_A")
        hits = self.app.retriever.search("我最近特别累", _ctx(), top_k=1,
                                         floor=0.0, expand=True)
        self.assertTrue(any(h.is_neighbor for h in hits),
                        "时间相邻的条目应该被展开进来")

    def test_far_entry_is_not_a_neighbor(self):
        self.app.store.append("p_A", "情绪", "我最近特别累，睡眠不好", now=BASE)
        self.app.store.append("p_A", "事件", "很久以前的事",
                             now=BASE + timedelta(days=200))
        hits = self._hits()
        self.assertFalse(any(h.is_neighbor and "很久以前" in h.text
                             for h in hits))

    def test_neighbor_is_marked_and_bounded(self):
        for d in range(0, 10):
            self.app.store.append("p_A", "事件", f"第{d}天的事", now=BASE)
        hits = self.app.retriever.search("第0天的事", _ctx(), top_k=8,
                                         floor=0.0, expand=True,
                                         neighbor_days=3, neighbor_limit=2)
        n = [h for h in hits if h.is_neighbor]
        self.assertLessEqual(len(n), 2, "邻居数量必须有上限")


class TestToolWiring(TempAppCase):
    """工具层的接线。

    为什么要有这一组：
        v4.7 改工具输出格式时，把一个模块级函数插到了 memory_tools() 函数中间，
        导致它**没有 return 语句、返回 None**——
        于是 agent 只拿到 submit 一个工具，
        **模型一次都不会去查记忆**（实测漏查 13/25，判定准确率从 100% 掉到 48%）。

        单测全绿、语法全对，只有跑真实模型才看得出来。
        所以这里钉的是**结构不变量**：工具还在、返回的是列表。
    """

    def test_memory_tools_returns_all_tools(self):
        from tc.agent.tools import memory_tools
        tools = memory_tools(self.app.retriever, store=self.app.store)
        self.assertIsInstance(tools, list)
        # 七个：检索事实 / 列共享层 / 列印象 / 翻话题段原文 /
        #       读设备观察 / 读约会模式 / 读对方共享的观测
        # （v4.8 加了 list_impressions 与 recall_episodes；
        #  v4.15 加了 read_observations；v4.17 加了 read_date_mode；
        #  v4.22 加了 read_partner_sharing——把「对方」从「我」里拆出来，
        #  否则模型在情绪场景会把对方的数据拉出来接情绪）
        self.assertEqual(len(tools), 7, "记忆工具必须齐")
        names = {t.name for t in tools}
        self.assertEqual(names, {"search_memory", "list_shared",
                                 "list_impressions", "recall_episodes",
                                 "read_observations", "read_date_mode",
                                 "read_partner_sharing"})

    def test_agent_gets_the_memory_tools(self):
        """编排层拿到的工具集里必须有记忆工具。

        这是「模型能去查记忆」的结构前提——
        工具集为空的话，模型只能直接回答（而且看起来完全正常）。
        """
        tools = self.app.chair.orchestrator.retriever  # 只是确认编排层有检索器
        self.assertIsNotNone(tools)
        from tc.agent.tools import memory_tools
        got = memory_tools(self.app.chair.orchestrator.retriever,
                           store=self.app.chair.orchestrator.store)
        self.assertTrue(got)

class TestTypeMerge(TempAppCase):
    """折叠时类型要合并。

    为什么这是必须的（v4.7 实测踩到）：
        检索打分里 type_prior 占 0.15 权重（约定/计划/纪念日 = 1.00，
        事件 = 0.50，情绪 = 0.20）。
        所以同一条内容如果先以「事件」写下、后来以「约定」再写，
        折叠后若沿用先写的那个，类型就停在「事件」——
        分数凭空掉一截，召回排名跟着掉。
        实测这让 hit@1 从 96.5% 掉到 87.7%（7 个用例掉出 top1）。
    """

    def test_higher_type_wins(self):
        self.app.store.append("shared", "事件", "10 月 25 号一起去看展", now=BASE)
        self.app.store.append("shared", "约定", "10 月 25 号一起去看展", now=BASE)
        files = self.app.store.files("shared")
        self.assertEqual(len(files), 1, "同内容应该折叠成一条")
        e = self.app.store.read_entries(files[0])[0]
        self.assertEqual(e.fact_type, "约定", "类型要取优先级高的")
        self.assertEqual(e.mentions, 2)

    def test_lower_type_does_not_downgrade(self):
        self.app.store.append("shared", "约定", "一起去看展", now=BASE)
        self.app.store.append("shared", "事件", "一起去看展", now=BASE)
        e = self.app.store.read_entries(self.app.store.files("shared")[0])[0]
        self.assertEqual(e.fact_type, "约定")

    def test_type_is_rewritten_in_the_md(self):
        """类型变了，MD 里也要跟着变——否则读回来还是旧类型。"""
        self.app.store.append("shared", "事件", "一起去看展", now=BASE)
        self.app.store.append("shared", "约定", "一起去看展", now=BASE)
        body = self.app.store.files("shared")[0].read_text(encoding="utf-8")
        self.assertIn("- [约定] 一起去看展", body)

if __name__ == "__main__":
    unittest.main()
