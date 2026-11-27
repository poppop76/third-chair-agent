# -*- coding: utf-8 -*-
"""项目启动书装配脚本（v3.0 · 四层结构）。

    cd _build
    python project_main.py

产出：../第三把椅子-项目启动书-v3.0.docx

四层：
    第一层  为什么要做        project_s0
    第二层  做什么            project_s1
    第三层  怎么做            project_s2
    第四层  怎么管            project_s3
    附录                     project_s4
"""

from __future__ import annotations

import os
import sys

HERE = os.getcwd()
sys.path.insert(0, HERE)

from charter_lib import Builder

import project_s0
import project_s1
import project_s2
import project_s3
import project_s4

OUT = os.environ.get("TC_OUT") or os.path.join(
    os.path.dirname(HERE), "第三把椅子-项目启动书-v3.0.docx")


def main() -> None:
    b = Builder()

    sec = b.doc.sections[0]
    sec.different_first_page_header_footer = True
    b.header_footer("第三把椅子 · 项目启动书 v3.0",
                    footer_text="第三把椅子 · 项目启动书 v3.0（待评审）")

    project_s0.build(b)   # 导读 + 第一层：为什么要做
    project_s1.build(b)   # 第二层：做什么（功能体系 / 业务流程 / 模块说明）
    project_s2.build(b)   # 第三层：怎么做（技术方案）
    project_s3.build(b)   # 第四层：怎么管（项目管理与商务）
    project_s4.build(b)   # 附录 A/C/D

    cp = b.doc.core_properties
    cp.title = "第三把椅子 项目启动书"
    cp.subject = "关系辅助型 AI 伴侣 · 需求、技术方案与项目管理"
    cp.author = "项目发起人"
    cp.comments = (
        "版本 v3.0 / 2026-11-27 / 状态：待评审 / "
        "按四层重写：第一层 为什么要做、第二层 做什么、"
        "第三层 怎么做、第四层 怎么管；"
        "研发过程记录（工程问题清单、终端契约）移入附录。"
    )

    b.save(OUT)
    print("SAVED:", OUT)


if __name__ == "__main__":
    main()