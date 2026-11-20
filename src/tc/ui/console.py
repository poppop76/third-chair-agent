# -*- coding: utf-8 -*-
"""终端能力探测（能不能画动效）。

**为什么要单独探测**：动效要原地重画，需要 ANSI 转义序列。
    - 不是 TTY（被重定向、被管道接走）-> 绝对不能画：
      那些字符会混进脚本的输出里，把结果搞坏。
      **这一条是硬要求**：终端实测脚本就是把输出重定向的。
    - Windows 的老控制台默认不认 ANSI -> 要显式打开
      ENABLE_VIRTUAL_TERMINAL_PROCESSING。

探测结果决定「画不画」，探测失败一律退回「不画」——
    动效是锦上添花，**任何情况下都不能影响功能**。
"""

from __future__ import annotations

import os
import sys
from typing import Any

# ANSI 控制序列
CLEAR_LINE = "\r\x1b[2K"
HIDE_CURSOR = "\x1b[?25l"
SHOW_CURSOR = "\x1b[?25h"


def is_tty(stream: Any = None) -> bool:
    """这个输出是不是一个真终端。"""
    s = stream if stream is not None else sys.stdout
    try:
        return bool(s.isatty())
    except Exception:
        return False


def enable_vt(stream: Any = None) -> bool:
    """在 Windows 上打开 ANSI 支持。

    已经在支持的环境里（Linux / Windows Terminal / ConEmu）直接返回 True。
    """
    s = stream if stream is not None else sys.stdout
    if os.name != "nt":
        return True
    # Windows Terminal / ConEmu 本身就开着
    if os.environ.get("WT_SESSION") or os.environ.get("ConEmuANSI"):
        return True
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)   # STD_OUTPUT_HANDLE
        mode = ctypes.c_ulong()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            # 不是真控制台（伪终端 / 测试替身）。
            # 走到这里说明 isatty() 已经过了——
            # 交出控制权，让上层按「是 TTY 就画」处理。
            return True
        ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        if mode.value & ENABLE_VIRTUAL_TERMINAL_PROCESSING:
            return True
        new_mode = mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING
        return bool(kernel32.SetConsoleMode(handle, new_mode))
    except Exception:
        return False


def can_animate(stream: Any = None, *, enabled: bool = True) -> bool:
    """能不能画动效：开关 + 是 TTY + 支持 ANSI。"""
    if not enabled:
        return False
    return is_tty(stream) and enable_vt(stream)
