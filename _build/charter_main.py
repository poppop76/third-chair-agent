# -*- coding: utf-8 -*-
"""立项书装配脚本（v5.0 · 精简版）。

    前置 + 第 1-3 章    charter_s1 / charter_s2
    第 4 章 拍板理由     charter_s11 / charter_s11b
    第 5-10 章          charter_s4
    附录 A-F            charter_s5

技术实现内容已全部移入《项目启动书》；本章只保留决策与理由。
"""

from __future__ import annotations

import os
import sys

HERE = os.getcwd()
sys.path.insert(0, HERE)

from charter_lib import Builder

import charter_s1
import charter_s2
import charter_s4
import charter_s5
import charter_s11
import charter_s12
import charter_s11b

OUT = os.path.join(os.path.dirname(HERE), "第三把椅子-项目立项书-v6.0.docx")


def main() -> None:
    b = Builder()

    sec = b.doc.sections[0]
    sec.different_first_page_header_footer = True
    b.header_footer("第三把椅子 · 项目立项书 v6.0",
                    footer_text="第三把椅子 · 立项书 v6.0（待评审）")

    charter_s1.build(b)    # 前置 + 第 1-2 章
    charter_s2.build(b)    # 第 3 章
    charter_s11.build(b)   # 第 4 章：拍板台账
    charter_s11b.build(b)  # 第 4 章：四条关键决策的展开
    charter_s4.build(b)    # 第 5-10 章
    charter_s5.build(b)    # 附录 A-E, G
    charter_s12.build(b)   # 附录 F：工程问题清单（研发过程记录）

    cp = b.doc.core_properties
    cp.title = "第三把椅子 项目立项书"
    cp.subject = "关系辅助型 AI 伴侣 · 立项与验证决策文档"
    cp.author = "项目发起人"
    cp.comments = (
        "版本 v6.0 / 2026-11-27 / 状态：待评审 / "
        "精简：删重复章节与重复变更记录；技术实现内容移入《项目启动书》；"
        "附录 F 拍板台账提升为第 4 章，并补四条关键决策的展开。"
    )

    b.save(OUT)
    print("SAVED:", OUT)


if __name__ == "__main__":
    main()