"""路由与隐私闸门。"""

from __future__ import annotations
import sys
from pathlib import Path

import unittest

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase
from tc.core.protocol import PRIVATE_SCOPES
from tc.memory.scope import make_context, with_injected
from tc.llm.client import PrivacyViolation
from tc.llm.providers.base import MockTarget
from tc.llm.router import pick


class TestRouter(unittest.TestCase):
    """路由：翻译与陪伴都优先远端。"""

    def test_translate_prefers_remote(self):
        ctx = make_context("chat", "A")
        self.assertEqual(pick("translate", ctx).layer, "remote")

    def test_chat_prefers_remote(self):
        """陪伴对话走远端（v4.9）。

        为什么改了：手机是主场景，而手机跑不动本地模型；
        把本地模型搬到服务器上它就不再是「本地」，
        成本还比按量调 API 更贵。所以**一个模型全搞定**。
        """
        ctx = make_context("chat", "A")
        self.assertEqual(pick("chat", ctx).layer, "remote")

    def test_everything_prefers_remote(self):
        """现在没有本地档，所有用途都走远端。"""
        for purpose in ("chat", "translate", "judge", "extract", "critic"):
            ctx = make_context("chat", "A")
            self.assertEqual(pick(purpose, ctx).layer, "remote", purpose)


class TestPrivacyGate(TempAppCase):
    """隐私闸门在路由这一层也要生效。"""

    def test_private_context_may_reach_remote(self):
        """己方私密层不再被拦（v4.22 改）。

        对方那层由 allowed_scopes 挡，不在这里挡。
        """
        ctx = with_injected(self.app.context(), ["p_A"])
        remote = MockTarget("mock:remote", is_local=False)
        try:
            self.app.client._assert_privacy(remote, ctx)
        except Exception as e:                           # noqa: BLE001
            self.fail(f"己方私密层不该被拦：{type(e).__name__}: {e}")

    def test_clean_context_may_reach_remote(self):
        """没有私密层注入时，远端当然放行。"""
        ctx = with_injected(self.app.context(), ["shared"])
        remote = MockTarget("mock:remote", is_local=False)
        try:
            self.app.client._assert_privacy(remote, ctx)
        except Exception as e:                           # noqa: BLE001
            self.fail(f"干净上下文不该被拦：{type(e).__name__}: {e}")

    def test_local_target_always_allowed(self):
        """本地目标永远放行——它本来就不出设备。"""
        ctx = with_injected(self.app.context(), list(PRIVATE_SCOPES))
        local = MockTarget("mock:local", is_local=True)
        try:
            self.app.client._assert_privacy(local, ctx)
        except Exception as e:                           # noqa: BLE001
            self.fail(f"本地目标不该被拦：{type(e).__name__}: {e}")

    def test_authorized_private_may_reach_remote(self):
        """**明确授权**之后，私密层可以随对话进模型。

        这一项挡的不是跨用户泄露（那由 allowed_scopes 挡），
        挡的是「AI 能不能翻出你私下说过的事来回应你」。
        """
        ctx = make_context("chat", "A", release=frozenset({"p_A"}))
        with_injected(ctx, ["p_A"])
        remote = MockTarget("mock:remote", is_local=False)
        try:
            self.app.client._assert_privacy(remote, ctx)
        except Exception as e:                           # noqa: BLE001
            self.fail(f"授权后的私密层不该被拦：{type(e).__name__}: {e}")


if __name__ == "__main__":
    unittest.main()
