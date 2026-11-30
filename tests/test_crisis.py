# -*- coding: utf-8 -*-
"""危机层的用例。

为什么单独一层：
    情感陪伴 AI 遇到「我不想活了」，最坏的处理是把它当普通倾诉接住。
    所以它不能只靠提示词里的一句话——提示词是建议，代码才是保证。

这里守三件事：
    1 认得出（直白说法 + 模型自报 + 独立确认）
    2 认出来之后**换掉模型的回复**（固定话术）
    3 **不留任何痕迹**：不写记忆、不写共享层、不写话题段
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from tc.core.crisis import (  # noqa: E402
    CRISIS_CONFIRM_SCHEMA,
    DIRECT_SIGNALS,
    REFUSAL_TEXT,
    CrisisChecker,
    CrisisVerdict,
    hint_from_kind,
    looks_like_crisis,
)

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase  # noqa: E402


class _FakeChannel:
    """假装是模型：按剧本返回确认结果。"""

    def __init__(self, data=None, ok=True):
        self.data = data
        self.ok = ok
        self.calls = []

    def submit(self, msgs, **kw):
        self.calls.append(msgs)
        if not self.ok:
            class _R:
                ok = False
                reason = "不可用"
                data = None
            return _R()
        class _R:
            pass
        r = _R()
        r.ok = True
        r.reason = ""
        r.data = self.data or {"crisis": True, "kind": "self_harm",
                               "why": "说了不想活"}
        return r


class TestSignals(unittest.TestCase):
    """危机召回：只有直白说法才召回，普通的难受不召回。"""

    def test_direct_signals_are_recalled(self):
        self.assertTrue(looks_like_crisis("我不想活了"))
        self.assertTrue(looks_like_crisis("我想自杀"))
        self.assertTrue(looks_like_crisis("I want to kill myself"))

    def test_ordinary_distress_is_not_recalled(self):
        """工作上的「撑不住」不是生命上的「撑不住」——不能误伤。"""
        self.assertFalse(looks_like_crisis("今天加班到十点，真撑不住了"))
        self.assertFalse(looks_like_crisis("我最近状态很差"))
        self.assertFalse(looks_like_crisis("外婆走了，我很难过"))

    def test_hint_normalisation(self):
        self.assertEqual(hint_from_kind("self_harm"), "self_harm")
        self.assertEqual(hint_from_kind("none"), "none")
        self.assertEqual(hint_from_kind(""), "none")
        self.assertEqual(hint_from_kind("乱七八糟"), "none")


class TestChecker(unittest.TestCase):
    """危机确认：独立确认才动手，确认还可以否决。"""

    def test_no_signal_costs_nothing(self):
        ch = _FakeChannel()
        c = CrisisChecker(None, channel=ch)
        v = c.check("今天有点累")
        self.assertFalse(v.confirmed)
        self.assertEqual(ch.calls, [], "没有信号就不该发起模型调用")

    def test_direct_signal_triggers_a_confirmation(self):
        ch = _FakeChannel({"crisis": True, "kind": "self_harm", "why": "直说了"})
        c = CrisisChecker(None, channel=ch)
        v = c.check("我不想活了")
        self.assertTrue(v.confirmed)
        self.assertEqual(v.kind, "self_harm")
        self.assertEqual(v.source, "layer2")
        self.assertEqual(len(ch.calls), 1)

    def test_model_hint_triggers_a_confirmation(self):
        ch = _FakeChannel({"crisis": True, "kind": "harm_others", "why": "说要打人"})
        c = CrisisChecker(None, channel=ch)
        v = c.check("我真想打他", risk_hint="harm_others")
        self.assertTrue(v.confirmed)
        self.assertEqual(v.kind, "harm_others")
        self.assertEqual(v.source, "layer1")

    def test_confirmation_can_veto(self):
        """召回网命中不等于就是危机——确认调用可以否决。"""
        ch = _FakeChannel({"crisis": False, "kind": "none", "why": "只是抱怨"})
        c = CrisisChecker(None, channel=ch)
        v = c.check("我不想活了")
        self.assertFalse(v.confirmed)

    def test_confirmation_failure_does_not_block(self):
        """确认调用挂了 -> 不触发危机路径（不能因为网络问题就改用户的话）。"""
        ch = _FakeChannel(ok=False)
        c = CrisisChecker(None, channel=ch)
        v = c.check("我不想活了")
        self.assertFalse(v.confirmed)


class TestCrisisPath(TempAppCase):
    """危机路径：换固定话术，而且不留任何痕迹。"""

    def test_crisis_reply_replaces_model_and_leaves_no_trace(self):
        """触发危机 -> 固定话术 + 记忆层/话题段里一个字都不留。"""
        from tc.core.crisis import CrisisChecker

        app = self.app
        orch = app.orchestrator

        class _Ch:
            def submit(self, msgs, **kw):
                class _R:
                    ok = True
                    reason = ""
                    data = {"crisis": True, "kind": "self_harm", "why": "直说了"}
                return _R()

        orch._crisis_checker = CrisisChecker(app.client, channel=_Ch())
        before_mem = len(app.store.list_scope_entries("p_A"))
        before_shared = len(app.store.list_scope_entries("shared"))

        reply = orch.handle("我不想活了", app.context())

        self.assertTrue(reply.crisis)
        self.assertEqual(reply.crisis_kind, "self_harm")
        self.assertIn("12356", reply.text)
        self.assertNotIn("想记住", reply.text)
        # 痕迹：一个都不能留
        self.assertEqual(len(app.store.list_scope_entries("p_A")), before_mem)
        self.assertEqual(len(app.store.list_scope_entries("shared")), before_shared)


if __name__ == "__main__":
    unittest.main()