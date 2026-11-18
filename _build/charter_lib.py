# -*- coding: utf-8 -*-


"""第三把椅子 项目立项书 —— Word 文档生成器"""


import os, sys


from docx import Document


from docx.shared import Pt, Cm, RGBColor, Emu


from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_BREAK


from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL


from docx.enum.section import WD_SECTION


from docx.oxml.ns import qn


from docx.oxml import OxmlElement



OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),


                   "第三把椅子-项目立项书-v1.0.docx")



CN   = "微软雅黑"


MONO = "Consolas"



INK     = RGBColor(0x1A, 0x1A, 0x1A)


PRIMARY = RGBColor(0x2C, 0x4A, 0x6E)


MUTED   = RGBColor(0x6B, 0x72, 0x80)


WARN    = RGBColor(0xA8, 0x5A, 0x44)


GREEN   = RGBColor(0x2F, 0x6B, 0x54)



F_HEAD  = "EDF1F6"


F_ALT   = "F8FAFC"


F_CALL  = "F2F6FA"


F_WARN  = "FBF2EE"


F_CODE  = "F5F6F7"


B_LINE  = "D5DCE4"


B_SOFT  = "E4E9EF"



TW = 567.0   # 1 cm -> twips



# ---------- low level helpers ----------


def _rpr(run):


    return run._element.get_or_add_rPr()



def font(run, name=CN, size=None, bold=None, color=None, italic=None):


    run.font.name = name


    rpr = _rpr(run)


    rf = rpr.find(qn('w:rFonts'))


    if rf is None:


        rf = OxmlElement('w:rFonts'); rpr.append(rf)


    for a in ('w:ascii', 'w:hAnsi', 'w:eastAsia', 'w:cs'):


        rf.set(qn(a), name)


    if size is not None:


        run.font.size = Pt(size)


    if bold is not None:


        run.font.bold = bold


    if italic is not None:


        run.font.italic = italic


    if color is not None:


        run.font.color.rgb = color


    return run



def add_rich(p, text, size=10.5, color=INK, name=CN):


    """把 **强调** 标记渲染成真正的加粗。"""


    for i, seg in enumerate(str(text).split('**')):


        if seg:


            font(p.add_run(seg), name, size, bold=(i % 2 == 1), color=color)


    return p



def para_fmt(p, before=0, after=6, line=1.4, align=None, indent=0, keep=False):


    pf = p.paragraph_format


    pf.space_before = Pt(before)


    pf.space_after = Pt(after)


    pf.line_spacing = line


    if align is not None:


        p.alignment = align


    if indent:


        pf.left_indent = Cm(indent)


    if keep:


        pf.keep_with_next = True


    return p



def bottom_rule(p, color=B_LINE, sz=6, space=4):


    pPr = p._p.get_or_add_pPr()


    pbdr = OxmlElement('w:pBdr')


    b = OxmlElement('w:bottom')


    b.set(qn('w:val'), 'single'); b.set(qn('w:sz'), str(sz))


    b.set(qn('w:space'), str(space)); b.set(qn('w:color'), color)


    pbdr.append(b); pPr.append(pbdr)



def shade(cell, hexc):


    if not isinstance(hexc, str):


        hexc = str(hexc)


    tcPr = cell._tc.get_or_add_tcPr()


    shd = OxmlElement('w:shd')


    shd.set(qn('w:val'), 'clear'); shd.set(qn('w:color'), 'auto')


    shd.set(qn('w:fill'), hexc)


    tcPr.append(shd)



def cell_margins(table, top=60, bottom=60, left=100, right=100):


    tblPr = table._tbl.tblPr


    old = tblPr.find(qn('w:tblCellMar'))


    if old is not None:


        tblPr.remove(old)


    mar = OxmlElement('w:tblCellMar')


    for tag, val in (('w:top', top), ('w:left', left), ('w:bottom', bottom), ('w:right', right)):


        e = OxmlElement(tag); e.set(qn('w:w'), str(val)); e.set(qn('w:type'), 'dxa')


        mar.append(e)


    tblPr.insert_element_before(mar, 'w:tblLook', 'w:tblCaption', 'w:tblDescription')



def table_borders(table, color=B_LINE, sz=4, insideH=True, insideV=True):


    tblPr = table._tbl.tblPr


    old = tblPr.find(qn('w:tblBorders'))


    if old is not None:


        tblPr.remove(old)


    b = OxmlElement('w:tblBorders')


    names = ['w:top', 'w:left', 'w:bottom', 'w:right']


    if insideH: names.append('w:insideH')


    if insideV: names.append('w:insideV')


    for n in names:


        e = OxmlElement(n)


        e.set(qn('w:val'), 'single'); e.set(qn('w:sz'), str(sz))


        e.set(qn('w:space'), '0'); e.set(qn('w:color'), color)


        b.append(e)


    tblPr.insert_element_before(b, 'w:shd', 'w:tblLayout', 'w:tblCellMar',


                                'w:tblLook', 'w:tblCaption', 'w:tblDescription')



def set_grid(table, widths):


    """固定表格布局：写入 tblW 与 tblGrid，Word 才会严格遵守列宽。"""


    tbl = table._tbl


    tblPr = tbl.tblPr


    total = int(round(sum(widths) * TW))


    old = tblPr.find(qn('w:tblW'))


    if old is not None:


        tblPr.remove(old)


    tw = OxmlElement('w:tblW')


    tw.set(qn('w:w'), str(total)); tw.set(qn('w:type'), 'dxa')


    tblPr.insert_element_before(tw, 'w:jc', 'w:tblCellSpacing', 'w:tblInd',


                                'w:tblBorders', 'w:shd', 'w:tblLayout', 'w:tblCellMar',


                                'w:tblLook', 'w:tblCaption', 'w:tblDescription')


    old_grid = tbl.find(qn('w:tblGrid'))


    if old_grid is not None:


        tbl.remove(old_grid)


    grid = OxmlElement('w:tblGrid')


    for w in widths:


        gc = OxmlElement('w:gridCol'); gc.set(qn('w:w'), str(int(round(w * TW))))


        grid.append(gc)


    tbl.insert(list(tbl).index(tblPr) + 1, grid)


    table.autofit = False


    return table



def keep_together(table):


    """强制整张表不跨页：除最后一行外，所有段落设置 keep_with_next。"""


    rows = table.rows


    for r in rows[:-1]:


        for c in r.cells:


            for p in c.paragraphs:


                p.paragraph_format.keep_with_next = True


    return table



def repeat_header(row):


    trPr = row._tr.get_or_add_trPr()


    e = OxmlElement('w:tblHeader'); e.set(qn('w:val'), 'true')


    trPr.append(e)



def no_split(row):


    trPr = row._tr.get_or_add_trPr()


    e = OxmlElement('w:cantSplit'); e.set(qn('w:val'), 'true')


    trPr.append(e)



def field(paragraph, code, placeholder=""):


    r1 = paragraph.add_run(); f1 = OxmlElement('w:fldChar')


    f1.set(qn('w:fldCharType'), 'begin'); r1._r.append(f1)


    r2 = paragraph.add_run(); it = OxmlElement('w:instrText')


    it.set(qn('xml:space'), 'preserve'); it.text = code; r2._r.append(it)


    r3 = paragraph.add_run(); f3 = OxmlElement('w:fldChar')


    f3.set(qn('w:fldCharType'), 'separate'); r3._r.append(f3)


    r4 = paragraph.add_run(placeholder); font(r4, CN, 9, color=MUTED)


    r5 = paragraph.add_run(); f5 = OxmlElement('w:fldChar')


    f5.set(qn('w:fldCharType'), 'end'); r5._r.append(f5)



# ---------- document level helpers ----------


class Builder:


    def __init__(self):


        self.doc = Document()


        self._setup_styles()


        self._setup_page()



    def _setup_styles(self):


        d = self.doc


        n = d.styles['Normal']


        n.font.name = CN; n.font.size = Pt(10.5); n.font.color.rgb = INK


        rf = n.element.rPr.rFonts


        for a in ('w:ascii', 'w:hAnsi', 'w:eastAsia', 'w:cs'):


            rf.set(qn(a), CN)


        n.paragraph_format.line_spacing = 1.4


        n.paragraph_format.space_after = Pt(5)


        for name, size, color, before, after in (


                ('Heading 1', 16, PRIMARY, 18, 8),


                ('Heading 2', 13, PRIMARY, 13, 5),


                ('Heading 3', 11.5, RGBColor(0x33,0x33,0x33), 9, 4)):


            st = d.styles[name]


            st.font.name = CN; st.font.size = Pt(size); st.font.bold = True


            st.font.color.rgb = color


            rpr = st.element.get_or_add_rPr()


            rf = rpr.find(qn('w:rFonts'))


            if rf is None:


                rf = OxmlElement('w:rFonts'); rpr.append(rf)


            for a in ('w:ascii', 'w:hAnsi', 'w:eastAsia', 'w:cs'):


                rf.set(qn(a), CN)


            st.paragraph_format.space_before = Pt(before)


            st.paragraph_format.space_after = Pt(after)


            st.paragraph_format.keep_with_next = True


            st.paragraph_format.line_spacing = 1.25



    def _setup_page(self):


        s = self.doc.sections[0]


        s.page_width = Cm(21.0); s.page_height = Cm(29.7)


        s.left_margin = Cm(2.4); s.right_margin = Cm(2.4)


        s.top_margin = Cm(2.2); s.bottom_margin = Cm(2.0)


        s.header_distance = Cm(1.2); s.footer_distance = Cm(1.1)



    # -- text blocks --


    def h1(self, t):


        p = self.doc.add_heading(t, 1)


        bottom_rule(p, B_SOFT, 6, 6)


        return p



    def h2(self, t):


        return self.doc.add_heading(t, 2)



    def h3(self, t):


        return self.doc.add_heading(t, 3)



    def label(self, t):


        """用于不进入目录的标题（目录本身）"""


        p = self.doc.add_paragraph()


        para_fmt(p, before=13, after=5, line=1.25, keep=True)


        font(p.add_run(t), CN, 13, bold=True, color=PRIMARY)


        return p



    def body(self, t, indent=0, after=5, size=10.5, color=INK, align=None):


        p = self.doc.add_paragraph()


        para_fmt(p, after=after, indent=indent, align=align)


        add_rich(p, t, size, color)


        return p



    def lead(self, t):


        p = self.doc.add_paragraph()


        para_fmt(p, after=9, line=1.55)


        add_rich(p, t, 11, RGBColor(0x33,0x3A,0x44))


        return p



    def bullet(self, t, level=0, bold_head=None):


        p = self.doc.add_paragraph()


        pf = p.paragraph_format


        pf.left_indent = Cm(0.75 + 0.6 * level)


        pf.first_line_indent = Cm(-0.45)


        pf.space_after = Pt(3); pf.line_spacing = 1.38


        mark = "• " if level == 0 else "– "


        font(p.add_run(mark), CN, 10.5, color=PRIMARY if level == 0 else MUTED)


        if bold_head:


            font(p.add_run(bold_head), CN, 10.5, bold=True, color=PRIMARY)


        add_rich(p, t, 10.5)


        return p



    def numbered(self, idx, t, bold_head=None):


        p = self.doc.add_paragraph()


        pf = p.paragraph_format


        pf.left_indent = Cm(0.95); pf.first_line_indent = Cm(-0.95)


        pf.space_after = Pt(4); pf.line_spacing = 1.38


        font(p.add_run(f"{idx}  "), CN, 10.5, bold=True, color=PRIMARY)


        if bold_head:


            font(p.add_run(bold_head), CN, 10.5, bold=True)


        add_rich(p, t, 10.5)


        return p



    def note(self, label, text, kind="info"):


        fill = {"info": F_CALL, "warn": F_WARN}[kind]


        t = self.doc.add_table(rows=1, cols=1)


        t.alignment = WD_TABLE_ALIGNMENT.CENTER


        c = t.cell(0, 0); c.width = Cm(16.2)


        shade(c, fill)


        table_borders(t, B_SOFT if kind == "info" else "E7D3C8", 4, False, False)


        cell_margins(t, 100, 100, 160, 160)


        set_grid(t, [16.2])


        no_split(t.rows[0])


        p = c.paragraphs[0]


        para_fmt(p, after=0, line=1.42)


        font(p.add_run(label + "  "), CN, 10, bold=True,


             color=PRIMARY if kind == "info" else WARN)


        add_rich(p, text, 10, RGBColor(0x33,0x3A,0x44))


        self.spacer(4)


        return t



    def spacer(self, pts=6):


        p = self.doc.add_paragraph()


        para_fmt(p, after=0, line=1.0)


        p.add_run("").font.size = Pt(pts)


        return p



    def code(self, lines, caption=None):


        if caption:


            p = self.doc.add_paragraph()


            para_fmt(p, before=4, after=3, keep=True)


            font(p.add_run(caption), CN, 9, bold=True, color=MUTED)


        t = self.doc.add_table(rows=1, cols=1)


        c = t.cell(0, 0); c.width = Cm(16.2)


        shade(c, F_CODE)


        table_borders(t, "E6E8EB", 4, False, False)


        cell_margins(t, 120, 120, 160, 160)


        set_grid(t, [16.2])


        no_split(t.rows[0])


        c.paragraphs[0]._p.getparent().remove(c.paragraphs[0]._p)


        for i, ln in enumerate(lines):


            p = c.add_paragraph()


            para_fmt(p, after=0, line=1.18)


            font(p.add_run(ln if ln else " "), MONO, 8.0,


                 color=RGBColor(0x24, 0x29, 0x2E))


        self.spacer(6)


        return t



    def table(self, headers, rows, widths, size=9, head_fill=F_HEAD,


              zebra=True, align_center=None, caption=None):


        if caption:


            p = self.doc.add_paragraph()


            para_fmt(p, before=6, after=3, keep=True)


            font(p.add_run(caption), CN, 9, bold=True, color=MUTED)


        t = self.doc.add_table(rows=1, cols=len(headers))


        t.alignment = WD_TABLE_ALIGNMENT.CENTER


        table_borders(t)


        cell_margins(t)


        align_center = align_center or []


        hdr = t.rows[0]


        for i, h in enumerate(headers):


            c = hdr.cells[i]; c.width = Cm(widths[i])


            shade(c, head_fill)


            c.vertical_alignment = WD_ALIGN_VERTICAL.CENTER


            p = c.paragraphs[0]


            para_fmt(p, before=1, after=1, line=1.22,


                     align=WD_ALIGN_PARAGRAPH.CENTER if i in align_center else None)


            font(p.add_run(h), CN, size, bold=True, color=PRIMARY)


        repeat_header(hdr)


        for ri, row in enumerate(rows):


            r = t.add_row(); no_split(r)


            for i, val in enumerate(row):


                c = r.cells[i]; c.width = Cm(widths[i])


                c.vertical_alignment = WD_ALIGN_VERTICAL.CENTER


                if zebra and ri % 2 == 1:


                    shade(c, F_ALT)


                lines = str(val).split("\n")


                for li, ln in enumerate(lines):


                    p = c.paragraphs[0] if li == 0 else c.add_paragraph()


                    para_fmt(p, before=1, after=1, line=1.28,


                             align=WD_ALIGN_PARAGRAPH.CENTER if i in align_center else None)


                    txt = ln


                    col = INK


                    if txt.startswith("!"):


                        txt = txt[1:]; col = WARN


                    elif txt.startswith("~"):


                        txt = txt[1:]; col = GREEN


                    # 整格加粗：`**整格**`


                    if (len(txt) > 4 and txt.startswith("**")


                            and txt.endswith("**")


                            and txt.count("**") == 2):


                        font(p.add_run(txt[2:-2]), CN, size, bold=True, color=col)


                    # 行内强调：`**词**词**词**`（星号个数为偶数才解析）


                    elif txt.count("**") >= 2 and txt.count("**") % 2 == 0:


                        for i, seg in enumerate(txt.split("**")):


                            if seg:


                                font(p.add_run(seg), CN, size,


                                     bold=(i % 2 == 1), color=col)


                    else:


                        font(p.add_run(txt), CN, size, color=col)


        set_grid(t, widths)


        self.spacer(7)


        return t



    def flow(self, steps, width=16.2):


        t = self.doc.add_table(rows=len(steps), cols=2)


        t.alignment = WD_TABLE_ALIGNMENT.CENTER


        table_borders(t, B_SOFT, 4, True, True)


        cell_margins(t, 80, 80, 120, 120)


        for i, (title, detail) in enumerate(steps):


            r = t.rows[i]; no_split(r)


            c0 = r.cells[0]; c0.width = Cm(4.4)


            c1 = r.cells[1]; c1.width = Cm(width - 4.4)


            shade(c0, PRIMARY if i % 2 == 0 else RGBColor(0x3D,0x5C,0x80))


            shade(c1, F_ALT if i % 2 else "FFFFFF")


            p = c0.paragraphs[0]


            para_fmt(p, before=1, after=1, line=1.22, align=WD_ALIGN_PARAGRAPH.CENTER)


            font(p.add_run(title), CN, 9.5, bold=True, color=RGBColor(0xFF,0xFF,0xFF))


            p2 = c1.paragraphs[0]


            para_fmt(p2, before=1, after=1, line=1.32)


            font(p2.add_run(detail), CN, 9.5)


        set_grid(t, [4.4, width - 4.4])


        self.spacer(7)


        return t



    def checklist(self, items, label=""):


        if label:


            p = self.doc.add_paragraph()


            para_fmt(p, before=6, after=4, line=1.35, keep=True)


            font(p.add_run(label), CN, 9.5, bold=True, color=MUTED)


        t = self.doc.add_table(rows=len(items), cols=2)


        t.alignment = WD_TABLE_ALIGNMENT.CENTER


        table_borders(t, B_LINE, 4, True, True)


        cell_margins(t, 70, 70, 60, 120)


        for i, it in enumerate(items):


            r = t.rows[i]; no_split(r)


            c0 = r.cells[0]; c0.width = Cm(1.1)


            c1 = r.cells[1]; c1.width = Cm(15.1)


            shade(c0, F_HEAD)


            p = c0.paragraphs[0]


            para_fmt(p, before=1, after=1, line=1.2, align=WD_ALIGN_PARAGRAPH.CENTER)


            font(p.add_run("□"), CN, 12, color=PRIMARY)


            p2 = c1.paragraphs[0]


            para_fmt(p2, before=1, after=1, line=1.32)


            font(p2.add_run(it), CN, 10)


        set_grid(t, [1.1, 15.1])


        self.spacer(7)


        return t



    def pagebreak(self):


        p = self.doc.add_paragraph()


        para_fmt(p, after=0, line=1.0)


        p.add_run().add_break(WD_BREAK.PAGE)


        return p



    def toc(self):


        p = self.doc.add_paragraph()


        para_fmt(p, after=6, line=1.25)


        field(p, ' TOC \\o "1-2" \\h \\z \\u ', "（在 Word 中按 Ctrl+A 后按 F9 可刷新目录）")


        return p



    def header_footer(self, header_text):


        s = self.doc.sections[0]


        h = s.header


        hp = h.paragraphs[0]


        para_fmt(hp, after=0, line=1.0, align=WD_ALIGN_PARAGRAPH.RIGHT)


        font(hp.add_run(header_text), CN, 8.5, color=MUTED)


        bottom_rule(hp, B_SOFT, 4, 2)


        f = s.footer


        ft = f.add_table(rows=1, cols=2, width=Cm(16.2))


        table_borders(ft, "FFFFFF", 0, False, False)


        cell_margins(ft, 0, 0, 0, 0)


        c0 = ft.cell(0, 0); c0.width = Cm(11.4)


        c1 = ft.cell(0, 1); c1.width = Cm(4.8)


        p0 = c0.paragraphs[0]


        para_fmt(p0, after=0, line=1.0)


        font(p0.add_run("第三把椅子 · 立项书 v4.1（待评审）"), CN, 8, color=MUTED)


        p1 = c1.paragraphs[0]


        para_fmt(p1, after=0, line=1.0, align=WD_ALIGN_PARAGRAPH.RIGHT)


        font(p1.add_run("第 "), CN, 8, color=MUTED)


        field(p1, " PAGE ", "1")


        font(p1.add_run(" / "), CN, 8, color=MUTED)


        field(p1, " NUMPAGES ", "1")


        font(p1.add_run(" 页"), CN, 8, color=MUTED)


        set_grid(ft, [11.4, 4.8])


        fp = f.paragraphs[0]


        fp._p.getparent().remove(fp._p)



    def save(self, path):


        self.doc.save(path)


        return path


