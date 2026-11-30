# -*- coding: utf-8 -*-
"""按正文标题重新生成目录，保证目录锚点与标题一一对应。

锚点规则与 GitHub 一致：小写、去除非字母数字下划线连字符与空格以外的字符、
空格转连字符；重复标题按出现次序追加 -1、-2 后缀。
"""
from __future__ import annotations
import io, re, sys
from collections import defaultdict

sys.stdout.reconfigure(encoding="utf-8")
DOC = r"E:\PersonalProgram\第三把椅子\第三把椅子-后端开发文档-v4.22.md"
FENCE = chr(96) * 3
KEEP = re.compile(r"[^\w\- ]", re.UNICODE)
SKIP_TITLE = "\u3010\u786c\u7ea6\u675f/\u4e0d\u53d8\u5f0f\u3011"
DOC_TITLE = "\u300a\u7b2c\u4e09\u628a\u6905\u5b50"
TOC_TITLE = "\u76ee\u5f55"


def base_anchor(text: str) -> str:
    s = text.strip().lower()
    s = KEEP.sub("", s)
    return s.replace(" ", "-")


t = io.open(DOC, encoding="utf-8").read()
lines = t.split("\n")
infence = False
heads = []
for l in lines:
    if l.strip().startswith(FENCE):
        infence = not infence
        continue
    if infence:
        continue
    m = re.match(r"^(#{1,3}) (.+)$", l)
    if m:
        heads.append((len(m.group(1)), m.group(2).strip()))

seen = defaultdict(int)
anchors = []
for lvl, txt in heads:
    b = base_anchor(txt)
    n = seen[b]
    seen[b] += 1
    anchors.append(b if n == 0 else "%s-%d" % (b, n))

entries = []
for idx, (lvl, txt) in enumerate(heads):
    if txt.startswith(DOC_TITLE) or txt == TOC_TITLE:
        continue
    if SKIP_TITLE in txt:
        continue
    entries.append((lvl, txt, anchors[idx]))

buf = ["## " + TOC_TITLE, ""]
for lvl, txt, a in entries:
    indent = "  " * (lvl - 1)
    buf.append("%s- [%s](#%s)" % (indent, txt, a))
buf.append("")
toc_text = "\n".join(buf)

i0 = t.index("## " + TOC_TITLE)
i1 = t.index("\n---", i0)
t = t[:i0] + toc_text + t[i1:]

io.open(DOC, "w", encoding="utf-8", newline="").write(t)
print("toc entries:", len(entries))
print("chars", len(t))