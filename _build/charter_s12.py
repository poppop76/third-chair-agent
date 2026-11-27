# -*- coding: utf-8 -*-
"""立项书 · 附录 F：工程问题清单（研发过程记录）。

这份清单记录的是**研发过程中踩过的坑与解法**——
它属于过程资产，不属于产品方案，所以放在立项书附录，不进项目启动书正文。
"""

from __future__ import annotations

import project_gen


def build(b) -> None:
    project_gen.gen_e_1(b)
    project_gen.gen_e_2(b)
