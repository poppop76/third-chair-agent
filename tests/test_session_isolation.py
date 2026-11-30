# -*- coding: utf-8 -*-
"""会话历史的跨用户隔离。

背景（实测发现的真实泄露）：
    两个终端进程共用一个项目根，sid 都是 "default"，
    于是 `state/sessions/default.jsonl` 里 A 与 B 的对话混在一起。
    B 的 AI 把 A 的对话当成自己的上下文——它说出了 A 私下的搬家、
    A 说过的餐馆。

    这条泄露路径**不经过记忆层**，所以检索层的隐私闸门拦不住它：
    会话历史是直接拼进 messages 的。

修复：会话的落盘键与指针都按身份隔离（A__default / B__default）。
本文件是那条路径的回归测试。
"""

from __future__ import annotations
import sys
from pathlib import Path

import unittest

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase, remove_tempdir   # noqa: F401


class TestSessionIsolation(TempAppCase):
    """会话隔离：A 与 B 不共用文件、互相读不到历史。"""

    def _chair(self, user: str):
        """同一份存储下的另一个身份。"""
        c = self.app.chair
        c.user = user
        return c

    def test_a_and_b_do_not_share_session_files(self):
        a = self.app.chair
        a.user = "A"
        a.log.append_turn(a.current_session(), "A 的私密内容",
                          "A 的私密回复", mode="chat")
        b = self._chair("B")
        b.log.append_turn(b.current_session(), "B 说的话",
                          "B 的回复", mode="chat")
        files = sorted(p.name for p in a.log.dir.glob("*.jsonl"))
        self.assertTrue(any(f.startswith("A__") for f in files), files)
        self.assertTrue(any(f.startswith("B__") for f in files), files)

    def test_b_cannot_read_a_history(self):
        a = self.app.chair
        a.user = "A"
        sid = a.current_session()
        a.log.append_turn(sid, "我下周要搬家，从城东搬到城西",
                          "记下了", mode="chat")
        b = self._chair("B")
        hist = b.log.context(b.current_session(), mode="chat", turns=6)
        blob = " ".join(m["content"] for m in hist)
        self.assertNotIn("城东搬到城西", blob)

    def test_b_cannot_list_a_sessions(self):
        a = self.app.chair
        a.user = "A"
        a.log.append_turn(a.current_session(), "A 的话", "A 的回复", mode="chat")
        b = self._chair("B")
        ids = [s["id"] for s in b.log.sessions()]
        for i in ids:
            self.assertFalse(i.startswith("A__"), ids)

    def test_switching_user_switches_pointer(self):
        c = self.app.chair
        c.user = "A"
        c.log.set_current("sessA")
        path_a = c.log.path("sessA").name
        ptr_a = c.log._pointer
        c.user = "B"
        # 换身份之后，同一个 sid 落到不同的文件、不同的指针
        self.assertNotEqual(c.log.path("sessA").name, path_a)
        self.assertNotEqual(c.log._pointer, ptr_a)


if __name__ == "__main__":
    unittest.main()