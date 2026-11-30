# -*- coding: utf-8 -*-
"""为二、三级标题补齐实现状态标记，并消除重复的普通小节标题。"""
from __future__ import annotations
import io, re, sys

sys.stdout.reconfigure(encoding="utf-8")
DOC = r"E:\PersonalProgram\第三把椅子\第三把椅子-后端开发文档-v4.22.md"

t = io.open(DOC, encoding="utf-8").read()

# 1) 消除重复的普通小节标题
t = t.replace(
    "### 读取视图结构\n\n`my_share.view`",
    "### 读取视图结构\n\n`my_share.view`")
t = t.replace("### 约束\n\n无 shared 目录。", "### 数据约束\n\n无 shared 目录。")
t = t.replace("### 约束\n\n| 约束 | 内容 |", "### 会合点约束\n\n| 约束 | 内容 |")

# 2) 二、三级标题补标记
FENCE = chr(96) * 3
lines = t.split("\n")
infence = False
cur_h2 = ""
out = []
SPEC_SECTIONS = ("3.5", "4.7", "4.8", "4.9")
added = 0
for l in lines:
    if l.strip().startswith(FENCE):
        infence = not infence
        out.append(l)
        continue
    if infence:
        out.append(l)
        continue
    m = re.match(r"^(#{2,3}) (.+)$", l)
    if m:
        level, text = m.group(1), m.group(2)
        if level == "##":
            cur_h2 = text
        has = any(x in text for x in ("\u2705", "\U0001F4D0", "\U0001F52E"))
        if not has and not text.startswith("目录"):
            sec = cur_h2.split(" ")[0] if cur_h2 else ""
            mark = ("\U0001F4D0\u8bbe\u8ba1\u89c4\u683c\u5f85\u5b9e\u73b0"
                    if any(sec.startswith(s) for s in SPEC_SECTIONS)
                    else "\u2705\u5df2\u5b9e\u73b0")
            l = "%s %s %s" % (level, text, mark)
            added += 1
    out.append(l)

t = "\n".join(out)
io.open(DOC, "w", encoding="utf-8", newline="").write(t)
print("markers added:", added)
print("chars", len(t))