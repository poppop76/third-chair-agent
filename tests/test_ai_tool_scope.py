# -*- coding: utf-8 -*-
"""工具层的可见性过滤：能离开本机的内容，才允许进入检索结果。

为什么过滤要放在**检索之前**，而不是发出去之后拦：
    检索结果是通过**工具消息**回灌进上下文的，
    已经拼进 messages 的内容事后拦不住。
    **决策权必须在检索之前**——不放行的内容，
    根本就不要进检索结果。

已有的 test_privacy_gate.py 测的是**端到端抓包**（远端实际收到了什么）；
这里测的是**这个决策函数本身**的边界，尤其是几条容易漏的：
    - 授权只能放开**自己的**私密层，不能放开对方的；
    - 记账要记「真正放进去了几条」，不是「本来该放几条」。

记账是闸门的输入：闸门判断「这次能不能发往远端」，
依据就是「注入了哪些层」——
而这个数在 v4.9 之前**从来没被设置过**，于是两条本该拦住的规则全是空转。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tc.agent.tools import _filter_out, _may_leave     # noqa: E402
from tc.core.protocol import PRIVATE_SCOPES, SHARED      # noqa: E402
from tc.memory.scope import make_context                 # noqa: E402


class _Hit:
    """最小召回结果：只有 scope 和内容。"""

    def __init__(self, scope: str, text: str = "x"):
        self.scope = scope
        self.text = text


class TestMayLeave(unittest.TestCase):
    """这一层的内容能不能离开本机。"""

    def test_shared_always_may_leave(self):
        ctx = make_context("chat", "A")
        self.assertTrue(_may_leave(SHARED, ctx))

    def test_private_needs_release(self):
        """私密层要进上下文，得产品开关打开（release）。

        release 是**产品开关**（AI 能不能用你私下说过的事），
        不是安全开关——安全由 allowed_scopes 挡。
        """
        ctx = make_context("chat", "A")
        self.assertFalse(_may_leave("p_A", ctx))

    def test_private_with_release_may_leave(self):
        ctx = make_context("chat", "A", release=frozenset({"p_A"}))
        self.assertTrue(_may_leave("p_A", ctx))

    def test_release_does_not_open_the_other_side(self):
        """授权只能放开**自己的**私密层。

        A 授权自己的 p_A，不等于 A 能读 p_B——
        跨用户隔离由 allowed_scopes 硬保证，与授权无关。
        """
        ctx = make_context("chat", "A", release=frozenset({"p_A"}))
        self.assertFalse(_may_leave("p_B", ctx))

    def test_release_cannot_be_invented_by_the_model(self):
        """release 来自代码构造的 Context，不是模型能填的字段。"""
        ctx = make_context("chat", "A")
        self.assertFalse(_may_leave("p_A", ctx))
        self.assertEqual(ctx.release, frozenset())

    def test_no_context_means_only_shared(self):
        self.assertTrue(_may_leave(SHARED, None))
        self.assertFalse(_may_leave("p_A", None))

    def test_unknown_scope_is_blocked(self):
        """不认识的层名一律不放行——白名单而不是黑名单。"""
        ctx = make_context("chat", "A", release=frozenset({"p_A"}))
        self.assertFalse(_may_leave("p_C", ctx))
        self.assertFalse(_may_leave("", ctx))


class TestFilterOut(unittest.TestCase):
    """过滤 + 记账。"""

    def test_unauthorized_hits_are_dropped(self):
        ctx = make_context("chat", "A")
        hits = [_Hit(SHARED, "共同的"), _Hit("p_A", "私密的")]
        kept = _filter_out(hits, ctx)
        self.assertEqual([h.text for h in kept], ["共同的"])

    def test_authorized_hits_are_kept(self):
        ctx = make_context("chat", "A", release=frozenset({"p_A"}))
        hits = [_Hit(SHARED, "共同的"), _Hit("p_A", "私密的")]
        kept = _filter_out(hits, ctx)
        self.assertEqual(len(kept), 2)

    def test_injection_is_recorded_for_kept_hits(self):
        """闸门要有输入，先得有人记账。"""
        ctx = make_context("chat", "A")
        _filter_out([_Hit(SHARED), _Hit(SHARED), _Hit("p_A")], ctx)
        self.assertIn(SHARED, ctx.injected_scopes)
        self.assertNotIn("p_A", ctx.injected_scopes,
                         "被丢掉的内容不该记账——否则闸门会误以为它发出去了")

    def test_injection_counts_match_the_kept_hits(self):
        ctx = make_context("chat", "A", release=frozenset({"p_A"}))
        _filter_out([_Hit(SHARED), _Hit(SHARED), _Hit("p_A")], ctx)
        self.assertEqual(ctx.injection.counts.get(SHARED), 2)
        self.assertEqual(ctx.injection.counts.get("p_A"), 1)

    def test_no_context_keeps_only_shared(self):
        hits = [_Hit(SHARED, "共同的"), _Hit("p_A", "私密的")]
        kept = _filter_out(hits, None)
        self.assertEqual([h.text for h in kept], ["共同的"])

    def test_filtering_does_not_mutate_the_input_list(self):
        ctx = make_context("chat", "A")
        hits = [_Hit(SHARED), _Hit("p_A")]
        _filter_out(hits, ctx)
        self.assertEqual(len(hits), 2)

    def test_empty_input_is_fine(self):
        ctx = make_context("chat", "A")
        self.assertEqual(_filter_out([], ctx), [])
        self.assertEqual(ctx.injected_scopes, frozenset())


class TestScopeConstants(unittest.TestCase):
    """层的定义：白名单，不是黑名单。"""

    def test_private_scopes_are_exactly_the_two_person_layers(self):
        self.assertEqual(PRIVATE_SCOPES, frozenset({"p_A", "p_B"}))

    def test_shared_is_not_private(self):
        self.assertNotIn(SHARED, PRIVATE_SCOPES)


if __name__ == "__main__":
    unittest.main()