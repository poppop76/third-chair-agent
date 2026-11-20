# -*- coding: utf-8 -*-
"""插件层测试：可嵌入性、隔离、硬门、公开契约。

这些用例守护的是「能塞进别人项目里」这件事本身。
插件层的失败模式往往不表现为报错，而表现为：
    - 悄悄改了宿主的环境变量；
    - 悄悄在宿主的工作目录里建了目录；
    - 悄悄要求 numpy / Ollama 才能 import；
    - 悄悄读了一份宿主根本不知道存在的 config.toml。
所以这些都要用断言钉死。
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import ROOT, make_tempdir, remove_tempdir
from tc.llm.providers.base import MockTarget
from tc.mediation.session import MediationProtocolError
from tc.plugin import (
    AsyncThirdChair, FileStorage, InMemoryStorage, MemoryRejected, PluginError,
    Provider, ProviderError, ThirdChair, openai_compatible,
)
from tc.plugin import results as results_mod
from tc.plugin import storage as storage_mod


# ---------------- A. 嵌入契约 ----------------

class TestEmbedContract(unittest.TestCase):
    """零布局依赖 / 零全局副作用 / 惰性依赖。"""

    def test_import_plugin_does_not_pull_numpy(self):
        """只要翻译能力的主机项目不该被迫装 numpy。"""
        code = (
            "import sys; sys.path.insert(0, r'%s');"
            "import tc.plugin;"
            "print('numpy' in sys.modules)" % (ROOT / "src")
        )
        out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                             text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "False",
                         out.stdout + out.stderr)

    def test_construction_does_not_mutate_environ(self):
        before = dict(os.environ)
        chair = ThirdChair(target=MockTarget("mock", is_local=True))
        self.assertEqual(dict(os.environ), before)
        chair.close()

    def test_construction_does_not_write_to_cwd(self):
        tmp = make_tempdir("plugin-cwd-")
        cwd = Path.cwd()
        try:
            os.chdir(tmp)
            chair = ThirdChair(target=MockTarget("mock", is_local=True))
            chair.close()
            leftovers = [p.name for p in tmp.iterdir()]
            self.assertEqual(leftovers, [],
                             f"插件往工作目录写了东西：{leftovers}")
        finally:
            os.chdir(cwd)
            remove_tempdir(tmp)

    def test_construction_does_not_need_config_toml(self):
        tmp = make_tempdir("plugin-noconf-")
        cwd = Path.cwd()
        try:
            os.chdir(tmp)
            chair = ThirdChair(target=MockTarget("mock", is_local=True))
            self.assertIsInstance(chair.storage, InMemoryStorage)
            chair.close()
        finally:
            os.chdir(cwd)
            remove_tempdir(tmp)

    def test_plugin_never_reads_config_toml(self):
        """源码里不许出现 load_config —— 那是本项目的布局。"""
        src = ROOT / "src" / "tc" / "plugin"
        for py in src.rglob("*.py"):
            text = py.read_text(encoding="utf-8")
            self.assertNotIn("load_config(", text, f"{py} 不该读 config.toml")
            self.assertNotIn("load_env(", text, f"{py} 不该读 .env")


# ---------------- B. 装配 ----------------

class TestAssembly(unittest.TestCase):
    def test_requires_an_endpoint(self):
        with self.assertRaises(PluginError):
            ThirdChair()

    def test_provider_builds_target(self):
        p = openai_compatible("https://example.invalid/v1", "m1", "secret")
        tgt = p.build()
        self.assertEqual(tgt.base_url, "https://example.invalid/v1")
        self.assertEqual(tgt.model, "m1")
        self.assertFalse(tgt.is_local)

    def test_remote_provider_without_key_rejected(self):
        with self.assertRaises(ProviderError):
            Provider(base_url="https://example.invalid/v1", model="m").build()

    def test_local_provider_is_marked_local(self):
        from tc.plugin import ollama
        tgt = ollama(model="qwen2.5:3b").build()
        self.assertTrue(tgt.is_local)

    def test_single_model_serves_every_purpose(self):
        tgt = MockTarget("mock", is_local=True)
        chair = ThirdChair(target=tgt)
        self.assertIs(chair.client.local, tgt)
        self.assertIsNone(chair.client.remote)
        chair.close()

    def test_local_and_remote_can_be_split(self):
        loc = MockTarget("local", is_local=True)
        rem = MockTarget("remote", is_local=False)
        chair = ThirdChair(local=loc, remote=rem)
        self.assertIs(chair.client.local, loc)
        self.assertIs(chair.client.remote, rem)
        chair.close()


# ---------------- C. 记忆能力 ----------------

class TestMemoryAPI(unittest.TestCase):
    def setUp(self):
        self.chair = ThirdChair(target=MockTarget("mock", is_local=True),
                                storage=InMemoryStorage())

    def tearDown(self):
        self.chair.close()

    def test_joint_type_goes_to_shared_layer(self):
        item = self.chair.memory.remember("10 月 25 号一起去看展",
                                          fact_type="约定")
        self.assertEqual(item.scope, "shared")

    def test_plain_event_goes_to_private_layer(self):
        item = self.chair.memory.remember("今天有点烦", fact_type="情绪")
        self.assertEqual(item.scope, "p_A")

    def test_promoted_fact_stays_private(self):
        """promote 不再让原话进共享层——它触发的是转达。

        「帮我跟 TA 说一声，我最近有点难过」：用户要的是诉求被听见，
        不是原话被看见。旧语义会把原话写进共享层，
        那正是这个产品承诺过不会发生的事。
        """
        item = self.chair.memory.remember("这个要让她知道",
                                          fact_type="事件", promote=True,
                                          confirmed=True)
        self.assertEqual(item.scope, "p_A")
        self.assertEqual(self.chair.memory.shared(), [])

    def test_mediation_mode_rejects_unconfirmed_write(self):
        with self.assertRaises(MemoryRejected):
            self.chair.memory.remember("随便写一句", fact_type="事件",
                                       mode="mediation")

    def test_explicit_write_goes_to_named_layer(self):
        item = self.chair.memory.write("p_B", "这是 B 自己的事")
        self.assertEqual(item.scope, "p_B")
        with self.assertRaises(ValueError):
            self.chair.memory.write("p_C", "x")

    def test_private_layer_is_invisible_to_the_other_side(self):
        self.chair.memory.remember("我在考虑要不要换工作", fact_type="情绪")
        a_hits = self.chair.memory.search("换工作", user="A")
        b_hits = self.chair.memory.search("换工作", user="B")
        self.assertTrue(a_hits)
        self.assertEqual(b_hits, [])

    def test_shared_layer_is_visible_to_both(self):
        self.chair.memory.remember("10 月 25 号一起去看展", fact_type="约定")
        for who in ("A", "B"):
            hits = self.chair.memory.search("看展", user=who)
            self.assertTrue(hits, f"{who} 应该能检索到共享记忆")

    def test_list_respects_allowed_scopes(self):
        self.chair.memory.remember("10 月 25 号一起去看展", fact_type="约定")
        self.chair.memory.remember("只给 A 的秘密", fact_type="事件")
        a_list = self.chair.memory.list(user="A")
        b_list = self.chair.memory.list(user="B")
        self.assertEqual(len(a_list), 2)
        self.assertEqual(len(b_list), 1)

    def test_forget_removes_entry(self):
        item = self.chair.memory.remember("临时记一下", fact_type="事件")
        self.assertTrue(self.chair.memory.forget(item.content_hash))
        self.assertFalse(self.chair.memory.forget(item.content_hash))

    def test_shared_accessor_returns_only_shared(self):
        self.chair.memory.remember("10 月 25 号一起去看展", fact_type="约定")
        self.chair.memory.remember("只给 A 的秘密", fact_type="事件")
        shared = self.chair.memory.shared()
        self.assertEqual(len(shared), 1)


class TestFileStorageBackend(unittest.TestCase):
    """文件后端与内存后端行为一致，且真的落盘。"""

    def setUp(self):
        self.tmp = make_tempdir("plugin-file-")
        self.chair = ThirdChair(target=MockTarget("mock", is_local=True),
                                root=self.tmp / "data")

    def tearDown(self):
        self.chair.close()
        remove_tempdir(self.tmp)

    def test_root_layout(self):
        item = self.chair.memory.remember("10 月 25 号一起去看展",
                                          fact_type="约定")
        self.assertEqual(item.scope, "shared")
        md = list((self.tmp / "data" / "memories" / "shared").glob("*.md"))
        self.assertTrue(md, "记忆应当以 MD 落盘")

    def test_private_layer_is_a_separate_directory(self):
        self.chair.memory.remember("只给 A 的秘密", fact_type="事件")
        self.assertTrue((self.tmp / "data" / "memories" / "p_A").exists())
        self.assertFalse((self.tmp / "data" / "memories" / "p_B").exists())

    def test_index_is_rebuilt_after_write(self):
        self.chair.memory.remember("10 月 25 号一起去看展", fact_type="约定")
        hits = self.chair.memory.search("看展", user="A")
        self.assertTrue(hits, "写完立刻应该能检索到")

    def test_forget_rebuilds_index(self):
        item = self.chair.memory.remember("临时记一下美术馆", fact_type="事件")
        self.assertTrue(self.chair.memory.forget(item.content_hash))
        hits = self.chair.memory.search("美术馆", user="A")
        self.assertEqual(hits, [], "删掉的记忆不该还能被检索到")


# ---------------- D. 调解硬门 ----------------

class TestMediation(unittest.TestCase):
    def setUp(self):
        self.chair = ThirdChair(target=MockTarget("mock", is_local=True),
                                storage=InMemoryStorage())

    def tearDown(self):
        self.chair.close()

    def test_cannot_translate_before_both_submitted(self):
        s = self.chair.mediation.create(("A", "B"))
        self.chair.mediation.submit(s.session_id, "A", "你每次都说下次")
        with self.assertRaises(MediationProtocolError):
            self.chair.mediation.translate(s.session_id)

    def test_session_reaches_handoff_after_translation(self):
        s = self.chair.mediation.create(("A", "B"))
        self.chair.mediation.submit(s.session_id, "A", "你每次都说下次")
        self.chair.mediation.submit(s.session_id, "B", "我最近真的很忙")
        res = self.chair.mediation.translate(s.session_id)
        self.assertFalse(res.degraded, res.reason)
        after = self.chair.mediation.get(s.session_id)
        self.assertEqual(after.phase, "HANDSOFF")

    def test_translation_gives_different_text_to_each_side(self):
        s = self.chair.mediation.create(("A", "B"))
        self.chair.mediation.submit(s.session_id, "A", "你每次都说下次")
        self.chair.mediation.submit(s.session_id, "B", "我最近真的很忙")
        res = self.chair.mediation.translate(s.session_id)
        self.assertTrue(res.text_for_a)
        self.assertTrue(res.text_for_b)
        self.assertEqual(res.for_user("A"), res.text_for_a)
        self.assertEqual(res.for_user("B"), res.text_for_b)

    def test_double_submit_rejected(self):
        s = self.chair.mediation.create(("A", "B"))
        self.chair.mediation.submit(s.session_id, "A", "第一句")
        with self.assertRaises(MediationProtocolError):
            self.chair.mediation.submit(s.session_id, "A", "改一句")


# ---------------- E. 异步 ----------------

class TestAsync(unittest.TestCase):
    def test_async_chat_works(self):
        chair = ThirdChair(target=MockTarget("mock", is_local=True),
                           storage=InMemoryStorage())
        achair = AsyncThirdChair(chair)
        reply = asyncio.run(achair.chat("今天做了红烧肉"))
        self.assertTrue(reply.text)
        asyncio.run(achair.close())

    def test_async_capability_apis_are_awaitable(self):
        """能力入口也必须能 await —— 宿主在 async 函数里不该踩坑。"""
        chair = ThirdChair(target=MockTarget("mock", is_local=True),
                           storage=InMemoryStorage())
        achair = AsyncThirdChair(chair)

        async def main():
            item = await achair.memory.remember("10 月 25 号一起去看展",
                                                fact_type="约定")
            hits = await achair.memory.search("看展", user="B")
            self.assertEqual(item.scope, "shared")
            self.assertTrue(hits)
            s = await achair.mediation.create(("A", "B"))
            await achair.mediation.submit(s.session_id, "A", "一句")
            await achair.mediation.submit(s.session_id, "B", "另一句")
            res = await achair.mediation.translate(s.session_id)
            self.assertFalse(res.degraded, res.reason)
            st = await achair.proactive.state("A")
            self.assertEqual(st.user, "A")
            msg = await achair.proactive.compose("10 月 25 号一起去看展")
            self.assertTrue(msg.ok)

        asyncio.run(main())
        asyncio.run(achair.close())

    def test_async_translate_works(self):
        chair = ThirdChair(target=MockTarget("mock", is_local=True),
                           storage=InMemoryStorage())
        achair = AsyncThirdChair.create(target=MockTarget("mock", is_local=True),
                                        storage=InMemoryStorage())
        res = asyncio.run(achair.translate("你每次都说下次", "我最近真的很忙"))
        self.assertFalse(res.degraded, res.reason)
        asyncio.run(achair.close())
        chair.close()


class TestProactiveAPI(unittest.TestCase):
    """门控主动消息。

    之前这一组是空的，于是「门控拿到错的配置形状」只有终端实测抓得到：
    /quiet 必炸、/f1 炸、/f3 不炸——因为只有前两者会去读数值参数。
    """

    def setUp(self):
        self.chair = ThirdChair(target=MockTarget("mock", is_local=True),
                                storage=InMemoryStorage())

    def tearDown(self):
        self.chair.close()

    def test_set_quiet_raises_threshold(self):
        before = self.chair.proactive.state("A")
        base_threshold = before.threshold
        self.chair.proactive.set_quiet("A")
        after = self.chair.proactive.state("A")
        self.assertGreater(after.threshold, base_threshold)
        self.assertTrue(after.quiet_until)

    def test_feedback_is_recorded(self):
        self.chair.proactive.feedback(1, "A")
        self.chair.proactive.feedback(3, "A")
        fb = self.chair.proactive.state("A").feedback
        self.assertEqual(fb["comfortable"], 1)
        self.assertEqual(fb["annoyed"], 1)

    def test_should_send_respects_threshold_and_quiet(self):
        ok, why = self.chair.proactive.should_send("A")
        self.assertFalse(ok, why)
        self.chair.proactive.set_quiet("A")
        ok, why = self.chair.proactive.should_send("A")
        self.assertFalse(ok, why)

    def test_compose_produces_body_and_basis(self):
        msg = self.chair.proactive.compose("10 月 25 号一起去看展")
        self.assertTrue(msg.ok)
        self.assertTrue(msg.body)
        self.assertTrue(msg.basis)


# ---------------- F. 终端是插件的第一个用户 ----------------

class TestTerminalIsPluginClient(unittest.TestCase):
    """终端必须走插件的公开 API。

    这是「能力只有一份实现」的守卫。
    终端一旦自己摸引擎（orchestrator / mediation / memory / proactive），
    就会出现两条并行的实现路径——迟早一边修好了、另一边还坏着。
    """

    def test_cli_only_imports_public_layers(self):
        import ast
        tree = ast.parse((ROOT / "src" / "tc" / "cli.py")
                         .read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level and node.module:
                imported.add(node.module.split(".")[0])
        # ui 是**终端层**的模块（画动效），不是引擎内部——
        # 它只吃通用事件，不认识引擎。
        # 「UI 可以整个撕掉」这条性质由下面那个测试守住。
        allowed = {"app", "config", "plugin", "ui"}
        self.assertTrue(imported <= allowed,
                        f"终端引入了引擎内部模块：{sorted(imported - allowed)}")

    def test_ui_package_does_not_touch_the_engine(self):
        """**UI 必须能整个撕掉**，所以它不许认识引擎。

        这条是「可剥离」的守卫：
            删掉 src/tc/ui/ 之后，其余部分必须照常工作。
        只要 UI import 了任何引擎模块，这条就红。
        """
        import ast
        ui_dir = ROOT / "src" / "tc" / "ui"
        self.assertTrue(ui_dir.exists())
        engine = {"app", "config", "plugin", "memory", "agent", "core",
                  "orchestrator", "llm", "mediation", "proactive", "infra",
                  "util", "events", "personality", "session_log"}
        for path in sorted(ui_dir.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.level:
                    self.assertNotIn(
                        node.module.split(".")[0], engine,
                        f"{path.name} 引入了引擎模块 {node.module}——"
                        f"UI 必须可以整个删掉")
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(
                            alias.name.startswith("tc."),
                            f"{path.name} 引入了 {alias.name}——"
                            f"UI 必须可以整个删掉")

    def test_cli_does_not_reach_into_engine_attributes(self):
        text = (ROOT / "src" / "tc" / "cli.py").read_text(encoding="utf-8")
        for attr in ("app.orchestrator", "app.store", "app.sessions",
                     "app.proactive", "app.states", "app.index",
                     "app.retriever", "app.client", "app.local", "app.remote",
                     "app.embedder", "app.gate"):
            self.assertNotIn(attr, text, f"终端不该摸 {attr}")

    def test_app_assembles_through_the_plugin(self):
        """App 只做「读配置 + 建目录 + 装预算 + 探测本地」，装配交给插件层。"""
        text = (ROOT / "src" / "tc" / "app.py").read_text(encoding="utf-8")
        self.assertIn("ThirdChair(", text)
        for engine in ("Orchestrator(", "ProactiveGate(", "Client(",
                       "Judge(", "Critic(", "MemoryDecider(",
                       "VectorIndex(", "Retriever("):
            self.assertNotIn("self." + engine, text,
                             f"App 不该自己 new {engine}")


# ---------------- G. 公开契约 ----------------

class TestPublicContract(unittest.TestCase):
    def test_all_exports_exist(self):
        import tc.plugin as plugin
        for name in plugin.__all__:
            self.assertTrue(hasattr(plugin, name), f"缺少导出：{name}")

    def test_result_types_are_dataclasses(self):
        import dataclasses
        for name in ("ChatReply", "TranslationResult", "CritiqueResult",
                     "SessionInfo", "ProactiveMessage", "PendingMemory"):
            cls = getattr(results_mod, name)
            self.assertTrue(dataclasses.is_dataclass(cls), name)

    def test_storage_protocol_is_runtime_checkable(self):
        self.assertIsInstance(InMemoryStorage(), storage_mod.Storage)
        self.assertIsInstance(FileStorage(make_tempdir("plugin-proto-")),
                              storage_mod.Storage)

    def test_session_info_ready_flag(self):
        chair = ThirdChair(target=MockTarget("mock", is_local=True),
                           storage=InMemoryStorage())
        s = chair.mediation.create(("A", "B"))
        self.assertFalse(s.ready)
        chair.mediation.submit(s.session_id, "A", "一句")
        chair.mediation.submit(s.session_id, "B", "另一句")
        self.assertTrue(chair.mediation.get(s.session_id).ready)
        chair.close()


if __name__ == "__main__":
    unittest.main()
