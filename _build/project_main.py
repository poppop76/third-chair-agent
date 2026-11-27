# -*- coding: utf-8 -*-
"""项目启动书装配脚本（v2.0）。

    cd _build
    python project_main.py

产出：../第三把椅子-项目启动书-v2.1.docx
"""

from __future__ import annotations

import os
import sys

HERE = os.getcwd()
sys.path.insert(0, HERE)

from charter_lib import Builder

import project_p1
import project_p2
import project_p3_ui
import project_p3
import project_p4
import project_p5
import project_p6

OUT = os.environ.get("TC_OUT") or os.path.join(
    os.path.dirname(HERE), "第三把椅子-项目启动书-v2.1.docx")


def main() -> None:
    b = Builder()

    sec = b.doc.sections[0]
    sec.different_first_page_header_footer = True
    b.header_footer("第三把椅子 · 项目启动书 v2.1",
                    footer_text="第三把椅子 · 项目启动书 v2.1（待评审）")

    project_p1.build(b)   # 1-6 章：概述 / 范围 / 角色 / 里程碑 / 验收 / 风险
    project_p2.build(b)   # 7-9 章：功能清单 / 业务流程 / 系统架构
    project_p3_ui.build(b)  # 10 章：界面设计（移动端）
    project_p3.build(b)   # 11 章：技术方案与实现
    project_p4.build(b)   # 11-12 章：数据格式 / 接口契约
    project_p5.build(b)   # 13-14 章：隐私安全 / 部署分发
    project_p6.build(b)   # 15-16 章：工程实践 / 待定区域

    cp = b.doc.core_properties
    cp.title = "第三把椅子 项目启动书"
    cp.subject = "关系辅助型 AI 伴侣 · 功能、技术与实现说明"
    cp.author = "项目发起人"
    cp.comments = (
        "版本 v2.1 / 2026-11-27 / 状态：待评审 / "
        "新增第 10 章「界面设计（移动端）」；改成标准项目启动书结构：概述 / 范围 / 角色 / 里程碑 / 验收 / 风险 / "
        "功能 / 流程 / 架构 / 技术 / 数据 / 接口 / 隐私 / 部署 / 工程 / 待定。"
    )

    b.save(OUT)
    print("SAVED:", OUT)


if __name__ == "__main__":
    main()