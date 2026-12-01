# -*- coding: utf-8 -*-
"""测试套件自身的质量：守「每条用例都有产出」这条线。

这个项目已经吃过两次亏：
    1. 闸门写了、import 了，**调用点没接**——死代码，闸门一次没生效；
    2. 十八个测试文件 import helpers 却没把 tests/ 放进 sys.path，
       只有一种跑法能过，另一种一路 ImportError。

两条都是「看起来一切正常、其实那一块是空的」。
所以这里用**机器**守着，不靠人肉看：

    一、静态规则（快，每次都跑）
        - 每条用例至少一条断言（assert* / fail / assertRaises 都算）；
        - 断言不能只藏在 if 里（那样模型走到别的分支时它一次都不执行）；
        - 不许 skip / expectedFailure（跳过的用例不算产出）；
        - 每个测试文件要有模块说明；
        - 每个**真实**测试类（不以 _ 开头）要有类说明；
        - import helpers 的文件，必须把 tests/ 放进 sys.path
          （否则按模块名跑不起来）。

    二、变异抽查（慢一点，但这是「有产出」的硬证明）
        把实现**故意改坏**，跑对应的用例，断言它**必须失败**。
        改了坏而用例还是绿的 -> 那条用例没有产出。

为什么用变异而不是「断言数量」：
    断言数量只能证明「写了断言」，证明不了「断的是对的东西」。
    变异是唯一能回答「这条用例抓得住它该抓的失败吗」的办法。
"""

from __future__ import annotations

import ast
import io
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent

# 变异抽查表：
#   (说明, 要改坏的文件, 原文, 改坏后的文本, 应当失败的用例模块)
#
# 选的都是**稳定**的锚点——不跟业务逻辑耦合，
# 所以半年后这些用例还在守同样的东西。
MUTATIONS = [
    ("原子写：临时名改回固定名",
     "src/tc/infra/atomicio.py",
     '    tmp = path.with_name(\n'
     '        f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")',
     '    tmp = path.with_name(path.name + ".tmp")',
     "tests.test_ai_atomic_io"),
    ("客户端：本地兜底又变回死代码",
     "src/tc/llm/client.py",
     "                    or target.is_local):",
     "                    or not target.is_local):",
     "tests.test_ai_client"),
    ("工具层：对方那层被放行",
     "src/tc/agent/tools.py",
     '    if scope == "shared":\n        return True',
     '    if scope == "shared":\n        return True\n'
     '    if True:\n        return True',
     "tests.test_ai_tool_scope"),
    ("预算：去掉跨进程文件锁",
     "src/tc/llm/budget.py",
     "                with FileLock(self._lock_path, timeout=5.0):",
     "                if True:",
     "tests.test_ai_budget"),
    ("复核：结论被忽略",
     "src/tc/agent/verifier.py",
     '        return FormVerdict(direct=bool(d.get("direct", True)),',
     "        return FormVerdict(direct=True,",
     "tests.test_ai_verifier"),
    ("工具层：共享层被当私密拦掉",
     "src/tc/agent/tools.py",
     '    if scope == "shared":\n        return True',
     '    if scope == "shared":\n        return False',
     "tests.test_ai_tool_scope"),
    ("闸门：「宣布记下了」不再拦",
     "src/tc/agent/guard.py",
     "    for ph in RECORD_CLAIM_PHRASES:",
     "    for ph in ():",
     "tests.test_reply_guard"),
    ("闸门：调用点被摘掉",
     "src/tc/agent/loop.py",
     "        rc = record_claim(reply, data, schema)",
     "        rc = None",
     "tests.test_ai_pipeline"),
]


# 存量里「没有逐条说明」的用例数量基线。
#
# 它只会变小：每补一条说明就把这里调低一。
# 新增用例必须带 docstring（见 test_test_docstrings_may_not_get_worse）。
DOC_BASELINE = 537


def _test_files() -> list[Path]:
    return sorted(TESTS.glob("test_*.py"))


def _assertions(node) -> list:
    """一条用例里的断言。

    assert* / fail / assertRaises 都算——
    「不该抛错」写成 try/except + self.fail 也是断言。
    """
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            if n.func.attr.startswith("assert") or n.func.attr == "fail":
                out.append(n)
    return out


def _conditional_assertions(node) -> list:
    """藏在 if 里的断言——可能一次都不执行。"""
    out = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.If):
            out.extend(_assertions(sub))
    return out


def _imports_helpers(tree) -> bool:
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and (n.module or "").endswith("helpers"):
            return True
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name == "helpers":
                    return True
    return False


def _adds_tests_dir(tree) -> bool:
    """有没有把 tests/ 放进 sys.path。

    两种写法都算：
        sys.path.insert(0, str(ROOT / "tests"))
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    而
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    是**仓库根目录**，不含 helpers —— 不算。
    """
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if not (isinstance(f, ast.Attribute) and f.attr == "insert"):
            continue
        if not (isinstance(f.value, ast.Attribute) and f.value.attr == "path"):
            continue
        if len(n.args) < 2:
            continue
        # insert(位置, 路径) —— 路径是**第二个**参数
        arg = n.args[1]
        # 写法一：路径里直接写着 "tests"
        for c in ast.walk(arg):
            if isinstance(c, ast.Constant) and c.value == "tests":
                return True
        # 写法二：Path(...).parent（只有一层 parent）
        parents = [c for c in ast.walk(arg)
                   if isinstance(c, ast.Attribute) and c.attr == "parent"]
        if len(parents) == 1:
            return True
    return False


class TestStaticRules(unittest.TestCase):
    """静态规则：这几条一破，就说明有一段是空的。"""

    def test_every_test_has_at_least_one_assertion(self):
        """每条用例至少一条断言。

        没有断言的用例**永远绿**——它测不了任何东西。
        """
        empty = []
        for p in _test_files():
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (isinstance(node, ast.FunctionDef)
                        and node.name.startswith("test")
                        and not _assertions(node)):
                    empty.append(f"{p.name}::{node.name}")
        self.assertEqual(empty, [],
                         "这些用例没有任何断言（永远是绿的）")

    def test_assertions_are_not_only_conditional(self):
        """断言不能只藏在 if 里。

        `if 某个条件: assert ...` 的意思是：
        那个条件没走到，这条用例就什么都没查。
        """
        cond = []
        for p in _test_files():
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not (isinstance(node, ast.FunctionDef)
                        and node.name.startswith("test")):
                    continue
                a = _assertions(node)
                c = _conditional_assertions(node)
                if a and len(c) == len(a):
                    cond.append(f"{p.name}::{node.name}")
        self.assertEqual(cond, [],
                         "这些用例的断言全在条件里（可能一次都不执行）")

    def test_no_test_is_skipped(self):
        """不许 skip / expectedFailure。

        跳过的用例不算产出——它只是「看起来有」。
        要跳过就把理由写进 docstring，并且**不许**用装饰器。
        """
        skipped = []
        for p in _test_files():
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not (isinstance(node, ast.FunctionDef)
                        and node.name.startswith("test")):
                    continue
                for d in node.decorator_list:
                    name = getattr(d, "attr", "") or getattr(
                        getattr(d, "func", None), "attr", "")
                    if name in ("skip", "skipIf", "skipUnless",
                                "expectedFailure"):
                        skipped.append(f"{p.name}::{node.name}")
        self.assertEqual(skipped, [], "有被跳过的用例")

    def test_every_test_file_has_a_module_docstring(self):
        """每个测试文件要有一句「这个文件守的是哪一块」。"""
        missing = [p.name for p in _test_files()
                   if not ast.get_docstring(ast.parse(p.read_text(encoding="utf-8")))]
        self.assertEqual(missing, [], "这些文件没有模块说明")

    def test_every_real_test_class_has_a_docstring(self):
        """每个真实测试类要有一句「这一组守的是哪个失败」。

        以 _ 开头的不算——那是基类与夹具，不是测试组。
        """
        missing = []
        for p in _test_files():
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
                if cls.name.startswith("_"):
                    continue
                if not ast.get_docstring(cls):
                    missing.append(f"{p.name}::{cls.name}")
        self.assertEqual(missing, [], "这些测试类没有说明")

    def test_files_importing_helpers_must_add_tests_dir(self):
        """import helpers 的文件，必须把 tests/ 放进 sys.path。

        否则只有 discover -t tests 那一种跑法能过，
        `python -m unittest tests.test_x` 一律 ImportError——
        同一份用例两种跑法一个通一个不通，是最难查的那种问题。
        """
        bad = []
        for p in _test_files():
            tree = ast.parse(p.read_text(encoding="utf-8"))
            if _imports_helpers(tree) and not _adds_tests_dir(tree):
                bad.append(p.name)
        self.assertEqual(bad, [], "这些文件按模块名跑不起来")

    def test_every_test_class_is_a_testcase(self):
        """名字以 Test 开头的类，**必须**继承 unittest.TestCase。

        不继承的话，unittest 根本不收集它——
        文件看起来有测试，实际那几条**从来没跑过**。
        （test_ui.TestDisabledUI 就这样藏了很久：
        两条用例、一段断言，运行时是空的。）
        """
        # 问 unittest 自己：**它到底收了哪些**。
        # 静态看继承链是不够的——
        # 基类可能来自别的模块（TempAppCase 在 helpers.py），
        # 运行时才是权威答案。
        suite = unittest.TestLoader().discover(
            str(TESTS), pattern="test_*.py", top_level_dir=str(TESTS))
        collected = set()

        def walk(s):
            for t in s:
                if isinstance(t, unittest.TestSuite):
                    walk(t)
                else:
                    collected.add((type(t).__module__, type(t).__name__))

        walk(suite)
        bad = []
        for p in _test_files():
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
                if not cls.name.startswith("Test"):
                    continue
                key = (p.stem, cls.name)
                if key not in collected:
                    bad.append(f"{p.name}::{cls.name}")
        self.assertEqual(bad, [],
                         "这些测试类没被 unittest 收到——它们的用例从来没跑过")

    def test_module_level_test_functions_take_no_arguments(self):
        """模块层的 test_ 函数会被 unittest 收集，而且**不带参数调用**。

        写成带 self 的就会在运行时 TypeError——
        而它又确实是「一个测试」，所以要专门守。
        """
        bad = []
        for p in _test_files():
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in tree.body:
                if not (isinstance(node, ast.FunctionDef)
                        and node.name.startswith("test")):
                    continue
                if node.args.args:
                    bad.append(f"{p.name}::{node.name}")
        self.assertEqual(bad, [],
                         "模块层的测试函数不能带参数（unittest 不传参）")

    def test_test_docstrings_may_not_get_worse(self):
        """存量用例的逐条说明：**只许变好，不许变差**。

        为什么用棘轮而不是「全部补齐」：
            七百多条里还有一批老用例没有逐条说明，
            一次性补完是一大笔信息量很低的文字；
            但**不许新增**——不然缺口会越滚越大。
            每补一条就把这个数调低一。

        数字就是承诺：它只会变小。
        """
        without = []
        for p in _test_files():
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (isinstance(node, ast.FunctionDef)
                        and node.name.startswith("test")
                        and not ast.get_docstring(node)):
                    without.append(f"{p.name}::{node.name}")
        self.assertLessEqual(
            len(without), DOC_BASELINE,
            f"没有逐条说明的用例涨到 {len(without)} 条"
            f"（基线 {DOC_BASELINE}）——"
            f"新增用例必须带 docstring；补齐一条就把基线调低一")

    def test_every_test_file_runs_standalone(self):
        """抽样：按模块名单跑也得能跑起来。

        抽 6 个而不是全跑——全跑要二十几秒，
        而抽样已经能抓住「忘了加 sys.path」这类问题。
        """
        files = _test_files()
        picked = [files[i] for i in range(0, len(files), max(1, len(files) // 6))][:6]
        for p in picked:
            with self.subTest(file=p.name):
                mod = "tests." + p.stem
                r = subprocess.run(
                    [sys.executable, "-m", "unittest", mod],
                    cwd=str(ROOT), capture_output=True, text=True,
                    encoding="utf-8", errors="replace")
                self.assertEqual(r.returncode, 0,
                                 f"{p.name} 按模块名跑失败：\n{r.stderr[-600:]}")


class TestMutationsAreCaught(unittest.TestCase):
    """变异抽查：把实现改坏，用例必须失败。

    这是「用例有产出」的**硬证明**：
    改了坏而用例还是绿的，说明它没在守它该守的东西。
    """

    def test_each_mutation_is_caught(self):
        for tag, rel, old, new, mod in MUTATIONS:
            with self.subTest(mutation=tag):
                f = ROOT / rel
                orig = f.read_text(encoding="utf-8")
                self.assertIn(old, orig,
                              f"变异锚点对不上了（{rel} 改过）：{tag}")
                f.write_text(orig.replace(old, new, 1), encoding="utf-8",
                            newline="")
                try:
                    r = subprocess.run(
                        [sys.executable, "-m", "unittest", mod],
                        cwd=str(ROOT), capture_output=True, text=True,
                        encoding="utf-8", errors="replace")
                finally:
                    f.write_text(orig, encoding="utf-8", newline="")
                self.assertNotEqual(
                    r.returncode, 0,
                    f"改坏了「{tag}」，{mod} 却还是绿的——"
                    f"这些用例没有守住它该守的东西")


if __name__ == "__main__":
    unittest.main()