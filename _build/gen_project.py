# -*- coding: utf-8 -*-
"""项目启动书 · 技术与模块内容搬运器（由 _build/gen_project.py 生成）。

把立项书里的技术章节搬到《项目启动书》的新结构（第一层到第四层），
并重写标题编号与正文里的交叉引用。**生成物，勿手改。**
"""

from __future__ import annotations

import io
import os
import re

from charter_lib import *
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH

# ---------- 编号映射：立项书旧号 -> 项目启动书新号 ----------
# 先按精确匹配，再按最长前缀匹配；后缀原样保留。
EXACT = {
    "4.1": "8.1",
    "4.2.1": "8.1.5", "4.2.2": "8.1.6", "4.2.3": "8.1.7",
    "4.2.4": "8.5.1", "4.2.5": "8.5.2", "4.2.6": "8.5.3",
    "4.3.4": "8.2.2", "4.4": "8.2.3",
    "4.5": "8.3", "4.9": "7.5", "4.10": "8.6.1", "4.11": "C",
    "4.13": "7.8",
    "12": "8.4", "14": "7.2", "15": "7.4", "16": "7.6",
    "13": "D.9",
}
PREFIX = [
    ("4.1", "8.1"), ("4.2.1", "8.1.5"), ("4.2.2", "8.1.6"), ("4.2.3", "8.1.7"),
    ("4.2.4", "8.5.1"), ("4.2.5", "8.5.2"), ("4.2.6", "8.5.3"),
    ("4.3.4", "8.2.2"), ("4.4", "8.2.3"), ("4.5", "8.3"), ("4.9", "7.5"),
    ("4.10", "8.6.1"), ("4.11", "C"), ("4.13", "7.8"),
    ("12", "8.4"), ("13", "D.9"), ("14", "7.2"), ("15", "7.4"), ("16", "7.6"),
]


def map_num(num):
    if num in EXACT:
        return EXACT[num]
    best = None
    for pre, new in PREFIX:
        if num == pre or num.startswith(pre + "."):
            if best is None or len(pre) > len(best[0]):
                best = (pre, new)
    if best:
        pre, new = best
        return new + num[len(pre):]
    return None


# 立项书的附录在项目启动书里的落点（A/B 已搬进来，其余留在立项书）
APMAP = {"A": "8.4.2", "B": "8.3.10", "C": "立项书附录 A", "D": "立项书附录 B",
         "E": "立项书附录 C", "F": "立项书第 4 章", "G": "立项书附录 D",
         "H": "立项书附录 F", "I": "立项书附录 E"}
AP_RE = re.compile(r'附录\s*([A-I])((?:\.\d+)*)')

# 旧 4.4.x 等细分引用在新结构里没有一一对应，给出现在的落点。
FIXNUM = {
    "8.2.3.9.10.4": "8.2.3.6", "8.2.3.9.10": "8.2.3.6",
    "8.2.3.9.5": "8.2.3.6", "8.2.3.9.2": "8.2.3.6", "8.2.3.9": "8.2.3.6",
    "8.2.3.4.1": "8.2.3.4", "8.2.3.10": "D.9",
    "D.9.4.1": "D.9.4", "D.9.2.1": "D.9.2", "D.9.2.2": "D.9.2",
    "D.9.2.3": "D.9.2", "D.9.3.1": "D.9.3",
}

REF = re.compile(r'(?<![vV\d.])(\d{1,2}\.\d{1,2}(?:\.\d+)*(?:[a-z])?)(?![\d.])')
CHAP = re.compile(r'第\s*(\d{1,2})\s*章')
CHMAP = {"4": "8", "5": "11", "12": "8.4", "13": "D.9", "14": "7.2",
         "15": "7.4", "16": "7.6"}


def rewrite(text):
    text = REF.sub(lambda m: (map_num(m.group(1)) or m.group(0)), text)
    text = CHAP.sub(lambda m: ("第 %s 章" % CHMAP[m.group(1)])
                    if m.group(1) in CHMAP else m.group(0), text)
    text = AP_RE.sub(
        lambda m: (APMAP.get(m.group(1), "附录 " + m.group(1)) + m.group(2)), text)
    for a, b in FIXNUM.items():
        text = re.sub(r'(?<!\d.)' + re.escape(a) + r'(?!\d.)', b, text)
    return text


def rw_lines(lines):
    out = []
    for l in lines:
        l = re.sub(r'"([^"\n]*)"', lambda m: '"' + rewrite(m.group(1)) + '"', l)
        l = re.sub(r"'([^'\n]*)'", lambda m: "'" + rewrite(m.group(1)) + "'", l)
        out.append(l)
    return out


HEAD = re.compile(r'^(\s*)b\.(h1|h2|h3|label)\((["\'])(.*?)\3')
TITLE_OVERRIDE = {
    "附录 A  接口契约": "8.4.2  接口契约",
    "A.1  核心数据结构": "8.4.2.1  核心数据结构",
    "A.2  记忆层": "8.4.2.2  记忆层",
    "A.3  模型层": "8.4.2.3  模型层",
    "A.4  调解模块": "8.4.2.4  调解模块",
    "A.5  主动消息模块": "8.4.2.5  主动消息模块",
    "A.8  中枢 API 契约": "8.4.2.6  中枢 API 契约",
    "A.7  自研内核的协议形状": "8.4.2.7  自研内核的协议形状",
    "A.6  编排层与事件": "8.4.2.8  编排层与事件",
    "附录 B  配置与数据格式": "8.3.10  配置与数据格式",
    "B.1  config.toml": "8.3.10.1  config.toml",
    "B.2  用户状态文件": "8.3.10.2  用户状态文件",
    "B.3  资讯池条目": "8.3.10.3  资讯池条目",
    "B.4  记忆条目类型与主动消息资格": "8.3.10.4  记忆条目类型与主动消息资格",
}


def sections(fn):
    with io.open(fn, encoding="utf-8", newline="") as fh:
        lines = fh.read().split("\n")
    marks = []
    for i, l in enumerate(lines):
        m = HEAD.match(l)
        if m:
            marks.append((i, m.group(2), m.group(4)))
    out = []
    for k, (i, lvl, title) in enumerate(marks):
        end = marks[k + 1][0] if k + 1 < len(marks) else len(lines)
        out.append({"level": lvl, "title": title, "head_line": lines[i],
                    "body": lines[i + 1:end]})
    return out


NUMTITLE = re.compile(r'^(\d+(?:\.\d+)*(?:[a-z])?)\s+(.*)$')


def retitle(head_line, level_map, force=None, src=None, post=None):
    m = HEAD.match(head_line)
    old = m.group(4)
    if old in TITLE_OVERRIDE:
        title = TITLE_OVERRIDE[old]
        return '%sb.%s("%s")' % (m.group(1), level_map[m.group(2)], title)
    if src == "charter_s7.py":
        sm = re.match(r'^(\d+)\s+(.*)$', old)
        if sm:
            if sm.group(1) == "13":
                title = "D.9.1  %s" % sm.group(2)
            else:
                title = "D.9.1.%s  %s" % (int(sm.group(1)) + 1, sm.group(2))
            return '%sb.%s("%s")' % (m.group(1), level_map[m.group(2)], title)
    mm = NUMTITLE.match(old)
    if mm:
        num = map_num(mm.group(1)) or mm.group(1)
        if post and num in post:
            num = post[num]
        title = "%s  %s" % (num, mm.group(2))
    else:
        title = old
    if force:
        title = force
    return '%sb.%s("%s")' % (m.group(1), level_map[m.group(2)], title.replace('"', '\\"'))


def pick(fn, prefixes):
    secs = sections(fn)
    order = {"h1": 0, "h2": 1, "h3": 2}
    out, i = [], 0
    while i < len(secs):
        s = secs[i]
        if (not prefixes) or any(s["title"].startswith(p) for p in prefixes):
            lvl = order.get(s["level"], 3)
            out.append(s)
            j = i + 1
            while j < len(secs) and order.get(secs[j]["level"], 3) > lvl:
                out.append(secs[j]); j += 1
            i = j
        else:
            i += 1
    return out


def emit(buf, fn_name, src, prefixes, level_map, force=None, post=None):
    picked = pick(src, prefixes)
    lines_out = []
    for idx, s in enumerate(picked):
        lines_out.append(retitle(s["head_line"], level_map,
                                 force if idx == 0 else None, src, post))
        lines_out.extend(rw_lines(s["body"]))
    buf += ["", "", "def %s(b) -> None:" % fn_name,
            '    """%s"""' % (picked[0]["title"] if picked else "")]
    buf += lines_out


BASE = os.path.dirname(os.path.abspath(__file__))
SRC2 = os.path.join(BASE, "src_charter_s2.py")
SRC5 = os.path.join(BASE, "src_charter_s5.py")

PLAN = [
    # --- 项目启动书：第三层 技术方案 ---
    ("gen_8_1",  SRC2,             ["4.1 "],   {"h2": "h4", "h3": "h5"}, None),
    ("gen_8_1b", SRC2,             ["4.2.1 "], {"h2": "h5", "h3": "h6"}, None),
    ("gen_8_2_2", SRC2,            ["4.3.4 "], {"h2": "h5", "h3": "h6"}, None),
    ("gen_8_3",  SRC2,             ["4.5 "],   {"h2": "h4", "h3": "h5"}, None),
    ("gen_8_4_1", "charter_s6.py", [],         {"h1": "h5", "h2": "h6", "h3": "h6"}, None),
    ("gen_8_5_1", SRC2,            ["4.2.4 "], {"h2": "h5", "h3": "h6"}, None),
    ("gen_8_5_2", SRC2,            ["4.2.5 ", "4.2.6 "], {"h2": "h5", "h3": "h6"}, None),
    ("gen_8_6_1", "charter_s3.py", ["4.10 "],  {"h2": "h5", "h3": "h6"}, None),
]

SPEC_PLAN = [
    # --- 技术规格：模块实现说明 ---
    ("gen_7_2",  "charter_s8.py",  [],         {"h1": "h4", "h2": "h5", "h3": "h5"}, None),
    ("gen_7_4",  "charter_s9.py",  [],         {"h1": "h4", "h2": "h5", "h3": "h5"}, None),
    ("gen_7_5",  "charter_s3.py",  ["4.9 "],   {"h2": "h4", "h3": "h5"}, None),
    ("gen_7_6",  "charter_s10.py", [],         {"h1": "h4", "h2": "h5", "h3": "h5"}, None),
    ("gen_7_8",  "charter_s4c.py", ["4.13 "],  {"h2": "h4", "h3": "h5"}, None),
    # --- 技术规格：字段与明细 ---
    ("gen_8_3_10", SRC5,           ["附录 B"],  {"h1": "h4", "h2": "h5", "h3": "h5"}, None),
    ("gen_8_4_2", SRC5,            ["附录 A"],  {"h1": "h4", "h2": "h5", "h3": "h5"}, None),
    ("gen_c",    "charter_s3.py", ["4.11 "],  {"h2": "h3", "h3": "h4"}, "C  终端交互契约（研发阶段形态）"),
    # --- 技术规格：研发过程记录 ---
    ("gen_e_1",  "charter_s4a.py", [],        {"h1": "h2", "h2": "h3", "h3": "h4"},
     "第 5 章  工程问题清单（研发过程记录）"),
    ("gen_e_2",  "charter_s4b.py", [],        {"h1": "h3", "h2": "h3", "h3": "h4"}, None),
    ("gen_d_9",  "charter_s7.py", [],         {"h1": "h5", "h2": "h6", "h3": "h6"}, None),
]


def build():
    buf = ['# -*- coding: utf-8 -*-',
           '"""项目启动书 · 技术与模块内容（由 _build/gen_project.py 生成）。',
           '',
           '把立项书里的技术章节搬到《项目启动书》的新结构，',
           '并重写标题编号与正文交叉引用。**生成物，勿手改。',
           '"""',
           '', 'from __future__ import annotations', '',
           'import io, os, re',
           '',
           'from charter_lib import *',
           'from docx.shared import Pt, Cm, RGBColor',
           'from docx.enum.text import WD_ALIGN_PARAGRAPH',
           '']
    SPEC_POST = {"7.2": "1.1", "7.4": "1.2", "7.5": "1.3", "7.6": "1.4",
                 "7.8": "1.5", "8.3.10": "2", "8.4.2": "3", "C": "4"}
    for fn_name, src, prefixes, level_map, force in PLAN:
        path = src if os.path.isabs(src) else os.path.join(BASE, src)
        emit(buf, fn_name, path, prefixes, level_map, force)
    for fn_name, src, prefixes, level_map, force in SPEC_PLAN:
        path = src if os.path.isabs(src) else os.path.join(BASE, src)
        emit(buf, fn_name, path, prefixes, level_map, force, SPEC_POST)
    out = os.path.join(BASE, "project_gen.py")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(buf))
    print("generated project_gen.py", os.path.getsize(out), "bytes")


if __name__ == "__main__":
    build()