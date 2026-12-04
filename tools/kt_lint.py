# -*- coding: utf-8 -*-
"""\u7c97\u68c0 Kotlin \u6587\u4ef6\u7684\u62ec\u53f7\u5e73\u8861\uff08\u6ca1\u6709\u7f16\u8bd1\u5668\u65f6\u7684\u6700\u4f4e\u9650\u5ea6\u81ea\u68c0\uff09\u3002"""
import sys
from pathlib import Path

ROOT = Path("android/thirdchair-location/src")
bad = 0
for p in sorted(ROOT.rglob("*.kt")):
    text = p.read_text(encoding="utf-8")
    # \u53bb\u6389\u5b57\u7b26\u4e32\u4e0e\u6ce8\u91ca\uff08\u7c97\u68c0\uff09
    out = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            if text[i:i+3] == '"""':
                j = text.find('"""', i + 3)
                i = (j + 3) if j > 0 else n
                continue
            i += 1
            while i < n and text[i] != '"':
                if text[i] == "\\":
                    i += 1
                i += 1
            i += 1
            continue
        if c == "'":
            i += 1
            while i < n and text[i] != "'":
                if text[i] == "\\":
                    i += 1
                i += 1
            i += 1
            continue
        if text[i:i+2] == "//":
            j = text.find("\n", i)
            i = j if j > 0 else n
            continue
        if text[i:i+2] == "/*":
            j = text.find("*/", i)
            i = (j + 2) if j > 0 else n
            continue
        out.append(c)
        i += 1
    stripped = "".join(out)
    for op, cl, name in (("{", "}", "brace"), ("(", ")", "paren"),
                          ("[", "]", "bracket")):
        d = stripped.count(op) - stripped.count(cl)
        if d != 0:
            print(f"FAIL {p}: {name} \u5dee {d}")
            bad += 1
print("brace/paren/bracket \u5e73\u8861\u68c0\u67e5\uff1a", "\u5168\u90e8\u901a\u8fc7" if bad == 0 else f"{bad} \u4e2a\u95ee\u9898")
sys.exit(1 if bad else 0)
