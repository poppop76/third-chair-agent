# -*- coding: utf-8 -*-
"""终端像素 UI。

要钉住的性质：
    ① **关掉就是零**：不是 TTY / enabled=False 时，一个字符都不输出
    ② **不留残迹**：结束时那一行被擦干净
    ③ **不认识引擎**：只吃通用事件，工具名 -> 相位的翻译在 UI 侧
    ④ **可以整个删掉**：由 test_plugin.py 的守卫守住
"""
from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.ui import PixelUI                           # noqa: E402
from tc.ui.pixel import _TOOL_PHASE                        # noqa: E402
from tc.ui.sprites import frame_for, ramp_char, sweep_line   # noqa: E402


class _FakeTTY(io.StringIO):
    """假装自己是终端。"""

    def isatty(self) -> bool:
        return True


class TestSprites(unittest.TestCase):
    """横扫光带。"""

    def test_sweep_is_one_line(self):
        line = sweep_line(3)
        self.assertNotIn("\n", line)
        self.assertEqual(len(line), 22)

    def test_sweep_moves(self):
        """光带要**扫过去**，不能原地呼吸。"""
        a = sweep_line(2)
        b = sweep_line(9)
        self.assertNotEqual(a, b)
        # 头的位置在往右走
        self.assertLess(a.index("█"), b.index("█"))

    def test_sweep_has_a_tail(self):
        """带尾巴才有方向感（对称光斑看起来像原地呼吸）。"""
        line = sweep_line(9)
        bright = line.index("█")
        self.assertTrue(any(c in "░▒▓" for c in line[:bright]),
                        "头的后面要有渐暗的尾巴")

    def test_sweep_returns(self):
        """扫到头要往回走，不能冲出去。"""
        a = sweep_line(20)
        b = sweep_line(24)
        # 扫到最右之后**往回走**，头的位置变小
        self.assertGreater(a.index("█"), b.index("█"),
                           "到头之后应该往回扫")

    def test_ramp_is_monotonic(self):
        self.assertEqual(ramp_char(0), " ")
        self.assertEqual(ramp_char(1.0), "█")
        self.assertLess(ramp_char(0.3), ramp_char(0.9))

    def test_frames_are_single_line(self):
        for phase in ("think", "search", "done"):
            for i in range(4):
                self.assertNotIn("\n", frame_for(phase, i))

    def test_frames_differ_over_time(self):
        self.assertNotEqual(frame_for("think", 0), frame_for("think", 1))

    def test_label_present(self):
        self.assertIn("思考", frame_for("think", 0))
        self.assertIn("记忆", frame_for("search", 0))


class TestDisabledUI(unittest.TestCase):
    """关掉就是零。

    注意：这个类原来**没有继承 TestCase**——
    所以 unittest 根本不收集它，下面两条用例从来没跑过。
    文件看起来有测试、实际是空的，正是「有产出」这条线要抓的东西。
    """

    def test_disabled_writes_nothing(self):
        buf = io.StringIO()
        ui = PixelUI(buf, enabled=False)
        ui.start()
        ui.set_phase("search")
        ui.handle_event({"kind": "tool", "name": "search_memory"})
        ui.stop()
        self.assertEqual(buf.getvalue(), "")

    def test_non_tty_writes_nothing(self):
        """被重定向 / 被管道接走时绝对不能画。

        这条是硬要求：终端实测脚本就是重定向输出的，
        动效的转义序列混进去会把结果搞坏。
        """
        buf = io.StringIO()          # StringIO 的 isatty() 是 False
        ui = PixelUI(buf)
        self.assertFalse(ui.enabled)
        ui.start()
        ui.stop()
        self.assertEqual(buf.getvalue(), "")


class TestDrawing(unittest.TestCase):
    """像素动效：画完要清、每个阶段有自己的标签。"""

    def test_draws_and_clears(self):
        buf = _FakeTTY()
        ui = PixelUI(buf)
        self.assertTrue(ui.enabled)
        ui.start()
        ui.set_phase("search")
        import time
        time.sleep(0.15)
        ui.stop()
        out = buf.getvalue()
        self.assertIn("翻记忆", out, "应该画出了那一帧")
        # 结束时那行被擦掉：最后一个动作是清行
        # 结束时要擦掉那一行（后面跟着恢复光标）
        self.assertIn("\r\x1b[2K", out[-40:], f"结束要擦干净：{out[-20:]!r}")
        self.assertTrue(out.endswith("\x1b[?25h"), "结束要恢复光标")

    def test_relay_phase_has_its_own_label(self):
        """转达要能被一眼认出来，不能混在「思考中」里。"""
        line = frame_for("relay", 3)
        self.assertIn("帮你递一句", line)
        self.assertNotEqual(frame_for("relay", 0), frame_for("think", 0))

    def test_relay_phase_event_maps(self):
        ui = PixelUI(enabled=True, stream=_FakeTTY())
        ui.handle_event({"kind": "phase", "name": "relay"})
        self.assertEqual(ui.phase, "relay")

    def test_new_tools_map_to_phases(self):
        """约会模式与设备观察要能被一眼认出来。"""
        ui = PixelUI(enabled=True, stream=_FakeTTY())
        ui.handle_event({"kind": "tool", "name": "read_date_mode"})
        self.assertEqual(ui.phase, "date")
        ui.handle_event({"kind": "tool", "name": "read_observations"})
        self.assertEqual(ui.phase, "observe")

    def test_every_engine_tool_has_a_phase(self):
        """引擎每个工具都得有相位——漏一个，用户就少看见一步。

        这是 UI 侧唯一允许知道引擎工具名的地方：
        它读源码，不 import 引擎（引擎也不许认识 UI）。
        """
        import re
        names = set()
        for path in (ROOT / "src" / "tc").rglob("*.py"):
            try:
                src = path.read_text(encoding="utf-8")
            except Exception:
                continue
            names |= set(re.findall(r'ToolSpec\(\s*name="([a-z_]+)"', src, re.S))
        self.assertTrue(names, "应该至少找到几个工具")
        missing = names - set(_TOOL_PHASE)
        self.assertEqual(missing, set(),
                         f"这些工具没有相位，UI 会一直停在「思考中」：{sorted(missing)}")

    def test_tool_event_maps_to_phase(self):
        buf = _FakeTTY()
        ui = PixelUI(buf)
        ui.start()
        ui.handle_event({"kind": "tool", "name": "recall_episodes"})
        self.assertEqual(ui.phase, "episode")
        ui.handle_event({"kind": "tool", "name": "search_memory"})
        self.assertEqual(ui.phase, "search")
        ui.handle_event({"kind": "phase", "name": "think"})
        self.assertEqual(ui.phase, "think")
        ui.stop()


class TestEngineKnowsNothing(unittest.TestCase):
    """引擎里**不能出现** UI 的概念。"""

    def test_engine_does_not_import_ui(self):
        import ast
        engine_dir = ROOT / "src" / "tc"
        offenders = []
        for path in engine_dir.rglob("*.py"):
            if path.parent.name == "ui" or path.name == "cli.py":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (isinstance(node, ast.ImportFrom) and node.level
                        and node.module):
                    if node.module.split(".")[0] == "ui":
                        offenders.append(f"{path.name}: {node.module}")
        self.assertEqual(offenders, [],
                         f"引擎不许 import UI：{offenders}")


if __name__ == "__main__":
    unittest.main()
