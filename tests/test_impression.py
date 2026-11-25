# -*- coding: utf-8 -*-
"""L2 印象层：会变、会衰减、会被推翻、可以被否认。

为什么这组测试重要：
    印象是**关于人的判断**。判断错了会直接变成偏见，
    而且偏见会自我实现（AI 照着印象说话 -> 用户被当成那样的人）。
    所以这里钉的不是「功能能用」，而是**六条不可退让的性质**：
        版本化 / 留档 / 证据可增可减 / 衰减 / 自动退场 / 可被否定
    以及三条边界：
        按观察者分（对方看不到你的印象）/ 调解时一条都不给 /
        模型归纳的印象只能当线索（用户明说的偏好才进 L1 事实）。

还有一个必须钉住的：**记忆检索工具要真的返回内容**。
v4.8 实测发现它一直返回「检索失败：TypeError」——
    签名少一个可选参数，异常被工具层吞掉，模型自动改用另一个工具，
    于是「模型会去查记忆」这个指标照样是绿的。
"""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.core.protocol import Context                      # noqa: E402
from tc.memory.impression import (                       # noqa: E402
    CONF_FLOOR, MIN_OBSERVATIONS, Evidence,
    Impression, ImpressionStore, InMemoryImpressionStore,
    compute_confidence, decide_status, decay,
)

NOW = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)


def ev(ref: str, days_ago: float = 0.0, weight: float = 1.0,
       mentions: int = 1, state: str = "valid") -> Evidence:
    t = NOW - timedelta(days=days_ago)
    return Evidence(ref=ref, observed_at=t.strftime("%Y-%m-%d"),
                    weight=weight, mentions=mentions, state=state)


class TestConfidenceIsPure(unittest.TestCase):
    """置信度是**算出来的**，模型不参与。

    这一条是印象层全部机制的地基：
    模型说「这个印象我比较有信心」是不可靠的（锚定效应），
    所以退场必须是算出来的。
    """

    def test_decay_is_monotonic(self):
        self.assertAlmostEqual(decay(0), 1.0)
        self.assertAlmostEqual(decay(180), 0.367879, places=5)
        self.assertAlmostEqual(decay(360), 0.135335, places=5)

    def test_older_evidence_scores_lower(self):
        fresh = compute_confidence([ev("a", 0)], NOW)
        old = compute_confidence([ev("a", 180)], NOW)
        self.assertGreater(fresh, old)

    def test_weighted_average_is_between_zero_and_one(self):
        e = [ev("a", 0, weight=1.0), ev("b", 200, weight=0.6)]
        c = compute_confidence(e, NOW)
        self.assertGreater(c, 0.0)
        self.assertLess(c, 1.0)

    def test_no_evidence_is_zero(self):
        self.assertEqual(compute_confidence([], NOW), 0.0)

    def test_invalid_evidence_does_not_count(self):
        e = [ev("a", 0), ev("b", 0, state="invalid")]
        # 失效证据被剔除，剩下的那条按新鲜度算（不是精确的 1.0：
        # observed_at 只到「日」，比 NOW 早了几个小时）。
        self.assertGreater(compute_confidence(e, NOW), 0.99)
        self.assertLess(compute_confidence(e, NOW), 1.0)

    def test_same_input_same_output(self):
        e = [ev("a", 3), ev("b", 40)]
        self.assertEqual(compute_confidence(e, NOW),
                         compute_confidence(e, NOW))

    def test_unparsable_date_is_neutral_not_fresh(self):
        """时间读不出来时，**不能**当成「刚刚发生」。

        偏见的方向必须是保守的那一侧：
        让人显得比实际更「新」，正是刻板印象该有的样子。
        """
        e = [Evidence(ref="a", observed_at="不是日期", weight=1.0)]
        neutral = compute_confidence(e, NOW)
        fresh = compute_confidence([ev("a", 0)], NOW)
        self.assertLess(neutral, fresh)


class TestObservationSemantics(unittest.TestCase):
    """「模式」到底是什么：分散在不同日子，而不是说了几次。

    这是印象层最重要的一条判据，也是最容易被做错的一条。
    门槛松一点，模型一句「TA 就是这样」就能固化一条偏见。
    """

    def test_same_day_repeats_are_not_a_pattern(self):
        from tc.memory.impression import observation_units
        e = Evidence(ref="a", observed_at="2026-11-20", weight=1.0,
                     mentions=3, dates=["2026-11-20"])
        self.assertEqual(observation_units(e), 1,
                         "同一天说的三遍是**同一件事**，只算一次观察")

    def test_different_days_are_separate_observations(self):
        from tc.memory.impression import observation_units
        e = Evidence(ref="a", observed_at="2026-11-20", weight=1.0,
                     mentions=3,
                     dates=["2026-08-20", "2026-09-20", "2026-11-20"])
        self.assertEqual(observation_units(e), 3,
                         "三个不同日子 -> 三次观察")

    def test_three_days_make_an_active_impression(self):
        s = InMemoryImpressionStore()
        imp = s.upsert(
            "A", subject="B", key="不喜欢被追问",
            statement="TA 似乎不太喜欢被追问",
            evidence=[Evidence(ref="p_A/a.md#L3", observed_at="2026-08-20",
                               weight=1.0, mentions=1, dates=["2026-08-20"]),
                      Evidence(ref="p_A/b.md#L3", observed_at="2026-09-20",
                               weight=1.0, mentions=1, dates=["2026-09-20"]),
                      Evidence(ref="p_A/c.md#L3", observed_at="2026-11-20",
                               weight=1.0, mentions=1, dates=["2026-11-20"])],
            now=NOW)
        self.assertEqual(imp.status, "active")

    def test_one_day_mentioned_three_times_stays_tentative(self):
        s = InMemoryImpressionStore()
        imp = s.upsert(
            "A", subject="B", key="不喜欢被追问",
            statement="TA 似乎不太喜欢被追问",
            evidence=[Evidence(ref="p_A/a.md#L3", observed_at="2026-11-20",
                               weight=1.0, mentions=3, dates=["2026-11-20"])],
            now=NOW)
        self.assertEqual(imp.status, "tentative",
                         "同一天说三遍不该固化成一条印象")


class TestStatusGate(unittest.TestCase):
    """什么时候才允许一条印象生效。"""

    def test_one_evidence_is_tentative(self):
        s = decide_status(denied=False, confidence=0.99,
                          distinct=1, observations=1)
        self.assertEqual(s, "tentative")

    def test_two_distinct_entries_and_three_observations_is_active(self):
        s = decide_status(denied=False, confidence=0.9,
                          distinct=2, observations=3)
        self.assertEqual(s, "active")

    def test_low_confidence_retires(self):
        s = decide_status(denied=False, confidence=CONF_FLOOR - 0.01,
                          distinct=3, observations=5)
        self.assertEqual(s, "stale")

    def test_denial_wins_over_everything(self):
        s = decide_status(denied=True, confidence=0.99,
                          distinct=5, observations=9)
        self.assertEqual(s, "denied")


class TestImpressionStore(unittest.TestCase):
    """版本化 / 留档 / 证据累积 / 衰减 / 退场 / 否认。"""

    def setUp(self):
        self.s = ImpressionStore(Path(".tmp_tests") / f"imp-{id(self)}")
        self.s.root.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.s.root, ignore_errors=True)

    def _active(self, key="不喜欢被追问", statement="TA 似乎不太喜欢被追问"):
        return self.s.upsert(
            "A", subject="B", key=key, statement=statement,
            evidence=[ev("p_A/a.md#L3", days_ago=0),
                      ev("p_A/b.md#L3", days_ago=4),
                      ev("p_A/c.md#L3", days_ago=11)],
            now=NOW)

    def test_new_impression_starts_tentative(self):
        imp = self.s.upsert("A", subject="B", key="不喜欢被追问",
                            statement="TA 似乎不太喜欢被追问",
                            evidence=[ev("p_A/a.md#L3")], now=NOW)
        self.assertEqual(imp.status, "tentative")
        self.assertFalse(imp.is_active)

    def test_evidence_accumulates_and_activates(self):
        imp = self._active()
        self.assertEqual(imp.status, "active")
        self.assertEqual(len(imp.evidence), 3)
        self.assertGreater(imp.confidence, 0.0)

    def test_same_statement_does_not_create_a_new_version(self):
        a = self._active()
        b = self._active(evidence=None) if False else self.s.upsert(
            "A", subject="B", key="不喜欢被追问",
            statement="TA 似乎不太喜欢被追问",
            evidence=[ev("p_A/d.md#L3", days_ago=1)], now=NOW)
        self.assertEqual(a.id, b.id, "同一件事的新说法不该开新版本")
        self.assertEqual(len(b.evidence), 4, "证据要累积")
        self.assertEqual(self.s.history("A", "不喜欢被追问"), [],
                         "没改主意就不该有历史版本")

    def test_changed_statement_creates_a_version_and_archives_the_old(self):
        a = self._active()
        b = self.s.upsert("A", subject="B", key="不喜欢被追问",
                          statement="TA 现在好像挺愿意聊工作的",
                          evidence=[ev("p_A/d.md#L3")], now=NOW)
        self.assertNotEqual(a.id, b.id, "改主意了要开新版本")
        self.assertEqual(b.supersedes, a.id, "新版本要指回旧版本")
        hist = self.s.history("A", "不喜欢被追问")
        self.assertEqual(len(hist), 1, "旧版本要留档")
        self.assertEqual(hist[0]["id"], a.id)

    def test_decay_makes_it_retire_without_anyone_touching_it(self):
        imp = self._active()
        self.assertEqual(imp.status, "active")
        # 半年之后：同样的证据，只剩权重
        later = NOW + timedelta(days=365)
        imp.confidence = compute_confidence(imp.evidence, later.isoformat())
        imp.status = decide_status(denied=False, confidence=imp.confidence,
                                   distinct=3, observations=3)
        self.assertEqual(imp.status, "stale", "没人改它，它也该自己变淡退场")

    def test_match_returns_only_active_ones(self):
        self._active()
        hits = self.s.match("她是不是不喜欢被追问", "A")
        self.assertEqual(len(hits), 1)

        # 证据不够的（tentative）不进 match
        self.s.upsert("A", subject="B", key="怕猫",
                      statement="TA 似乎有点怕猫", evidence=[ev("p_A/e.md#L3")],
                      now=NOW)
        keys = {h.impression.key for h in self.s.match("怕猫", "A")}
        self.assertNotIn("怕猫", keys)

    def test_denial_stops_it_and_survives_later_observations(self):
        imp = self._active()
        d = self.s.deny("A", imp.key, now=NOW)
        self.assertEqual(d.status, "denied")
        self.assertEqual(self.s.match("不喜欢被追问", "A"), [])
        # 之后的观察**不能**把它复活
        again = self.s.upsert("A", subject="B", key="不喜欢被追问",
                              statement="TA 似乎不太喜欢被追问",
                              evidence=[ev("p_A/f.md#L3")], now=NOW)
        self.assertEqual(again.status, "denied", "用户的否认权高于模型的观察")
        self.assertEqual(self.s.match("不喜欢被追问", "A"), [])

    def test_evidence_dedupes_by_ref(self):
        imp = self.s.upsert(
            "A", subject="B", key="k", statement="TA 似乎不太喜欢被追问",
            evidence=[ev("p_A/a.md#L3", weight=1.0),
                      ev("p_A/a.md#L3", weight=0.6)], now=NOW)
        self.assertEqual(len(imp.evidence), 1,
                         "同一条记忆被指两次只能算一条证据")

    def test_files_are_json_and_readable(self):
        imp = self._active()
        meta = self.s.root / "p_A" / imp.key and None
        dirs = [d for d in (self.s.root / "p_A").iterdir() if d.is_dir()]
        self.assertTrue(dirs, "应该有目录")
        self.assertTrue((dirs[0] / "meta.json").exists())
        self.assertTrue((dirs[0] / "history.json").exists()
                        or len(dirs) == 1)


class TestVisibility(unittest.TestCase):
    """印象按**观察者**分，对方看不到；调解时一条都不给。"""

    def setUp(self):
        self.s = InMemoryImpressionStore()
        self.s.upsert("A", subject="B", key="不喜欢被追问",
                      statement="TA 似乎不太喜欢被追问",
                      evidence=[ev("p_A/a.md#L3", days_ago=0),
                                ev("p_A/b.md#L3", days_ago=5),
                                ev("p_A/c.md#L3", days_ago=12)],
                      now=NOW)

    def test_b_cannot_see_as_impressions(self):
        self.assertEqual(self.s.match("不喜欢被追问", "B"), [])
        self.assertEqual([i.key for i in self.s.list("B")], [])

    def test_a_can_see_own(self):
        self.assertEqual(len(self.s.match("不喜欢被追问", "A")), 1)

    def test_there_is_no_shared_scope(self):
        self.assertNotIn("shared", self.s._observers())


class TestRetrievalIntegration(unittest.TestCase):
    """印象怎么进入检索、怎么呈现给模型。"""

    def _ctx(self, mode="chat", user="A"):
        from tc.memory.scope import make_context
        return make_context(mode, user)

    def test_impressions_are_not_returned_in_mediation(self):
        import shutil
        from tc.plugin.storage import FileStorage
        root = Path(".tmp_tests") / f"impret-{id(self)}"
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        try:
            fs = FileStorage(root)
            fs.impressions.upsert(
                "A", subject="B", key="不喜欢被追问",
                statement="TA 似乎不太喜欢被追问",
                evidence=[ev("p_A/a.md#L3", days_ago=0),
                          ev("p_A/b.md#L3", days_ago=5),
                          ev("p_A/c.md#L3", days_ago=12)],
                now=NOW)
            hits = fs.retriever.search("不喜欢被追问", self._ctx("mediation", "A"))
            self.assertEqual([h for h in hits if h.is_impression], [],
                             "调解形态下不该有任何印象")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_tool_marks_impressions_as_soft_judgements(self):
        import shutil
        from tc.agent.tools import memory_tools
        from tc.plugin.storage import FileStorage
        root = Path(".tmp_tests") / f"imptool-{id(self)}"
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        try:
            fs = FileStorage(root)
            fs.impressions.upsert(
                "A", subject="B", key="不喜欢被追问",
                statement="TA 似乎不太喜欢被追问",
                evidence=[ev("p_A/a.md#L3", days_ago=0),
                          ev("p_A/b.md#L3", days_ago=5),
                          ev("p_A/c.md#L3", days_ago=12)],
                now=NOW)
            from tc.memory.scope import make_context
            tools = {t.name: t for t in memory_tools(fs, store=fs)}
            # 印象在 p_A（私密）-> 未授权时**不进**工具输出（v4.9 闸门）
            out = tools["search_memory"].handler(
                {"query": "她是不是不喜欢被追问"}, self._ctx("chat", "A"))
            self.assertNotIn("印象", out, "未授权的私密层不该给模型")
            out_imp = tools["list_impressions"].handler({}, self._ctx("chat", "A"))
            self.assertNotIn("TA 似乎不太喜欢被追问", out_imp,
                             "未授权的私密层不该给模型")
            # 对方看不到
            out_b = tools["search_memory"].handler(
                {"query": "她是不是不喜欢被追问"}, self._ctx("chat", "B"))
            self.assertNotIn("TA 似乎不太喜欢被追问", out_b)
            # 授权后才进，而且必须看起来不像事实
            ctx_ok = make_context("chat", "A", release=frozenset({"p_A"}))
            out2 = tools["search_memory"].handler(
                {"query": "她是不是不喜欢被追问"}, ctx_ok)
            self.assertIn("印象", out2)
            self.assertIn("软判断", out2, "印象必须看起来不像事实")
            out_imp2 = tools["list_impressions"].handler({}, ctx_ok)
            self.assertIn("TA 似乎不太喜欢被追问", out_imp2)
            self.assertIn("软判断", out_imp2)
        finally:
            shutil.rmtree(root, ignore_errors=True)


class TestSearchToolRegression(unittest.TestCase):
    """**P0 故障的守门测试**。

    v4.8 实测：记忆检索工具的 search 签名少了 floor / expand 两个可选参数，
    工具每次调用都抛 TypeError，异常被工具层 except 吞掉，
    模型看到「检索失败」后自动改用 list_shared 倾倒整个共享层——
    **功能降级但看起来完全正常**，评测指标也是绿的。

    所以这里钉的是「工具返回的内容」而不只是「工具被调用了」。
    """

    def test_search_tool_returns_the_memory_not_an_error(self):
        import shutil
        from tc.agent.tools import memory_tools
        from tc.plugin.storage import FileStorage
        from tc.memory.scope import make_context
        root = Path(".tmp_tests") / f"srch-{id(self)}"
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        try:
            fs = FileStorage(root)
            fs.append("shared", "约定", "10 月 25 号一起去美术馆看展")
            tools = {t.name: t for t in memory_tools(fs, store=fs)}
            out = tools["search_memory"].handler(
                {"query": "美术馆"}, make_context("chat", "A"))
            self.assertNotIn("检索失败", out)
            self.assertIn("美术馆", out)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_orchestrator_gets_a_real_retriever(self):
        """编排层拿到的必须是**检索器**，不是存储。

        存储的 search 没有 strong_floor / floor / expand 参数——
        拿错了就是上面那个 P0。
        """
        import shutil
        from tc.plugin.storage import FileStorage
        root = Path(".tmp_tests") / f"orch-{id(self)}"
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        try:
            from tc.plugin import ThirdChair
            from tc.llm.providers.base import MockTarget
            chair = ThirdChair(target=MockTarget("mock", is_local=True),
                              root=root)
            try:
                r = chair.orchestrator.retriever
                self.assertTrue(hasattr(r, "strong_floor"),
                                "编排层的检索器必须有 strong_floor")
            finally:
                chair.close()
        finally:
            shutil.rmtree(root, ignore_errors=True)


class TestSemanticMerge(unittest.TestCase):
    """主题词不稳定时，要能按**语义**归并成同一条印象。

    为什么必须测（v4.8 实测出来的）：
        模型给的主题词不稳定——同一件事的三种说法，
        模型给出三个不同的主题词。主题词一散，印象就碎成一片，
        每条都只有一次观察，**永远攒不够门槛**，整个印象层等于没做。
        所以归并必须发生在**代码**里，而不是靠提示词求模型。
    """

    def setUp(self):
        self.s = InMemoryImpressionStore()
        self.emb = _onnx_embedder()
        if self.emb is None:
            self.skipTest("没有 ONNX 嵌入器（语义归并需要真嵌入）")

    def test_same_topic_different_key_merges(self):
        a = self.s.upsert("A", subject="B", key="回避谈工作",
                           statement="她似乎不太愿意谈工作上的事，倾向于回避正面回答。",
                           evidence=[ev("p_A/a.md#L3", days_ago=20)], now=NOW, embedder=self.emb)
        b = self.s.upsert("A", subject="B", key="回避谈项目进展",
                           statement="她似乎不太愿意主动聊项目进展，被问到时倾向简短应付。",
                           evidence=[ev("p_A/b.md#L3", days_ago=5)], now=NOW, embedder=self.emb)
        self.assertEqual(a.id, b.id, "同一件事的不同说法要归并成一条")
        self.assertEqual(a.key, "回避谈工作", "归并后沿用原主题词")
        self.assertEqual(len(b.evidence), 2, "证据要累积")

    def test_different_topics_do_not_merge(self):
        self.s.upsert("A", subject="B", key="回避谈工作",
                      statement="她似乎不太愿意谈工作上的事，倾向于回避正面回答。",
                      evidence=[ev("p_A/a.md#L3", days_ago=20)], now=NOW, embedder=self.emb)
        b = self.s.upsert("A", subject="B", key="喜欢猫",
                          statement="她似乎特别喜欢猫，看到猫就会凑上去。",
                          evidence=[ev("p_A/b.md#L3", days_ago=5)], now=NOW, embedder=self.emb)
        self.assertNotEqual(b.key, "回避谈工作", "不同的事不能归并")

    def test_denial_cannot_be_bypassed_by_a_new_key(self):
        """用户否认过的印象，换个主题词绕不过去。

        否则「用户的否认权高于模型的归纳」就成了一句空话。
        """
        d = self.s.upsert("A", subject="B", key="不喜欢被追问",
                          statement="TA 似乎不太喜欢被追问，问了就敷衍两句然后岔开话题。",
                          evidence=[ev("p_A/a.md#L3", days_ago=20)], now=NOW, embedder=self.emb)
        self.s.deny("A", d.key, now=NOW)
        again = self.s.upsert("A", subject="B", key="回避追问",
                              statement="对方好像不太愿意被追问私事，被问到会转移话题。",
                              evidence=[ev("p_A/b.md#L3", days_ago=5)], now=NOW, embedder=self.emb)
        self.assertEqual(again.status, "denied",
                         "换个主题词也绕不过用户的否认")
        self.assertEqual(self.s.match("不喜欢被追问", "A"), [])

    def test_without_embedder_nothing_merges(self):
        """没有嵌入器就不归并：宁可碎，不要错并。"""
        s2 = InMemoryImpressionStore()
        a = s2.upsert("A", subject="B", key="k1", statement="同一件事",
                      evidence=[ev("p_A/a.md#L3")], now=NOW)
        b = s2.upsert("A", subject="B", key="k2", statement="同一件事",
                      evidence=[ev("p_A/b.md#L3")], now=NOW)
        self.assertNotEqual(a.id, b.id)


def _onnx_embedder():
    """能用的 ONNX 嵌入器；没有就返回 None（对应测试跳过）。"""
    from pathlib import Path as _P
    root = _P(__file__).resolve().parent.parent
    model = root / "models" / "embedder" / "model.onnx"
    if not model.exists():
        return None
    try:
        from tc.infra.embedder import OnnxEmbedder
        return OnnxEmbedder(root / "models" / "embedder")
    except Exception:
        return None


if __name__ == "__main__":
    unittest.main()
