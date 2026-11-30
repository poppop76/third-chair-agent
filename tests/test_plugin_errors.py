# -*- coding: utf-8 -*-
"""插件层的错误契约：技术故障要**结构化**返回，不能抛给宿主。

为什么要这样：
    宿主（App / web 后端）拿到一个异常，只能自己 try/except 猜这是什么错；
    拿到一个带 error_code 的结果，才能直接渲染「连不上模型服务」这类提示。
    用户需要知道「不是我说话有问题」——否则他只会以为 AI 不想理他。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase  # noqa: E402


class TestPluginErrorContract(TempAppCase):
    """错误契约：出错要结构化返回，不是抛异常。"""

    def test_chat_returns_structured_error_instead_of_raising(self):
        chair = self.app.chair

        def _boom(*a, **kw):
            raise RuntimeError("引擎炸了")

        chair.orchestrator.handle = _boom
        reply = chair.chat("我今天有点累")
        self.assertTrue(reply.degraded)
        self.assertEqual(reply.error_code, "internal")
        self.assertTrue(reply.error_detail)
        self.assertTrue(reply.text, "降级也要给用户一句能看的话")

    def test_normal_reply_has_no_error_code(self):
        reply = self.app.chair.chat("我今天有点累")
        self.assertFalse(reply.degraded)
        self.assertEqual(reply.error_code, "")


if __name__ == "__main__":
    unittest.main()