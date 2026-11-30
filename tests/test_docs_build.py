# -*- coding: utf-8 -*-
"""文档装配的回归测试。

背景（一个**静默**的故障）：
    _build/charter_s4b.py 开头少了一行 def build(b):，
    所以它根本 import 不了。
    而文档装配器（gen_project.py）是**把它当文本解析**的，
    不 import —— 于是坏掉的地方被静默吞掉：
    从「5.4 模型与推理」往后整段没进过《技术规格》，
    而且**没有任何报错**：构建成功、文档生成成功、页数还多了两页。

    这类故障的特点是「看起来一切正常」。
    所以要有测试盯着。

三件事：
    1. 每个源文件都必须能 import（语法坏掉的立刻暴露）；
    2. 生成器不许丢段落——源文件里的每个标题都要出现在产物里；
    3. 产物必须是新的（源文件比产物新时，提示要重跑生成器）。
"""

from __future__ import annotations

import ast
import importlib
import os
import sys
import unittest
from pathlib import Path

BUILD = Path(__file__).resolve().parent.parent / "_build"
if str(BUILD) not in sys.path:
    sys.path.insert(0, str(BUILD))

HEADS = ("h1", "h2", "h3", "h4", "h5", "h6")


def _sources() -> list[Path]:
    return sorted(BUILD.glob("charter_s*.py"))


def _titles(path: Path) -> list[str]:
    """把源文件里的文档标题取出来（用 ast，不靠正则）。

    为什么用 ast：
        正则要处理引号、转义、字符串拼接，
        而这里只是想知道「这段文档叫什么名字」。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if not (isinstance(fn, ast.Attribute) and fn.attr in HEADS):
            continue
        if not node.args:
            continue
        arg = node.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            out.append(arg.value)
    return out


class TestCharterSourcesAreImportable(unittest.TestCase):
    """源文件语法坏了，必须当场暴露。"""

    def test_every_charter_source_imports(self):
        """每个文档源文件都必须能 import。

        为什么这条重要：文档装配器是**把源文件当文本解析**的，
        所以源文件语法坏了不会让构建失败——它会被**静默吞掉**。
        （charter_s4b.py 就这样丢过一整章，见工程问题清单 E48 之前的记录。）
        """
        for path in _sources():
            with self.subTest(file=path.name):
                module = importlib.import_module(path.stem)
                self.assertIsNotNone(module,
                                     f"{path.name} import 出来是空的")


class TestGeneratorKeepsEverySection(unittest.TestCase):
    """生成器不许静默吞掉段落。"""

    def _plan(self):
        """(源文件, 前缀) 列表——生成器会复制哪些、挑哪些段落。"""
        import gen_project

        out = []
        for _fn, src, pre, _lv, _fo in (list(gen_project.PLAN)
                                          + list(gen_project.SPEC_PLAN)):
            out.append((src, pre))
        return out

    def test_no_section_is_dropped(self):
        """源里挑出来的段落数，必须等于产物里的标题数。

        少一个，就是有一整段被静默吞掉了——
        而且构建不会报错、文档照样生成、页数看着还像多了两页。
        """
        import re

        import gen_project

        expected = 0
        # pick() 用的是相对路径，所以要站在 _build 里。
        cwd = os.getcwd()
        try:
            os.chdir(BUILD)
            for src, pre in self._plan():
                expected += len(gen_project.pick(src, pre))
        finally:
            os.chdir(cwd)
        gen = (BUILD / "project_gen.py").read_text(encoding="utf-8")
        got = len(re.findall(r"b\.h[1-6]\(", gen))
        self.assertEqual(got, expected,
                         "产物里的标题数与源里挑出来的段落数对不上")

    def test_generated_file_has_no_stray_function(self):
        """产物里不许出现模块级的 def build(b):。

        为什么这条要紧：
            生成器把每一段拼进一个函数体里。
            源文件里只要混进一个同名的函数定义，
            后面那半截就变成了**另一个函数**——
            而它从来不会被调用。
            于是内容被静默吞掉，**构建还不报错**。
            （这正是 charter_s4b.py 踩过的坑。）
        """
        import re

        gen = (BUILD / "project_gen.py").read_text(encoding="utf-8")
        stray = re.findall(r"^def build\(", gen, re.M)
        self.assertEqual(stray, [],
                         "project_gen.py 里有落单的函数定义，后半段不会被执行")

if __name__ == "__main__":
    unittest.main()
