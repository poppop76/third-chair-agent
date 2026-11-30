# -*- coding: utf-8 -*-
"""终端韧性测试：一轮对话崩了，终端不能跟着没。

实测过的坑：
    - CLI 的 dispatch 没有任何异常兜底，模型调用一崩就抛到顶层，
      终端带着 traceback 退出，会话也没了；
    - 管道输入按本地代码页解码失败时留下落单代理字符，
      写会话日志时抛 UnicodeEncodeError，一样把一轮对话打断。
"""

from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from tc.cli import Repl  # noqa: E402
from tc.session_log import ChatLog  # noqa: E402
from tc.util.text import safe_text  # noqa: E402

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase  # noqa: E402


class TestTerminalResilience(TempAppCase):
    """终端韧性：一轮崩了不能带着终端一起崩。"""

    def _cli(self):
        cli = Repl(self.app, ui=_NoUI())
        return cli

    def test_chat_failure_does_not_kill_the_terminal(self):
        cli = self._cli()

        def _boom(*a, **kw):
            raise RuntimeError("远端炸了")

        cli.chair.chat = _boom
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli._chat("今天有点累")
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertTrue(out.strip(), "失败也要给用户一句话")
        self.assertNotIn("Traceback", out)

    def test_command_failure_does_not_kill_the_terminal(self):
        cli = self._cli()

        def _boom(*a, **kw):
            raise RuntimeError("炸了")

        cli.chair.log.exists = _boom
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.dispatch("/mem")
        self.assertEqual(code, 0)
        self.assertNotIn("Traceback", buf.getvalue())

    def test_surrogates_do_not_break_the_session_log(self):
        """坏字节不许把落盘打断。"""
        log = ChatLog(self.app.state_dir / "sessions")
        rec = log.append("s1", "user", "今天有点累\udcaf工作")
        self.assertNotIn("\udcaf", rec["text"])
        # 再读回来也要正常
        back = log.read("s1")
        self.assertEqual(len(back), 1)

    def test_safe_text_keeps_normal_text(self):
        self.assertEqual(safe_text("今天有点累"), "今天有点累")
        self.assertEqual(safe_text(""), "")
        self.assertIn("\ufffd", safe_text("a\udc80b"))


class _NoUI:
    """不出字符的假动效。"""

    enabled = False

    def start(self):
        pass

    def stop(self):
        pass

    def set_phase(self, phase):
        pass

    def handle_event(self, event):
        pass


if __name__ == "__main__":
    unittest.main()