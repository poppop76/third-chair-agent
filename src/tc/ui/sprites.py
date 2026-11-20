# -*- coding: utf-8 -*-
"""像素图形（纯数据，没有逻辑）。

**为什么单独一个文件**：图形是「长相」，逻辑是「行为」。
把它们分开，换一套长相时**一行代码都不用动行为**。

图形用两行点阵画，再压成**一行**（用半块字符 ▀ ▄）：
    上半块 = 只画上半，下半块 = 只画下半，全块 = 两半都画。

压成一行的理由很实际：动效只占一行，
结束时只要把那一行擦掉就**不留任何残迹**——
不留空行、不留半截图形。终端滚屏历史干干净净。
"""

from __future__ import annotations

# 半块字符：▀ 上半 / ▄ 下半 / █ 全块
_UPPER = "▀"
_LOWER = "▄"
_FULL = "█"


def pack(rows: list[str]) -> str:
    """把两行点阵压成一行。

    rows 必须是**等宽**的两行；不等宽时按较短的那行补空格。
    """
    if not rows:
        return ""
    a = rows[0]
    b = rows[1] if len(rows) > 1 else ""
    width = max(len(a), len(b))
    a = a.ljust(width)
    b = b.ljust(width)
    out = []
    for ca, cb in zip(a, b):
        top = ca != " "
        bottom = cb != " "
        if top and bottom:
            out.append(_FULL)
        elif top:
            out.append(_UPPER)
        elif bottom:
            out.append(_LOWER)
        else:
            out.append(" ")
    return "".join(out)


# ---- 表情（两行点阵） ----

# 注意：每组的两行必须**等宽**，否则压行时会错位。
#
# 宽度 9：
#   上行 = 头顶（一排 ▄）
#   下行 = 脸廓（两端 █） + 眼睛（中间两点 █）
# 压成一行后是：▄▀▀█▀█▀▀▄ —— 两点眼睛，两侧脸廓。

_HEAD = " ▄▄▄▄▄▄▄ "

_FACE_THINK = [
    [_HEAD, "█  █ █  █"],     # 睁眼
    [_HEAD, "█       █"],     # 眨眼
]

_FACE_SEARCH = [
    [_HEAD, "█  █ █  █"],     # 眼睛在中间
    [_HEAD, "█ █   █ █"],     # 眼睛散开（像在扫）
]

_FACE_DONE = [
    [_HEAD, "█  █ █  █"],
]

# 动效尾巴：三个点循环跑
_TRAIL = ["· ·  ", "· ·· ", "···  ", " ··  "]

# 相位 -> (表情帧, 文案)
PHASES: dict[str, tuple[list[list[str]], str]] = {
    "think": (_FACE_THINK, "思考中"),
    "search": (_FACE_SEARCH, "翻记忆"),
    "episode": (_FACE_SEARCH, "翻原话"),
    "impression": (_FACE_SEARCH, "看印象"),
    "write": (_FACE_THINK, "记下来"),
    "done": (_FACE_DONE, "好了"),
}

DEFAULT_PHASE = "think"


def frame_for(phase: str, index: int) -> str:
    """取某一帧的**整行**（图形 + 文案 + 尾巴）。

    index 是帧序号；它同时驱动表情与尾巴，
    所以两者是同步的（不会出现「眼睛在眨、点却不跑」）。
    """
    faces, label = PHASES.get(phase, PHASES[DEFAULT_PHASE])
    face = faces[index % len(faces)]
    trail = _TRAIL[index % len(_TRAIL)]
    return f"{pack(face)}  {label}{trail}"
