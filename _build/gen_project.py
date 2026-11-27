# -*- coding: utf-8 -*-
"""生成 project_gen.py：把立项书的技术章节搬到项目启动书，编号与交叉引用一并重写。"""
import io, os, re, sys
sys.stdout.reconfigure(encoding="utf-8")
BASE = r"E:\PersonalProgram\第三把椅子\_build"
OUT = os.path.join(BASE, "project_gen.py")
HEAD = re.compile(r'^(\s*)b\.(h1|h2|h3|label)\((["\'])(.*?)\3\s*[,)]')
ORDER = {"h1": 0, "h2": 1, "h3": 2}

def sections(fn):
    lines = io.open(os.path.join(BASE, fn), encoding="utf-8").read().split("\n")
    marks = []
    for i, l in enumerate(lines):
        m = HEAD.match(l)
        if m:
            marks.append((i, m.group(2), m.group(4)))
    out = []
    for k, (i, lvl, title) in enumerate(marks):
        end = marks[k+1][0] if k+1 < len(marks) else len(lines)
        out.append({"level": lvl, "title": title, "head_line": lines[i],
                    "body": lines[i+1:end]})
    return out

SPECIAL = {"4.12.5": "8.9", "4.12.6": "8.10"}
def map_num(num):
    if num in SPECIAL:
        return SPECIAL[num]
    parts = num.split(".")
    head = parts[0]
    tail = "." + ".".join(parts[1:]) if len(parts) > 1 else ""
    if head == "4":
        minor = parts[1] if len(parts) > 1 else ""
        rest = "." + ".".join(parts[2:]) if len(parts) > 2 else ""
        m = {"1": "11.1", "2": "11.2", "3": "16", "4": "11.5", "5": "11.6",
             "6": "8", "7": "11.15", "8": "11.15", "9": "11.8", "10": "11.9",
             "11": "11.10", "12": "8", "13": "11.11"}
        if minor == "2":
            tail3 = "." + ".".join(parts[3:]) if len(parts) > 3 else ""
            if len(parts) > 2 and parts[2] in ("1", "2", "3"):
                return "11.2." + parts[2] + tail3
            if len(parts) > 2 and parts[2] in ("4", "5", "6"):
                return "11.3." + str(int(parts[2]) - 3) + tail3
            return "11.2" + rest
        if minor == "3" and len(parts) > 2 and parts[2] == "4":
            tail3 = "." + ".".join(parts[3:]) if len(parts) > 3 else ""
            return "11.4" + tail3
        if minor in m:
            return m[minor] + rest
    if head == "5":   return "16" + tail
    if head == "12":  return "11.12" + tail
    if head == "13":  return "17.9" + tail
    if head == "14":  return "11.7" + tail
    if head == "15":  return "11.13" + tail
    if head == "16":  return "11.14" + tail
    return None

REF = re.compile(r'(?<![vV\d.])(\d{1,2}\.\d{1,2}(?:\.\d+)*(?:[a-z])?)(?![\d.])')
CHAP = re.compile(r'第\s*(\d{1,2})\s*章')
CHMAP = {"4": "11", "5": "16", "12": "11.12", "13": "17.9",
         "14": "11.7", "15": "11.13", "16": "11.14"}
# 立项书的附录在项目启动书里的落点（附录 A/B 已搬进启动书，其余留在立项书）
APMAP = {"A": "13.8", "B": "12.10", "C": "立项书附录 A", "D": "立项书附录 B",
         "E": "立项书附录 C", "F": "立项书第 4 章", "G": "立项书附录 D",
         "H": "立项书附录 F", "I": "立项书附录 E"}
AP_RE = re.compile(r'附录\s*([A-I])((?:\.\d+)*)')

# 旧 4.4.x 的细分引用在新结构（11.5 模型层 / 17.9 待定区域）里没有一一对应，
# 这里给出它们现在的落点。键长的先替换，避免前缀误伤。
FIXNUM = {
    "11.5.9.10.4": "11.5.6", "11.5.9.10": "11.5.6", "11.5.9.5": "11.5.6",
    "11.5.9.2": "11.5.6", "11.5.9": "11.5.6",
    "11.5.4.1": "11.5.4", "11.5.10": "17.9",
    "17.9.4.1": "17.9.4", "17.9.2.1": "17.9.2", "17.9.2.2": "17.9.2",
    "17.9.2.3": "17.9.2", "17.9.3.1": "17.9.3",
}


def rewrite(text):
    text = REF.sub(lambda m: (map_num(m.group(1)) or m.group(0)), text)
    text = CHAP.sub(lambda m: ("第 %s 章" % CHMAP[m.group(1)]) if m.group(1) in CHMAP else m.group(0), text)
    text = AP_RE.sub(
        lambda m: (APMAP.get(m.group(1), "附录 " + m.group(1)) + m.group(2)), text)
    for a, b in FIXNUM.items():
        text = re.sub(r'(?<![\d.])' + re.escape(a) + r'(?![\d.])', b, text)
    return text

def rw_lines(lines):
    out = []
    for l in lines:
        l = re.sub(r'"([^"\n]*)"', lambda m: '"' + rewrite(m.group(1)) + '"', l)
        l = re.sub(r"'([^'\n]*)'", lambda m: "'" + rewrite(m.group(1)) + "'", l)
        out.append(l)
    return out

NUMTITLE = re.compile(r'^(\d+(?:\.\d+)*(?:[a-z])?)\s+(.*)$')
TITLE_OVERRIDE = {
    "附录 B  配置与数据格式": "12.10  配置与数据格式",
    "B.1  config.toml": "12.10.1  config.toml",
    "B.2  用户状态文件": "12.10.2  用户状态文件",
    "B.3  资讯池条目": "12.10.3  资讯池条目",
    "B.4  记忆条目类型与主动消息资格": "12.10.4  记忆条目类型与主动消息资格",
    "附录 A  接口契约": "13.8  接口契约",
    "A.1  核心数据结构": "13.8.1  核心数据结构",
    "A.2  记忆层": "13.8.2  记忆层",
    "A.3  模型层": "13.8.3  模型层",
    "A.4  调解模块": "13.8.4  调解模块",
    "A.5  主动消息模块": "13.8.5  主动消息模块",
    "A.8  中枢 API 契约": "13.8.6  中枢 API 契约",
    "A.7  自研内核的协议形状": "13.8.7  自研内核的协议形状",
    "A.6  编排层与事件": "13.8.8  编排层与事件",
}


def retitle(head_line, level_map, force=None, src=None):
    m = HEAD.match(head_line)
    old = m.group(4)
    if old in TITLE_OVERRIDE:
        title = TITLE_OVERRIDE[old]
        return '%sb.%s("%s")' % (m.group(1), level_map[m.group(2)], title)
    if src == "charter_s7.py":
        sm = re.match(r'^(\d+)\s+(.*)$', old)
        if sm:
            if sm.group(1) == "13":
                title = sm.group(2)
            else:
                title = "17.9.%s  %s" % (sm.group(1), sm.group(2))
            return '%sb.%s("%s")' % (m.group(1), level_map[m.group(2)], title)
    mm = NUMTITLE.match(old)
    if mm:
        title = "%s  %s" % (map_num(mm.group(1)) or mm.group(1), mm.group(2))
    else:
        title = old
    if force:
        title = force
    return '%sb.%s("%s")' % (m.group(1), level_map[m.group(2)],
                             title.replace('"', '\\"'))

def pick(fn, prefixes):
    secs = sections(fn)
    out, i = [], 0
    while i < len(secs):
        s = secs[i]
        if (not prefixes) or any(s["title"].startswith(p) for p in prefixes):
            lvl = ORDER.get(s["level"], 3)
            out.append(s)
            j = i + 1
            while j < len(secs) and ORDER.get(secs[j]["level"], 3) > lvl:
                out.append(secs[j]); j += 1
            i = j
        else:
            i += 1
    return out

PLAN = [
    ("gen_8_1",   "charter_s3.py",  ["4.12.1 "], {"h2":"h3","h3":"h3"}, None),
    ("gen_8_2",   "charter_s3.py",  ["4.12.2 "], {"h2":"h3","h3":"h3"}, None),
    ("gen_8_3",   "charter_s3.py",  ["4.12.3 "], {"h2":"h3","h3":"h3"}, None),
    ("gen_8_4",   "charter_s3.py",  ["4.12.4 "], {"h2":"h3","h3":"h3"}, None),
    ("gen_8_9",   "charter_s3.py",  ["4.12.5 "], {"h2":"h3","h3":"h3"}, None),
    ("gen_8_10",  "charter_s3.py",  ["4.12.6 "], {"h2":"h3","h3":"h3"}, None),
    ("gen_16_9",  "charter_s7.py",  [],         {"h1":"h4","h2":"h4","h3":"h4"}, None),
    ("gen_10_1",  "src_charter_s2.py",  ["4.1 "],   {"h2":"h3","h3":"h4"}, None),
    ("gen_10_2",  "src_charter_s2.py",  ["4.2.1 ", "4.2.2 ", "4.2.3 "], {"h2":"h3","h3":"h3"}, None),
    ("gen_10_3",  "src_charter_s2.py",  ["4.2.4 ", "4.2.5 ", "4.2.6 "], {"h2":"h3","h3":"h4"}, None),
    ("gen_10_4",  "src_charter_s2.py",  ["4.3.4 "], {"h2":"h3","h3":"h4"}, None),
    ("gen_10_6",  "charter_s3.py",  ["4.5 "],   {"h2":"h3","h3":"h4"}, None),
    ("gen_10_7",  "charter_s8.py",  [],         {"h1":"h3","h2":"h4","h3":"h4"}, None),
    ("gen_10_8",  "charter_s3.py",  ["4.9 "],   {"h2":"h3","h3":"h4"}, None),
    ("gen_10_9",  "charter_s3.py",  ["4.10 "],  {"h2":"h3","h3":"h4"}, None),
    ("gen_10_10", "charter_s3.py",  ["4.11 "],  {"h2":"h3","h3":"h4"}, None),
    ("gen_10_11", "charter_s4c.py", ["4.13 "],  {"h2":"h3","h3":"h4"}, None),
    ("gen_10_12", "charter_s6.py",  [],         {"h1":"h3","h2":"h4","h3":"h4"}, None),
    ("gen_10_13", "charter_s9.py",  [],         {"h1":"h3","h2":"h4","h3":"h4"}, None),
    ("gen_10_14", "charter_s10.py", [],         {"h1":"h3","h2":"h4","h3":"h4"}, None),
    ("gen_11",    "src_charter_s5.py",  ["附录 B"],  {"h1":"h3","h2":"h4","h3":"h4"}, None),
    ("gen_12",    "src_charter_s5.py",  ["附录 A"],  {"h1":"h3","h2":"h4","h3":"h4"}, None),
    ("gen_15",    "charter_s4a.py", [],         {"h1":"h2","h2":"h3","h3":"h4"}, "16  工程实践与质量保障"),
    ("gen_15b",   "charter_s4b.py", [],         {"h1":"h2","h2":"h3","h3":"h4"}, None),
]
buf = ['# -*- coding: utf-8 -*-',
       '"""项目启动书 · 技术章节 —— 由本文件生成，不要手改。',
       '',
       '把立项书里的技术实现章节搬到本文件，并重写标题编号与正文交叉引用。',
       '**手工改这里会被覆盖**——要改内容请改立项书对应章节后重新生成。',
       '"""', '', 'from __future__ import annotations', '',
       'from charter_lib import *',
       'from docx.shared import Pt, Cm, RGBColor',
       'from docx.enum.text import WD_ALIGN_PARAGRAPH',
       '']
for fn_name, src, prefixes, level_map, force in PLAN:
    picked = pick(src, prefixes)
    lines_out = []
    for idx, s in enumerate(picked):
        lines_out.append(retitle(s["head_line"], level_map,
                                 force if idx == 0 else None, src))
        lines_out.extend(rw_lines(s["body"]))
    buf += ["", "", "def %s(b) -> None:" % fn_name,
            '    """%s"""' % (picked[0]["title"] if picked else "")]
    buf += lines_out
io.open(OUT, "w", encoding="utf-8", newline="\n").write("\n".join(buf))
print("generated", os.path.getsize(OUT), "bytes")