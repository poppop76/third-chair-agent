"""测试公共设施。

用 unittest 而不是 pytest：标准库自带，零依赖，CI 上不需要额外装东西。
"""

from __future__ import annotations

import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

# 临时目录放在工作区内：系统 %TEMP% 在受限环境下不允许在其下再建子目录。
TMP_ROOT = ROOT / ".tmp_tests"

from tc.app import App                      # noqa: E402
from tc.config import load_config          # noqa: E402
from tc.infra.logging import SpanLog       # noqa: E402
from tc.llm.providers.base import MockTarget  # noqa: E402


def make_tempdir(prefix: str = "tc-") -> Path:
    """在工作区内建临时目录，返回路径。调用方负责清理。

    不用 tempfile.mkdtemp：它在部分环境下创建的目录不可写（Access Denied），
    用 pathlib.mkdir + uuid 则始终可写。
    """
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    path = TMP_ROOT / f"{prefix}{uuid.uuid4().hex[:10]}"
    path.mkdir(parents=True, exist_ok=False)
    return path


def remove_tempdir(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def make_app(tmp: Path, *, mock: bool = True, **cfg_overrides) -> App:
    cfg = load_config(tmp)
    for section, values in cfg_overrides.items():
        obj = getattr(cfg, section)
        for k, v in values.items():
            setattr(obj, k, v)
    app = App(cfg, use_mock=mock)
    app.startup()
    return app


class TempAppCase(unittest.TestCase):
    """提供临时目录与 App 的基类。

    注意：必须继承 unittest.TestCase，否则 unittest 不会收集这里的测试，
    测试会「静默地一个都不跑」——这比测试失败更危险。
    """

    def setUp(self) -> None:
        self.tmp = make_tempdir()
        self.app = make_app(self.tmp)

    def tearDown(self) -> None:
        try:
            self.app.close()
        except Exception:
            pass
        remove_tempdir(self.tmp)
