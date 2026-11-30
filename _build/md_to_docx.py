# -*- coding: utf-8 -*-
"""把整合后的后端开发文档 Markdown 转换为 Word 文档。

    python _build/md_to_docx.py

依赖 _build/charter_lib.py 的 Builder（与项目其余文档同一套排版）。
"""
from __future__ import annotations

import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from charter_lib import Builder  # noqa: E402

SRC = os.path.join(ROOT, "第三把椅子-后端开发文档-v4.22.md")
OUT = os.path.join(ROOT, "第三把椅子-后端开发文档-v4.22.docx")

FENCE = chr(96) * 3
TOTAL_W = 16.2


def strip_inline(s: str) -> str:
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = s.replace("**", "").replace("`", "")
    return s


def split_row(line: str):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def is_sep(line: str) -> bool:
    cells = split_row(line)
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells)


def col_widths(rows, ncol):
    weights = []
    for i in range(ncol):
        best = 6
        for r in rows:
            if i < len(r):
                for ln in str(r[i]).split("\n"):
                    best = max(best, len(ln))
        weights.append(min(best, 40))
    total = sum(weights) or ncol
    ws = [max(1.6, TOTAL_W * w / total) for w in weights]
    scale = TOTAL_W / sum(ws)
    ws = [w * scale for w in ws]
    return ws


def main() -> None:
    src = io.open(SRC, encoding="utf-8").read()
    lines = src.split("\n")

    b = Builder()
    sec = b.doc.sections[0]
    sec.different_first_page_header_footer = True
    b.header_footer("第三把椅子 · 后端开发文档 v4.22",
                    footer_text="第三把椅子 · 后端开发文档 v4.22")

    i = 0
    n = len(lines)
    skip_toc = False
    while i < n:
        line = lines[i]

        if line.strip() == "## 目录":
            skip_toc = True
            b.h2("目录")
            b.toc("1-3")
            b.pagebreak()
            i += 1
            continue
        if skip_toc:
            if line.strip() == "---":
                skip_toc = False
            i += 1
            continue

        # 代码块
        if line.strip().startswith(FENCE):
            i += 1
            code = []
            while i < n and not lines[i].strip().startswith(FENCE):
                code.append(lines[i])
                i += 1
            i += 1
            if code:
                b.code(code)
            continue

        # 水平分隔线
        if re.fullmatch(r"-{3,}", line.strip()):
            i += 1
            continue

        # 标题
        m = re.match(r"^(#{1,6}) (.+)$", line)
        if m:
            lvl = len(m.group(1))
            text = strip_inline(m.group(2)).strip()
            if lvl == 1:
                b.h1(text)
            elif lvl == 2:
                b.h2(text)
            elif lvl == 3:
                b.h3(text)
            elif lvl == 4:
                b.h4(text)
            else:
                b.h5(text)
            i += 1
            continue

        # 表格
        if line.strip().startswith("|") and i + 1 < n and is_sep(lines[i + 1]):
            header = split_row(line)
            rows = []
            i += 2
            while i < n and lines[i].strip().startswith("|"):
                rows.append(split_row(lines[i]))
                i += 1
            ncol = len(header)
            rows = [(r + [""] * ncol)[:ncol] for r in rows]
            b.table(header, rows, col_widths(rows, ncol), size=8.5)
            continue

        # 引用块
        if line.strip().startswith(">"):
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip().lstrip(">").strip())
                i += 1
            b.note("", " ".join(x for x in buf if x))
            continue

        # 无序列表
        m = re.match(r"^(\s*)[-*]\s+(.*)$", line)
        if m:
            level = len(m.group(1)) // 2
            b.bullet(strip_inline(m.group(2)), level=min(level, 2))
            i += 1
            continue

        # 有序列表
        m = re.match(r"^(\s*)(\d+)\.\s+(.*)$", line)
        if m:
            b.numbered(int(m.group(2)), strip_inline(m.group(3)))
            i += 1
            continue

        # 空行
        if not line.strip():
            i += 1
            continue

        # 普通段落（合并连续行）
        buf = [line.strip()]
        i += 1
        while i < n and lines[i].strip() and not re.match(r"^\s*([#>|]|\d+\.\s|[-*]\s)", lines[i]) \
                and not lines[i].strip().startswith("|"):
            buf.append(lines[i].strip())
            i += 1
        b.body(strip_inline(" ".join(buf)))

    cp = b.doc.core_properties
    cp.title = "第三把椅子 后端开发文档 v4.22"
    cp.subject = "关系辅助型 AI 后端 · 权威开发规格"
    cp.author = "项目发起人"
    cp.comments = ("版本 v4.22 / 2026-11-30 / 由四份来源文档整合为单一后端开发文档。")

    b.save(OUT)
    print("SAVED:", OUT)


if __name__ == "__main__":
    main()