# -*- coding: utf-8 -*-
"""会话与对话历史测试。

守护三件事：
    1. **上下文真的接得上** —— 这是「陪伴对话」的地基；
    2. **私密倾诉不会漏进普通对话的上下文**；
    3. **会话历史和记忆层是两回事**，不能互相污染。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import ROOT, make_tempdir, remove_tempdir  # noqa: F401

sys.path.insert(0, str(ROOT / "src"))

from tc.session_log import ChatLog        # noqa: E402
from tc.plugin import ThirdChair          # noqa: E402
from tc.llm.providers.base import MockTarget  # noqa: E402


class TestChatLog(unittest.TestCase):
    """会话日志：只留完整的问答对，按轮数窗口取。"""


    def setUp(self) -> None:
        self.tmp = make_tempdir("chatlog-")
        self.log = ChatLog(self.tmp)

    def tearDown(self) -> None:
        remove_tempdir(self.tmp)

    def test_append_and_read(self):
        self.log.append("s1", "user", "你好", mode="chat")
        self.log.append("s1", "assistant", "嗯，我在", mode="chat")
        recs = self.log.read("s1")
        self.assertEqual(len(recs), 2)
        self.assertEqual(recs[0]["role"], "user")
        self.assertEqual(recs[1]["text"], "嗯，我在")

    def test_context_only_keeps_complete_turns(self):
        """半轮对话不能进上下文。

        模型看到「用户问了」却没有回答，行为会很怪
        （它可能以为是自己上一轮说的）。
        """
        self.log.append("s1", "user", "问了一半", mode="chat")
        ctx = self.log.context("s1", mode="chat")
        self.assertEqual(ctx, [], "半轮不该进上下文")

    def test_context_returns_user_assistant_pairs(self):
        self.log.append_turn("s1", "我最喜欢的颜色是蓝色", "蓝色啊", mode="chat")
        self.log.append_turn("s1", "我最喜欢什么颜色", "蓝色呀，你刚说的", mode="chat")
        ctx = self.log.context("s1", mode="chat")
        self.assertEqual(len(ctx), 4)
        self.assertEqual(ctx[0]["role"], "user")
        self.assertEqual(ctx[1]["role"], "assistant")
        self.assertEqual(ctx[2]["content"], "我最喜欢什么颜色")

    def test_context_respects_turn_window(self):
        for i in range(10):
            self.log.append_turn("s1", f"u{i}", f"a{i}", mode="chat")
        ctx = self.log.context("s1", mode="chat", turns=3)
        self.assertEqual(len(ctx), 6, "3 轮 = 6 条消息")
        self.assertEqual(ctx[-2]["content"], "u9")

    def test_private_never_leaks_into_chat_context(self):
        """**这是隐私红线**：私密倾诉的内容不能出现在普通对话的上下文里。"""
        self.log.append_turn("s1", "我今天很难受", "先歇会儿", mode="private")
        self.log.append_turn("s1", "今天天气不错", "是挺好", mode="chat")
        ctx = self.log.context("s1", mode="chat")
        texts = " ".join(m["content"] for m in ctx)
        self.assertNotIn("我今天很难受", texts)
        self.assertIn("今天天气不错", texts)
        # 私密那条在 private 模式下自己看得见
        priv = self.log.context("s1", mode="private")
        self.assertIn("我今天很难受", " ".join(m["content"] for m in priv))

    def test_sessions_listing(self):
        self.log.append_turn("s1", "u1", "a1", mode="chat")
        self.log.append_turn("s2", "u2", "a2", mode="chat")
        self.log.append_turn("s2", "u3", "a3", mode="chat")
        ids = [s["id"] for s in self.log.sessions()]
        self.assertIn("s1", ids)
        self.assertIn("s2", ids)
        turns = {s["id"]: s["turns"] for s in self.log.sessions()}
        self.assertEqual(turns["s1"], 1)
        self.assertEqual(turns["s2"], 2)

    def test_current_pointer_persists(self):
        """当前会话要跨进程保留——否则重启就丢上下文。"""
        sid = self.log.create("mysession")
        self.log.set_current(sid)
        self.assertEqual(self.log.current_id(), sid)
        # 新对象读同一个目录，指针还在
        again = ChatLog(self.tmp)
        self.assertEqual(again.current_id(), sid)

    def test_broken_line_does_not_break_the_whole_history(self):
        """崩在写入中途的行是残的——跳过它，不要让整个历史读不出来。"""
        self.log.append("s1", "user", "好的", mode="chat")
        with open(self.log.path("s1"), "a", encoding="utf-8") as f:
            # 崩在写入中途：内容残了，但换行已经落盘
            f.write('{"ts": "x", "role": "assis' + "\n")
        self.log.append("s1", "assistant", "嗯", mode="chat")
        recs = self.log.read("s1")
        self.assertEqual(len(recs), 2)


class TestPluginSessionApi(unittest.TestCase):
    """会话接口：新建、回到旧会话、读当前会话。"""


    def setUp(self) -> None:
        self.tmp = make_tempdir("plugin-session-")
        self.chair = ThirdChair(target=MockTarget("mock", is_local=True),
                                root=self.tmp)

    def tearDown(self) -> None:
        try:
            self.chair.close()
        except Exception:
            pass
        remove_tempdir(self.tmp)

    def test_new_session_switches_and_keeps_the_old(self):
        old = self.chair.current_session()
        # 先让当前会话真实存在（空会话不该出现在列表里）
        self.chair.log.append_turn(old, "u", "a", mode="chat")
        new = self.chair.new_session()
        self.assertNotEqual(old, new)
        self.assertEqual(self.chair.current_session(), new)
        self.assertIn(old, [s["id"] for s in self.chair.list_sessions()])

    def test_resume_switches_back(self):
        old = self.chair.current_session()
        self.chair.log.append_turn(old, "u", "a", mode="chat")
        new = self.chair.new_session()
        self.chair.resume_session(old)
        self.assertEqual(self.chair.current_session(), old)
        self.assertNotEqual(new, old)

    def test_resume_unknown_raises(self):
        with self.assertRaises(KeyError):
            self.chair.resume_session("根本没有这个会话")

    def test_history_reads_current_session(self):
        sid = self.chair.current_session()
        self.chair.log.append_turn(sid, "u", "a", mode="chat")
        self.assertEqual(len(self.chair.history()), 2)


if __name__ == "__main__":
    unittest.main()
