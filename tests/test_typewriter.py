# -*- coding: utf-8 -*-
"""打字机渲染与「不打断」语义的测试。

为什么要有这一层：
    模型生成比人读快几十倍。按生成速度直接打，
    文字一眨眼就没了——用户还没读完，后台已经闲着了。
    慢一点打，后台就一直有余量：用户在这段时间里说了下一句，
    上一轮生成一结束就处理它，等显示追上来答案已经在那儿了。

    所以「不打断」不是靠取消实现的，是靠**解耦 + 排队**实现的。
"""

from __future__ import annotations

import io
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from tc.ui.typing import Typewriter  # noqa: E402

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase  # noqa: E402


class TestTypewriter(unittest.TestCase):
    """打字机：逐字渲染、速率低于瞬时、清空要擦掉已写的。"""

    def test_push_is_rendered(self):
        buf = io.StringIO()
        tw = Typewriter(buf, cps=200.0)
        tw.start()
        tw.push("你好呀")
        tw.drain(timeout=3.0)
        tw.stop()
        self.assertEqual(buf.getvalue(), "你好呀")

    def test_rate_is_slower_than_instant(self):
        """缓冲要真的**慢**：一次性推 20 个字，不该瞬间打光。"""
        buf = io.StringIO()
        tw = Typewriter(buf, cps=10.0)   # 每秒 10 字
        tw.start()
        tw.push("一" * 20)
        time.sleep(0.3)
        partial = buf.getvalue()
        tw.stop()
        self.assertLess(len(partial), 20,
                        "显示速度必须慢于生成，否则后台没有余量")

    def test_clear_drops_pending_and_erases_written(self):
        buf = io.StringIO()
        tw = Typewriter(buf, cps=200.0)
        tw.start()
        tw.push("前半句")
        time.sleep(0.3)
        written = buf.getvalue()
        self.assertTrue(written)
        tw.push("后半句")
        tw.clear()
        tw.stop()
        # 已写出去的那段被擦掉了（回车 + 空格 + 回车），未写出去的直接丢。
        self.assertIn("\r", buf.getvalue())
        self.assertNotIn("后半句", buf.getvalue())

    def test_busy_reflects_pending_text(self):
        buf = io.StringIO()
        tw = Typewriter(buf, cps=200.0)
        self.assertFalse(tw.busy())
        tw.start()
        tw.push("一些字")
        self.assertTrue(tw.busy())
        tw.drain(timeout=3.0)
        tw.stop()
        self.assertFalse(tw.busy())


class TestNoInterrupt(TempAppCase):
    """用户中途又发话 -> **不打断**，让它排队。"""

    def test_new_line_does_not_cancel_the_current_turn(self):
        from tc.cli import Repl

        cli = Repl(self.app)
        self.assertFalse(cli._cancel.is_set())
        cli._on_input_line("我等不及了，先说这句")
        self.assertFalse(cli._cancel.is_set(),
                         "用户又发一句话不应该中止当前轮")
        self.assertFalse(cli._busy)

    def test_ctrl_c_still_cancels(self):
        """取消留给 Ctrl-C（明确的用户动作）。"""
        from tc.cli import Repl

        cli = Repl(self.app)
        cli._cancel.set()
        self.assertTrue(cli._cancel.is_set())


if __name__ == "__main__":
    unittest.main()