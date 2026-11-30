# -*- coding: utf-8 -*-
"""校验目录锚点与正文标题是否一一对应。"""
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
anchors = set()
for lvl, txt in heads:
    b = base_anchor(txt)
    n = seen[b]
    seen[b] += 1
    anchors.add(b if n == 0 else "%s-%d" % (b, n))

toc_links = re.findall(r"^\s*[-*] \[([^\]]+)\]\(#([^)]+)\)", t, re.M)
print("TOC entries:", len(toc_links))
bad = 0
for label, a in toc_links:
    if a not in anchors:
        print("  MISSING ANCHOR:", a, "|", label)
        bad += 1
print("bad:", bad)
sys.exit(1 if bad else 0)