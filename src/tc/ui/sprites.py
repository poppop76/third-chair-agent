# -*- coding: utf-8 -*-
"""像素图形（纯数据，没有逻辑）。

**为什么单独一个文件**：图形是「长相」，逻辑是「行为」。
把它们分开，换一套长相时**一行代码都不用动行为**。

现在的长相是**横扫**：一道光带从左扫到右再扫回来，
尾巴渐暗、头最亮（彗星）。
为什么是横扫而不是原地眨眼：
    原地动画只有一个点在动，眼睛容易「盯着看」；
    横扫有**方向感**，扫过去的那一下会让人觉得「正在往那边找」——
    而这正是它在做的事：往记忆的深处找。

图形仍然压成**一行**（用半块字符 ▀ ▄ █ 与灰度字符 ░ ▒ ▓）：
    动效只占一行，结束时把那一行擦掉就**不留任何残迹**——
    不留空行、不留半截图形。终端滚屏历史干干净净。
"""

from __future__ import annotations

# 灰度梯度：从空到全亮
_RAMP = " ░▒▓█"

# 每个梯度字符的配色（亮青 -> 亮白）。
#
# 为什么要有颜色：光带本身已经表示「进度」，
# 颜色再表示「离头多近」，两层信息叠在一起才读得出层次。
# 用的是**基础 16 色**而不是 256 色——基础色在几乎所有终端都一致，
# 256 色在老终端上会退化成奇怪的颜色。
_COLOR = {
    "░": "\x1b[90m",    # 灰：尾巴
    "▒": "\x1b[36m",    # 青：近尾
    "▓": "\x1b[96m",    # 亮青：近头
    "█": "\x1b[97m",    # 亮白：头
}
_RESET = "\x1b[0m"
_LABEL_COLOR = "\x1b[90m"

# 横扫的宽度与彗星长度。
#
# 为什么是 22 格：太短看不出「扫」，
# 太长会把标签挤到屏幕外面去（80 列的终端）。
# 彗星 6 格：尾巴要够长才有「扫」的feel，
# 又不能短到变成一个点（那又回到原地眨眼了）。
_WIDTH = 22
_COMET = 6


def ramp_char(k: float) -> str:
    """强度 0..1 -> 灰度字符。"""
    if k <= 0:
        return " "
    idx = int(k * (len(_RAMP) - 1))
    return _RAMP[min(len(_RAMP) - 1, max(1, idx))]


def sweep_line(index: int, *, width: int = _WIDTH,
               comet: int = _COMET, color: bool = False) -> str:
    """横扫的某一帧。

    彗头的位置在 0..width-1 之间来回走（ping-pong），
    所以它是**连续扫过**而不是跳着走。
    """
    period = max(2, 2 * (width - 1))
    t = index % period
    forward = t < width
    center = t if forward else period - t
    direction = 1 if forward else -1
    cells = []
    for i in range(width):
        # 尾巴在**身后**：d 是「离头的距离，沿着运动方向往回量」。
        #
        # 为什么不能做成对称的：对称的光斑看起来像「原地呼吸」，
        # 而带尾巴的光带才有方向感——
        # 扫过去的那一下会让人觉得「正在往那边找」，
        # 而这正是它在做的事：往记忆的深处找。
        d = (center - i) * direction
        if d < 0 or d >= comet:
            cells.append(" ")
        else:
            cells.append(ramp_char(1.0 - d / comet))
    if not color:
        return "".join(cells)
    out = []
    for c in cells:
        code = _COLOR.get(c)
        out.append(f"{code}{c}{_RESET}" if code else c)
    return "".join(out)


# 相位 -> 文案
PHASES: dict[str, str] = {
    "think": "思考中",
    "search": "翻记忆",
    "episode": "翻原话",
    "impression": "看印象",
    "write": "记下来",
    # 转达是用户最需要看见的一步：他要确认「这句话正在被改写并送出去」。
    # 没有这一项，「帮我跟 TA 说一声」和普通倾诉在终端里长得一模一样。
    "relay": "帮你递一句",
    # 约会模式：两边都知情的，所以可以直接提。
    "date": "看约会",
    # 设备与行程观察：共享的是明示的，不是监视。
    "observe": "看观察",
    "done": "好了",
}

DEFAULT_PHASE = "think"

# 尾部的小点：跟着帧号跑，让「还在动」这件事更明显
_TRAIL = ["· ·", "· ··", "···", " ··"]


def frame_for(phase: str, index: int, *, color: bool = False) -> str:
    """取某一帧的**整行**：文案 + 横扫光带 + 尾巴。

    index 同时驱动光带与尾巴，两者同步
    （不会出现「光带在扫、点却不动」）。
    """
    label = PHASES.get(phase, PHASES[DEFAULT_PHASE])
    trail = _TRAIL[index % len(_TRAIL)]
    band = sweep_line(index, color=color)
    if color:
        label = f"{_LABEL_COLOR}{label}{_RESET}"
        trail = f"{_LABEL_COLOR}{trail}{_RESET}"
    return f"{label}  {band}{trail}"
