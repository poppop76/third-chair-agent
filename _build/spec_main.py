# -*- coding: utf-8 -*-
"""技术规格装配脚本（v0.1）。

    cd _build
    python spec_main.py
"""

from __future__ import annotations

import os
import sys

HERE = os.getcwd()
sys.path.insert(0, HERE)

from charter_lib import Builder

import spec_p1

OUT = os.environ.get("TC_OUT") or os.path.join(
    os.path.dirname(HERE), "第三把椅子-技术规格-v0.1.docx")


def main() -> None:
    b = Builder()
    sec = b.doc.sections[0]
    sec.different_first_page_header_footer = True
    b.header_footer("第三把椅子 · 技术规格 v0.1",
                    footer_text="第三把椅子 · 技术规格 v0.1")
    spec_p1.build(b)
    cp = b.doc.core_properties
    cp.title = "第三把椅子 技术规格"
    cp.subject = "模块实现说明 / 字段明细 / 研发过程记录"
    cp.author = "项目发起人"
    cp.comments = "版本 v0.1 / 2026-11-27 · 《项目启动书》的技术附件"
    b.save(OUT)
    print("SAVED:", OUT)


if __name__ == "__main__":
    main()
