# -*- coding: utf-8 -*-
"""《第三把椅子 后端开发文档 v4.22》结构与禁用内容校验。

用法：python _build/validate_doc.py
退出码非零表示存在不合规项。
"""
from __future__ import annotations
import io, re, sys
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8")

DOC = r"E:\PersonalProgram\第三把椅子\第三把椅子-后端开发文档-v4.22.md"
FENCE = chr(96) * 3
MARKERS = ["\u2705", "\U0001F4D0", "\U0001F52E"]

t = io.open(DOC, encoding="utf-8").read()
lines = t.split("\n")
infence = False
heads, body = [], []
for l in lines:
    if l.strip().startswith(FENCE):
        infence = not infence
        body.append("")
        continue
    if infence:
        body.append("")
        continue
    body.append(l)
    if re.match(r"^#{1,6} ", l):
        heads.append(l)
bt = "\n".join(body)

# 文档主标题与附录 B 属版本说明区，不参与正文禁用项扫描
i_chg = bt.find("# 附录B 变更记录")
scan = bt[:i_chg] if i_chg > 0 else bt
scan = "\n".join(l for l in scan.split("\n")
                 if not l.startswith("# 《第三把椅子 后端开发文档"))

problems = []

print("=== 标题缺标记 ===")
for h in heads:
    if h.startswith("# 《第三把椅子") or h == "## 目录":
        continue
    lvl = len(h) - len(h.lstrip("#"))
    if lvl > 3:
        continue  # 四级及以下为结构性子节，状态由上级继承
    if not any(m in h for m in MARKERS):
        print("  ", h)
        problems.append("marker:" + h)

print("=== 重复标题 ===")
for h, n in Counter(heads).items():
    if n > 1 and "【硬约束/不变式】" not in h:
        print("  ", n, h)
        problems.append("dup:" + h)

print("=== 禁用内容扫描 ===")
checks = {
    "U+FFFD 乱码": chr(0xFFFD) in t,
    "全角问号": chr(0xFF1F) in t,
    "评审对话": "评审" in scan,
    "任务编号 Txx": bool(re.search(r"\bT\d+\.\d+", scan)),
    "立项假设 H1-H3": bool(re.search(r"\bH[123]\b", scan)),
    "停止条件 K1-K4": bool(re.search(r"\bK[1234]\b", scan)),
    "踩坑叙事": ("实测发现" in scan) or ("踩坑" in scan),
    "版本迭代备注": bool(re.search(r"v4\.\d+", scan)),
    "界面原型": bool(re.search(r"(界面原型|原型图|交互稿|页面原型)", scan)),
    "疑问句尾 吗": bool(re.search(r"吗[?？。\s]", scan)),
    "疑问句起句": bool(re.search(r"^\s*[·*-]?\s*(如何|为什么|怎么|是否)", scan, re.M)),
}
for k, v in checks.items():
    print(("  BAD   " if v else "  ok    ") + k)
    if v:
        problems.append(k)

print()
print("chars", len(t), "lines", t.count("\n"), "headings", len(heads))
print("PROBLEMS:", len(problems))
for p in problems:
    print("  -", p)
sys.exit(1 if problems else 0)