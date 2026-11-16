"""路由与隐私闸门。"""

from __future__ import annotations

import unittest

from helpers import TempAppCase
from tc.core.protocol import PRIVATE_SCOPES
from tc.memory.scope import make_context, with_injected
from tc.llm.client import PrivacyViolation
from tc.llm.providers.base import MockTarget
from tc.llm.router import pick


class TestRouter(unittest.TestCase):
    def test_translate_prefers_remote(self):
        ctx = make_context("chat", "A")
        self.assertEqual(pick("translate", ctx).layer, "remote")

    def test_chat_prefers_local(self):
        ctx = make_context("chat", "A")
        self.assertEqual(pick("chat", ctx).layer, "local")

    def test_private_injection_overrides_remote_preference(self):
        ctx = with_injected(make_context("chat", "A"), ["p_A"])
        self.assertEqual(pick("translate", ctx).layer, "local")
        self.assertIn("隐私", pick("translate", ctx).reason)


class TestPrivacyGate(TempAppCase):
    def test_private_context_cannot_reach_remote(self):
        ctx = with_injected(self.app.context(), ["p_A"])
        remote = MockTarget("mock:remote", is_local=False)
        with self.assertRaises(PrivacyViolation):
            self.app.client._assert_privacy(remote, ctx)

    def test_clean_context_may_reach_remote(self):
        ctx = with_injected(self.app.context(), ["shared"])
        remote = MockTarget("mock:remote", is_local=False)
        self.app.client._assert_privacy(remote, ctx)   # 不应抛错

    def test_local_target_always_allowed(self):
        ctx = with_injected(self.app.context(), list(PRIVATE_SCOPES))
        self.app.client._assert_privacy(MockTarget("mock:local", is_local=True), ctx)


if __name__ == "__main__":
    unittest.main()
