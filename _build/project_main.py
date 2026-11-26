# -*- coding: utf-8 -*-
"""项目书装配脚本。

    cd _build
    python project_main.py

产出：../第三把椅子-项目书-v1.0.docx
"""

from __future__ import annotations

import os
import sys

HERE = os.getcwd()
sys.path.insert(0, HERE)

from charter_lib import Builder

import project_p1
import project_p2
import project_p3
import project_p4

OUT = os.path.join(os.path.dirname(HERE), "第三把椅子-项目书-v1.0.docx")


def main() -> None:
    b = Builder()

    sec = b.doc.sections[0]
    sec.different_first_page_header_footer = True
    b.header_footer("第三把椅子 · 项目书 v1.0",
                 footer_text="第三把椅子 · 项目书 v1.0（待评审）")

    project_p1.build(b)   # 第 0–2 章：这份文档是什么 / 系统全貌 / 功能总表
    project_p2.build(b)   # 第 3 章：核心业务流
    project_p3.build(b)   # 第 4 章：各部分详解
    project_p4.build(b)   # 第 5–11 章：技术 / 数据 / 接口 / 工程 / 部署 / 隐私 / 待定

    cp = b.doc.core_properties
    cp.title = "第三把椅子 项目书"
    cp.subject = "关系辅助型 AI 伴侣 · 功能、技术与实现说明"
    cp.author = "项目发起人"
    cp.comments = (
        "版本 v1.0 / 2026-11-26 / 状态：待评审 / "
        "正文写已确定的功能、业务流程与技术实现；"
        "未确定的内容集中在第 11 章「待定区域」，"
        "每条含问题、已定边界、候选方案、影响模块与最晚决定时间。"
    )

    b.save(OUT)
    print("SAVED:", OUT)


if __name__ == "__main__":
    main()