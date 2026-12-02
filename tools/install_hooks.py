# -*- coding: utf-8 -*-
"""把 pre-commit hook 装进 .git/hooks/。

为什么要有这个：
    .gitignore 挡不住**已经暂存**的内容。
    提交前再扫一遍暂存区，是最后一道、也是最有效的一道。

    （.git/hooks/ 不进版本库——每个克隆都要自己装一次。
      这是刻意的：hook 是本机行为，不该由仓库替你决定。）

用法：
    python tools/install_hooks.py
    python tools/install_hooks.py --check    # 只看装没装
"""
from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "tools" / "hooks" / "pre-commit"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="install_hooks")
    ap.add_argument("--check", action="store_true", help="只看装没装")
    args = ap.parse_args(argv)

    hooks_dir = ROOT / ".git" / "hooks"
    target = hooks_dir / "pre-commit"

    if args.check:
        ok = target.exists() and "scan_secrets" in target.read_text(
            encoding="utf-8", errors="replace")
        print("pre-commit hook：", "已装 ✓" if ok else "未装 ✗")
        return 0 if ok else 1

    if not SRC.exists():
        print(f"找不到模板：{SRC}", file=sys.stderr)
        return 1
    hooks_dir.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copy2(SRC, target)
    except PermissionError:
        print(f"写不进 {target}", file=sys.stderr)
        print("", file=sys.stderr)
        print("两种办法：", file=sys.stderr)
        print("  1. 用管理员权限或换用有写权限的克隆重跑本命令", file=sys.stderr)
        print("  2. 手动复制（效果一样）：", file=sys.stderr)
        print(f"     copy {SRC} {target}", file=sys.stderr)
        print("", file=sys.stderr)
        print("在那之前，提交前请自己跑一遍：", file=sys.stderr)
        print("     python tools/scan_secrets.py --staged", file=sys.stderr)
        return 1
    # Windows 上 git 需要这个才当它是可执行脚本
    mode = target.stat().st_mode
    target.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"已安装：{target}")
    print("（.git/hooks/ 不进版本库，每个克隆都要自己装一次）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
