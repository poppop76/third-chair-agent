# -*- coding: utf-8 -*-
"""把目录里的 HYPERLINK 域换成真正的 <w:hyperlink w:anchor> 元素。

为什么要换：
    Word 自己生成的目录项是「HYPERLINK 域」——在 Word 里能点，
    但 WPS / Pages / Google Docs / 各类预览器只认 <w:hyperlink> 元素，
    遇到域就不认，于是点了没反应。
    换成元素后，所有阅读器都跳得动，而且页码域仍保留（改文档时页码会自动更新）。

用法（在 Word 导出 PDF 之后跑，Word 已经把页码算好并写进文档了）：
    python fix_toc_links.py <某个.docx>
"""

from __future__ import annotations

import os
import shutil
import sys
import zipfile

from lxml import etree

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def q(tag: str) -> str:
    return "{%s}%s" % (W, tag)


FLD = q("fldChar")
INSTR = q("instrText")
TYPE = q("fldCharType")
R = q("r")
HYP = q("hyperlink")
ANCHOR = q("anchor")
HISTORY = q("history")


def convert_paragraph(p) -> int:
    """把一个段落里的 HYPERLINK 域换成 w:hyperlink 元素，返回转换个数。"""
    changed = 0
    while True:
        children = list(p)
        # 找出所有域的 begin/separate/end 位置
        stack = []          # 域栈：每项 [begin_idx, instr_idx, separate_idx]
        target = None
        for i, el in enumerate(children):
            if el.tag != R:
                continue
            fc = el.find(FLD)
            if fc is not None:
                t = fc.get(TYPE)
                if t == "begin":
                    stack.append([i, None, None])
                elif t == "separate" and stack:
                    stack[-1][2] = i
                elif t == "end" and stack:
                    stack.pop()
                continue
            it = el.find(INSTR)
            if it is not None and it.text and stack:
                txt = it.text.strip()
                if txt.upper().startswith("HYPERLINK") and " \\l " in txt:
                    stack[-1][1] = i
                    stack[-1].append(txt.split(" \\l ", 1)[1].strip().split()[0])
                    target = stack[-1]
        if not target:
            return changed
        begin_i, instr_i, sep_i = target[0], target[1], target[2]
        anchor = target[3]
        if anchor is None or sep_i is None:
            return changed
        # 找这个域的 end（在 begin 之后、与之配对的那个）
        depth = 0
        end_i = None
        for i in range(begin_i, len(children)):
            el = children[i]
            if el.tag != R:
                continue
            fc = el.find(FLD)
            if fc is not None:
                t = fc.get(TYPE)
                if t == "begin":
                    depth += 1
                elif t == "end":
                    depth -= 1
                    if depth == 0:
                        end_i = i
                        break
        if end_i is None:
            return changed
        link = etree.Element(HYP)
        link.set(ANCHOR, anchor)
        link.set(HISTORY, "1")
        # 把域结果里的 run 搬进 hyperlink
        for el in children[sep_i + 1:end_i]:
            link.append(el)
        drop = {begin_i, instr_i, sep_i, end_i}
        # 重建段落子节点：跳过被删的四个 run，其余原样，再把 link 放到正确位置
        pos = sum(1 for i in range(begin_i) if i not in drop)
        new_children = [el for i, el in enumerate(children) if i not in drop]
        new_children.insert(pos, link)
        for el in list(p):
            p.remove(el)
        for el in new_children:
            p.append(el)
        changed += 1


def process(path: str) -> int:
    tmp = path + ".tmp"
    zin = zipfile.ZipFile(path, "r")
    doc = zin.read("word/document.xml")
    root = etree.fromstring(doc)
    n = 0
    for p in root.iter(q("p")):
        n += convert_paragraph(p)
    new_doc = etree.tostring(root, xml_declaration=True,
                             encoding="UTF-8", standalone=True)
    zout = zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED)
    for item in zin.infolist():
        data = zin.read(item.filename)
        if item.filename == "word/document.xml":
            data = new_doc
        zout.writestr(item, data)
    zout.close()
    zin.close()
    shutil.move(tmp, path)
    return n


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        p = os.path.abspath(arg)
        if not os.path.exists(p):
            print("跳过（不存在）：", p)
            continue
        n = process(p)
        print("%s  目录超链接：%d 处" % (os.path.basename(p), n))