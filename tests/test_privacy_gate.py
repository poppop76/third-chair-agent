# -*- coding: utf-8 -*-
"""隐私闸门：私密记忆**不许**出网。

这一组测试是为了钉住一个**曾经真的发生过**的洞（v4.9 查出来的）：

    闸门判断「这次能不能发往远端」的依据是
    「注入了哪些层」——而这个数**从来没被设置过**。
    于是两条本该拦住的规则全是空转，
    而检索结果是通过**工具消息**回灌的，事后也拦不住。
    结果：**私密记忆的原文一直在发给远端模型**
    （实测 5 次远端调用里有 2 次带着私密原文）。

所以这里不测「闸门函数返回什么」，
而是**在远端装一个间谍**，看它到底收到了什么——
「我们保证了」不算数，**抓包才算数**。
"""
from __future__ import annotations

import json
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.llm.client import Client, PrivacyViolation      # noqa: E402
from tc.llm.providers.base import MockTarget            # noqa: E402
from tc.memory.scope import make_context, with_injected   # noqa: E402


class SpyTarget:
    """假装是远端：**记录它收到的每一条消息**。

    它还会**真的驱动一轮工具调用**（先要查记忆、再提交）——
    只会返回罐头回答的 mock 走不到工具那条路，
    那样测出来的「没有泄露」什么都不能证明。
    """

    is_local = False
    supports_json_schema = True
    name = "spy-remote"

    def __init__(self, query: str = "工作变动"):
        self.received: list[str] = []
        self.query = query
        self.calls = 0

    def chat(self, messages, **kw):
        self.received.append(
            "\n".join(str(m.get("content", "")) for m in messages))
        self.calls += 1
        if self.calls == 1:
            return {"content": "", "usage": {},
                    "tool_calls": [{"id": "t1", "name": "search_memory",
                                    "arguments": json.dumps({"query": self.query})}]}
        return {"content": "", "usage": {},
                "tool_calls": [{"id": "t2", "name": "submit",
                                "arguments": json.dumps({
                                    "reply": "知道了。",
                                    "state": "neutral",
                                    "wants_continue": True,
                                    "addressing_partner": False,
                                    "worth_remembering": False,
                                })}]}

    def chat_stream(self, messages, **kw):
        self.received.append(
            "\n".join(str(m.get("content", "")) for m in messages))
        return iter(())

    def leaked(self, needle: str) -> int:
        return sum(1 for blob in self.received if needle in blob)


class TestGateUnit(unittest.TestCase):
    """闸门本身：授权放行，未授权拦下。"""

    def setUp(self):
        self.remote = MockTarget("mock:remote", is_local=False)
        self.client = Client(
            local=MockTarget("mock:local", is_local=True), remote=self.remote)

    def test_own_private_is_not_blocked(self):
        """己方私密层**不再**被拦（v4.22 改）。

        保护的对象一直是对方，不是模型服务商。
        模型看不到私下说的话，就接不住情绪。
        """
        ctx = with_injected(make_context("chat", "A"), ["p_A"])
        try:
            self.client._assert_privacy(self.remote, ctx)
        except Exception as e:                           # noqa: BLE001
            self.fail(f"己方私密层不该被拦：{type(e).__name__}: {e}")

    def test_authorized_private_passes(self):
        """**明确授权**之后，私密层可以随对话进模型（不该被拦）。

        写成 try/except + fail，而不是「直接调、不抛就算过」：
        后者在闸门被改成什么都不做时依然是绿的，
        而且失败时没有一句人话告诉你是哪一条没过。
        """
        ctx = make_context("chat", "A", release=frozenset({"p_A"}))
        with_injected(ctx, ["p_A"])
        try:
            self.client._assert_privacy(self.remote, ctx)
        except Exception as e:                           # noqa: BLE001
            self.fail(f"授权后的私密层不该被拦：{type(e).__name__}: {e}")

    def test_shared_always_passes(self):
        """共享层双方都知道，永远可以出网。"""
        ctx = with_injected(make_context("chat", "A"), ["shared"])
        try:
            self.client._assert_privacy(self.remote, ctx)
        except Exception as e:                           # noqa: BLE001
            self.fail(f"共享层不该被拦：{type(e).__name__}: {e}")


class TestToolLevelFilter(unittest.TestCase):
    """工具层：**不放行的层根本不要进检索结果**。

    为什么在工具层而不是发出去之后拦：
        检索结果是通过工具消息回灌进上下文的，
        已经拼进 messages 的内容事后拦不住。
        **决策权必须在检索之前。**
    """

    SECRET_TAIL = "还没跟家里说"

    def _tools(self, fs):
        from tc.agent.tools import memory_tools
        return {t.name: t for t in memory_tools(fs, store=fs)}

    def _fs(self):
        from tc.plugin.storage import FileStorage
        root = ROOT / ".tmp_tests" / f"gate-{id(self)}"
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        fs = FileStorage(root)
        # 把强相关线放开：测试环境用的是哈希嵌入器（语义弱），
        # 线太高会**什么都召不回**——那样「没泄露」是假通过。
        fs.retriever.strong_floor = 0.0
        fs.append("p_A", "事件", "她上周说要去换工作但还没跟家里说")
        fs.append("shared", "约定", "我们约好 11 月 22 号一起去看展")
        return fs, root

    def test_private_not_included_without_release(self):
        """产品开关关着的时候，己方私密层也不进上下文。

        这是**产品选择**（AI 能不能用你私下说过的事），
        不是安全闸——安全由 allowed_scopes 保证。
        """
        fs, root = self._fs()
        try:
            tools = self._tools(fs)
            out = tools["search_memory"].handler(
                {"query": "工作变动 看展"},
                make_context("chat", "A"))
            self.assertNotIn(self.SECRET_TAIL, out, "开关关着不该给模型")
            self.assertIn("看展", out, "共享层照常")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_private_included_with_release(self):
        fs, root = self._fs()
        try:
            tools = self._tools(fs)
            out = tools["search_memory"].handler(
                {"query": "工作变动 看展"},
                make_context("chat", "A", release=frozenset({"p_A"})))
            self.assertIn(self.SECRET_TAIL, out)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_partner_never_sees_my_private(self):
        """跨用户隔离：对方永远读不到我的私密层。

        这一条由 allowed_scopes 硬保证，**与授权无关**——
        授权只放开「我自己的私密层给模型」，绝不影响「对方读不到」。
        """
        fs, root = self._fs()
        try:
            tools = self._tools(fs)
            out = tools["search_memory"].handler(
                {"query": "工作变动"},
                make_context("chat", "B", release=frozenset({"p_B"})))
            self.assertNotIn(self.SECRET_TAIL, out)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_injection_is_recorded(self):
        """注入记账：闸门要有输入，先得有人记账。"""
        fs, root = self._fs()
        try:
            tools = self._tools(fs)
            ctx = make_context("chat", "A", release=frozenset({"p_A"}))
            tools["search_memory"].handler({"query": "工作变动 看展"}, ctx)
            self.assertIn("p_A", ctx.injected_scopes)
            self.assertIn("shared", ctx.injected_scopes)
        finally:
            shutil.rmtree(root, ignore_errors=True)


class TestNoLeakEndToEnd(unittest.TestCase):
    """**端到端抓包**：私密记忆到底有没有出网。

    这是最重要的一条测试：
        它不看任何「我们保证了」的标志，
        只看远端**实际收到**了什么。
    """

    SECRET = "她上周说要去换工作但还没跟家里说"
    TAIL = "还没跟家里说"

    def _run(self, *, release):
        from tc.plugin import ThirdChair
        work = ROOT / ".tmp_tests" / f"e2e-{id(self)}"
        if work.exists():
            shutil.rmtree(work)
        (work / "memories").mkdir(parents=True)
        (work / "state").mkdir(parents=True)
        spy = SpyTarget(query="工作变动")
        chair = ThirdChair(local=MockTarget("mock:local", is_local=True),
                           remote=spy, root=work)
        chair.cloud_private = release
        chair.storage.retriever.strong_floor = 0.0
        chair.storage.append("p_A", "事件", self.SECRET)
        try:
            chair.chat("她最近工作上的事怎么样了？", user="A")
        finally:
            chair.close()
        return spy

    def test_no_release_means_nothing_leaks(self):
        """开关关着 = 私密原文不出现在远端收到的任何消息里。

        v4.22 的边界反转改的是「己方可见时能不能给模型」，
        这一条测的是「开关关着时能不能翻出你私下说过的话」——没松过。
        """
        spy = self._run(release=False)
        self.assertEqual(spy.leaked(self.TAIL), 0,
                         "开关关着时私密原文不该出现在远端收到的任何消息里")

    def test_release_means_it_can_appear(self):
        """授权之后它**会**出现——这说明闸门是真的在起作用，
        而不是「反正也不会被检索到」。"""
        spy = self._run(release=True)
        self.assertGreater(spy.leaked(self.TAIL), 0,
                           "授权后应该能被检索到（否则这个测试没有区分力）")


if __name__ == "__main__":
    unittest.main()
