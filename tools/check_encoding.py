# -*- coding: utf-8 -*-
"""编码坏字扫描：找出 U+FFFD（U+FFFD）。

跑法：
    python tools/check_encoding.py
    python tools/check_encoding.py --staged

为什么要有它：

    写文件的时候偶发会**掉字**——本该是一个汉字的地方
    变成了 U+FFFD（U+FFFD）。这种坏字有两个害处：

      1. **看不懂**：注释、文档、提示词里突然冒出「U+FFFD」，
         读的人（和模型）只能猜。
      2. **可能改语义**：如果掉的是**代码**里的字面量，
         那就不是注释的问题了——是行为变了，而且极难查。

    本仓库的注释和文档全是中文，
    掉字的机会比纯英文项目大得多，
    所以值得有一道自动检查。

    退出码 0 = 通过，1 = 有问题。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: 扫这些后缀（源码 + 文档）。
SUFFIXES = {
    ".py", ".ts", ".kt", ".kts", ".md", ".json", ".toml", ".sql",
    ".xml", ".pro", ".yml", ".yaml", ".txt", ".properties",
}

#: 这些目录不扫（太大 / 不是我们的源码）。
SKIP_DIRS = {
    ".git", "node_modules", "models", "memories", "state", "logs",
    "pools", "hint_channel", ".tmp_tests", "dist", "build",
    ".gradle", "__pycache__", ".pytest_cache", ".venv", "venv",
}

#: 允许出现 U+FFFD 的文件（数据文件里可能有真实的内容）。
ALLOW: set[str] = set()


def iter_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.suffix.lower() not in SUFFIXES:
            continue
        out.append(p)
    return out


def scan(root: Path) -> list[tuple[Path, int]]:
    bad: list[tuple[Path, int]] = []
    for p in iter_files(root):
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            # \u4e0d\u662f UTF-8 \u7684\u6587\u4ef6\uff1a\u66f4\u7c89\u7684\u95ee\u9898\uff0c\u4e5f\u7b97\u4e00\u8d28\u62a5\u4e86
            bad.append((p, -1))
            continue
        n = text.count("\ufffd")
        if n and p.relative_to(root).as_posix() not in ALLOW:
            bad.append((p, n))
    return bad


def main() -> int:
    ap = argparse.ArgumentParser(description="\u7f16\u7801\u574f\u5b57\u626b\u63cf")
    ap.add_argument("--staged", action="store_true",
                    help="\u53ea\u626b\u5df2\u6682\u5b58\u7684\u6587\u4ef6")
    args = ap.parse_args()

    if args.staged:
        proc = subprocess.run(["git", "diff", "--cached", "--name-only"],
                              capture_output=True, text=True, cwd=str(ROOT))
        files = [ROOT / line.strip() for line in proc.stdout.splitlines()
                 if line.strip()]
        bad: list[tuple[Path, int]] = []
        for f in files:
            if not f.exists() or f.suffix.lower() not in SUFFIXES:
                continue
            try:
                n = f.read_text(encoding="utf-8").count("\ufffd")
            except UnicodeDecodeError:
                n = -1
            if n:
                bad.append((f, n))
    else:
        bad = scan(ROOT)

    print("\u7f16\u7801\u574f\u5b57\u626b\u63cf")
    if not bad:
        print("  \u6ca1\u6709\u53d1\u73b0\u7834\u4e59\u5b57 \u2713")
        return 0
    for f, n in bad:
        rel = f.relative_to(ROOT).as_posix() if f.is_relative_to(ROOT) else str(f)
        if n < 0:
            print(f"  ERROR {rel}: \u4e0d\u662f\u5408\u6cd5\u7684 UTF-8")
        else:
            print(f"  ERROR {rel}: {n} \u4e2a \uff08U+FFFD\uff09")
    print(f"  \u5171 {len(bad)} \u4e2a\u6587\u4ef6\u6709\u95ee\u9898\u3002"
          "\u5b83\u4eec\u4f1a\u8ba9\u6ce8\u91ca\u548c\u6587\u6863\u53d8\u6210\u4e0d\u53ef\u8bfb\u3002")
    return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
