# -*- coding: utf-8 -*-
"""测试套件审计：把「质量、规范、覆盖」变成一份可读的报告。

    python tools/test_audit.py            # 跑全套审计并写报告
    python tools/test_audit.py --fast     # 跳过变异与单文件跑（几秒出结果）

产出：
    bench/results/test_report.json    机器可读
    bench/results/test_report.md      人读（表 + 结论 + 待办）

为什么要有这个工具：
    「所有用例都绿」不等于「所有用例都有产出」。
    一个没有断言的用例、一个断言藏在 if 里的用例、
    一个按模块名跑不起来的文件——它们都是**看起来有、其实是空的**。
    这份报告把这类问题逐条列出来，并且**给出数字**，
    让「质量」这件事可以被盯，而不是靠感觉。

四项：
    1. 硬规则：有没有空转的用例、有没有跳过的、有没有缺说明的；
    2. 规范度：模块 / 类 / 用例三层的说明覆盖率；
    3. 覆盖缺口：哪些源模块还没有用例直接引用；
    4. 变异抽查：把实现改坏，用例抓不抓得住（这是「有产出」的硬证明）。
"""

from __future__ import annotations

import ast
import glob
import io
import json
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(ROOT / "src"))

from test_suite_quality import (  # noqa: E402
    MUTATIONS, _adds_tests_dir, _assertions, _conditional_assertions,
    _imports_helpers, _test_files,
)

OUT_DIR = ROOT / "bench" / "results"


# ---------------- 1 硬规则 ----------------

def scan_static() -> dict:
    files = _test_files()
    total = 0
    no_assert = []
    cond_only = []
    skipped = []
    no_module_doc = []
    no_class_doc = []
    no_test_doc = []
    not_standalone = []
    for p in files:
        src = p.read_text(encoding="utf-8")
        tree = ast.parse(src)
        if not ast.get_docstring(tree):
            no_module_doc.append(p.name)
        for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
            if cls.name.startswith("_"):
                continue
            if not ast.get_docstring(cls):
                no_class_doc.append(f"{p.name}::{cls.name}")
        for node in ast.walk(tree):
            if not (isinstance(node, ast.FunctionDef)
                    and node.name.startswith("test")):
                continue
            total += 1
            a = _assertions(node)
            c = _conditional_assertions(node)
            if not a:
                no_assert.append(f"{p.name}::{node.name}")
            elif len(c) == len(a):
                cond_only.append(f"{p.name}::{node.name}")
            for d in node.decorator_list:
                nm = getattr(d, "attr", "") or getattr(
                    getattr(d, "func", None), "attr", "")
                if nm in ("skip", "skipIf", "skipUnless", "expectedFailure"):
                    skipped.append(f"{p.name}::{node.name}")
            if not ast.get_docstring(node):
                no_test_doc.append(f"{p.name}::{node.name}")
        if _imports_helpers(tree) and not _adds_tests_dir(tree):
            not_standalone.append(p.name)
    # 哪些 Test* 类 unittest 根本没收到（它们的用例从来没跑过）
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
    not_collected = []
    for p in files:
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
            if not cls.name.startswith("Test"):
                continue
            if (p.stem, cls.name) not in collected:
                not_collected.append(f"{p.name}::{cls.name}")
    return {
        "files": len(files),
        "tests": total,
        "no_assert": no_assert,
        "asserts_only_conditional": cond_only,
        "skipped": skipped,
        "module_without_doc": no_module_doc,
        "real_class_without_doc": no_class_doc,
        "test_without_doc": no_test_doc,
        "helpers_but_not_standalone": not_standalone,
        "class_not_collected": not_collected,
    }


# ---------------- 2 覆盖缺口 ----------------

def coverage_gaps() -> list:
    """哪些源模块还没有被用例真正跑到。

    分两种：
        直接引用 —— 用例里 import 了它；
        间接覆盖 —— 用例 import 了它的**包**，而那个包的 __init__
                     会把它一起加载（插件层就是这种结构）。

    只有两种都不算的，才是真的空白。
    """
    srcs = {}
    for p in glob.glob(str(ROOT / "src" / "tc" / "**" / "*.py"), recursive=True):
        if p.endswith("__init__.py"):
            continue
        rel = os.path.relpath(p, str(ROOT / "src" / "tc"))
        srcs[rel[:-3].replace("\\", ".").replace("/", ".")] = rel
    touched = set()
    for p in glob.glob(str(TESTS / "test_*.py")):
        txt = Path(p).read_text(encoding="utf-8")
        for m in re.finditer(r"(?:from|import)\s+tc\.([A-Za-z0-9_.]+)", txt):
            touched.add(m.group(1))
    gaps = []
    for mod, rel in sorted(srcs.items()):
        if mod in touched:
            continue
        pkg, _, leaf = mod.rpartition(".")
        covered = False
        if pkg and pkg in touched:
            init = ROOT / "src" / "tc" / (pkg.replace(".", "/") + "/__init__.py")
            try:
                if leaf in init.read_text(encoding="utf-8"):
                    covered = True
            except OSError:
                pass
        if not covered:
            gaps.append(mod)
    return gaps


# ---------------- 3 变异抽查 ----------------

def run_mutations() -> list:
    out = []
    for tag, rel, old, new, mod in MUTATIONS:
        f = ROOT / rel
        orig = f.read_text(encoding="utf-8")
        if old not in orig:
            out.append({"mutation": tag, "module": mod, "status": "ANCHOR-GONE"})
            continue
        f.write_text(orig.replace(old, new, 1), encoding="utf-8", newline="")
        try:
            r = subprocess.run([sys.executable, "-m", "unittest", mod],
                               cwd=str(ROOT), capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
        finally:
            f.write_text(orig, encoding="utf-8", newline="")
        out.append({"mutation": tag, "module": mod,
                    "caught": r.returncode != 0,
                    "status": "caught" if r.returncode != 0 else "MISSED"})
    return out


# ---------------- 4 单文件可跑 ----------------

def run_standalone() -> list:
    bad = []
    for p in _test_files():
        mod = "tests." + p.stem
        r = subprocess.run([sys.executable, "-m", "unittest", mod],
                           cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0:
            bad.append({"file": p.name, "tail": (r.stderr or "")[-300:]})
    return bad


# ---------------- 报告 ----------------

def write_report(st: dict, gaps: list, muts: list, standalone_bad: list,
                 suite: dict) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "suite": suite,
        "static": st,
        "coverage_gaps": gaps,
        "mutations": muts,
        "standalone_failures": standalone_bad,
    }
    (OUT_DIR / "test_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    def pct(n, d):
        return "%.0f%%" % (100.0 * n / d) if d else "-"

    total = st["tests"]
    doc_tests = total - len(st["test_without_doc"])
    caught = sum(1 for m in muts if m.get("status") == "caught")
    lines = []
    a = lines.append
    a("# 测试套件审计报告")
    a("")
    a(f"生成时间：{report['generated_at']}")
    a("")
    a("## 一、总览")
    a("")
    a("| 项 | 数 |")
    a("|---|---|")
    a(f"| 测试文件 | {st['files']} |")
    a(f"| 用例总数 | {total} |")
    a(f"| 源模块没被用例**直接 import** | {len(gaps)} |")
    a(f"| 用例失败 | {suite.get('failures', 0)} |")
    a(f"| 用例错误 | {suite.get('errors', 0)} |")
    a("")
    a("## 二、硬规则（每一条破了都说明有一段是空的）")
    a("")
    a("| 规则 | 违规数 | 结论 |")
    a("|---|---|---|")
    rows = [
        ("每条用例至少一条断言", st["no_assert"]),
        ("断言不能只藏在 if 里", st["asserts_only_conditional"]),
        ("不许 skip / expectedFailure", st["skipped"]),
        ("每个测试文件有模块说明", st["module_without_doc"]),
        ("每个真实测试类有类说明", st["real_class_without_doc"]),
        ("import helpers 的文件能按模块名跑", st["helpers_but_not_standalone"]),
        ("每个 Test* 类都被 unittest 收到", st["class_not_collected"]),
    ]
    for name, bad in rows:
        a(f"| {name} | {len(bad)} | {'通过' if not bad else '不合规'} |")
    a("")
    a("## 三、规范度（说明覆盖率）")
    a("")
    a("| 层 | 覆盖率 | 说明 |")
    a("|---|---|---|")
    a(f"| 模块 | {pct(st['files'] - len(st['module_without_doc']), st['files'])} "
      f"| 每个文件一句话说清它守的是哪一块 |")
    a(f"| 测试类 | {pct(total and st['files'] - len(st['real_class_without_doc']), st['files'])} "
      f"| 每组一句话说清它守的是哪个失败 |")
    a(f"| 用例 | {pct(doc_tests, total)} "
      f"| 每条一句话说清它为什么重要（存量待补） |")
    a("")
    a("## 四、变异抽查（把实现改坏，用例抓不抓得住）")
    a("")
    a("| 变异 | 对应用例 | 结果 |")
    a("|---|---|---|")
    for m in muts:
        mark = {"caught": "抓住了", "MISSED": "**漏了**"}.get(m.get("status"),
                                                            m.get("status"))
        a(f"| {m['mutation']} | `{m['module']}` | {mark} |")
    a("")
    if muts:
        a(f"抓住 {caught}/{len(muts)}。")
    else:
        a("（这次是 --fast，跳过变异抽查；去掉 --fast 才跑）")
    a("")
    a("## 五、覆盖缺口")
    a("")
    a("这些源模块没有被任何用例**直接 import**。")
    a("")
    a("注意：这只是**线索**，不是结论——")
    a("大部分模块是被它们的调用方带着执行的（比如 `infra.logging` 几乎每个用例都在跑）。")
    a("本项目不引第三方覆盖率工具（硬依赖只有 numpy），"
       "所以「真实行覆盖率」这一项暂时没有数字；")
    a("要知道自己缺什么，靠的是**变异抽查**：改坏了而没被抓住，才是真的缺。")
    a("")
    for g in gaps:
        a(f"- `{g}`")
    a("")
    a("## 六、单文件可跑性")
    a("")
    if standalone_bad:
        for b in standalone_bad:
            a(f"- **{b['file']}** 跑不起来")
    else:
        a(f"全部 {st['files']} 个文件都能按模块名单独跑。")
    a("")
    (OUT_DIR / "test_report.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    fast = "--fast" in sys.argv
    print("== 静态扫描 ==")
    st = scan_static()
    print("   文件 %d / 用例 %d" % (st["files"], st["tests"]))
    print("== 覆盖缺口 ==")
    gaps = coverage_gaps()
    print("   %d 个源模块没有被直接引用" % len(gaps))
    muts = [] if fast else run_mutations()
    if not fast:
        print("== 变异抽查 ==")
        for m in muts:
            print("   %-40s %s" % (m["mutation"], m["status"]))
    standalone_bad = [] if fast else run_standalone()
    print("== 跑全套 ==")
    r = subprocess.run([sys.executable, "-m", "unittest", "discover",
                        "-s", "tests", "-t", "tests", "-p", "test_*.py"],
                       cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    tail = [l for l in (r.stderr or "").splitlines()
            if l.startswith(("Ran ", "OK", "FAILED"))]
    suite = {"returncode": r.returncode, "tail": tail[-2:]}
    try:
        m = re.search(r"Ran (\d+) tests", (r.stderr or ""))
        suite["tests"] = int(m.group(1)) if m else 0
    except Exception:
        suite["tests"] = 0
    suite["failures"] = (r.stderr or "").count("FAIL:")
    suite["errors"] = (r.stderr or "").count("ERROR:")
    print("   " + " / ".join(tail[-2:]))
    write_report(st, gaps, muts, standalone_bad, suite)
    print()
    print("报告：bench/results/test_report.md")
    print("      bench/results/test_report.json")
    # 退出码：硬规则有违规，或全套有失败，就是不合格
    hard = (len(st["no_assert"]) + len(st["asserts_only_conditional"])
            + len(st["skipped"]) + len(st["module_without_doc"])
            + len(st["real_class_without_doc"])
            + len(st["helpers_but_not_standalone"])
            + len(st["class_not_collected"]) + len(standalone_bad))
    missed = sum(1 for m in muts if m.get("status") == "MISSED")
    bad = hard + missed + (suite["failures"] + suite["errors"])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())