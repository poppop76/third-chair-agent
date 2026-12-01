# -*- coding: utf-8 -*-
"""像素动效：一个原地重画的小脸。

**动效只占一行**，结束时把那一行擦掉就**不留任何残迹**
（不留空行、不留半截图形）。

**它对引擎一无所知**：只认「相位」这个词（think / search / …），
相位由调用方从**通用事件**翻译过来。
所以引擎里没有任何一行代码提到像素、动画或终端——
那些都在 UI 这一侧。
"""

from __future__ import annotations

import sys
import threading
import time
from typing import Any

from .console import CLEAR_LINE, HIDE_CURSOR, SHOW_CURSOR, can_animate
from .sprites import DEFAULT_PHASE, frame_for

# 工具名 -> 相位。
#
# **这张表在 UI 侧，不在引擎侧**——
# 引擎只知道「调了哪个工具」，翻译成什么长相是 UI 的事。
_TOOL_PHASE = {
    "search_memory": "search",
    "list_shared": "search",
    "recall_episodes": "episode",
    "list_impressions": "impression",
    "read_date_mode": "date",
    "read_observations": "observe",
    # 对方的观测：跟自己的观测分开一张脸——
    # 它查的是「TA 那边」，相位不一样，用户一眼能看出
    # 这一步是在看对方而不是在看自己。
    "read_partner_sharing": "partner",
}


class PixelUI:
    """终端像素动效。

    用法：
        ui = PixelUI(enabled=True)
        ui.start()             # 开始动
        ui.set_phase("search") # 换表情
        ui.stop()              # 停并擦干净

    关闭时（enabled=False / 不是 TTY / 不支持 ANSI）：
        所有方法都**什么都不做**，而且**不产生任何输出**。
    """

    def __init__(self, stream: Any = None, *, enabled: bool = True,
                 fps: float = 14.0, color: bool = True) -> None:
        # 没传就用 stdout。
        # （传 None 会让 start() 里的 write 抛异常，异常被吞掉后动效**静默关闭**——
        #  症状是「终端里没有动效」，但代码看起来完全正常。）
        self.stream = stream if stream is not None else sys.stdout
        self.enabled = can_animate(stream, enabled=enabled)
        self.fps = max(1.0, float(fps))
        # 颜色：光带本身表示进度，颜色再表示「离头多近」。
        self.color = bool(color)
        self.phase = DEFAULT_PHASE
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._drawn = False

    # ---------- 生命周期 ----------

    def start(self) -> None:
        if not self.enabled or self._thread is not None:
            return
        self._stop.clear()
        try:
            self.stream.write(HIDE_CURSOR)
            self.stream.flush()
        except Exception:
            self.enabled = False
            return
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="tc-pixel-ui")
        self._thread.start()

    def stop(self) -> None:
        """停动效并**擦干净**那一行。"""
        thread = self._thread
        self._thread = None
        self._stop.set()
        if thread is not None:
            thread.join(timeout=0.5)
        if not self.enabled:
            return
        try:
            with self._lock:
                if self._drawn:
                    self.stream.write(CLEAR_LINE)
                    self._drawn = False
            self.stream.write(SHOW_CURSOR)
            self.stream.flush()
        except Exception:
            pass

    # ---------- 相位 ----------

    def set_phase(self, phase: str) -> None:
        """换表情。未知相位退回默认。"""
        if not self.enabled:
            return
        with self._lock:
            self.phase = phase or DEFAULT_PHASE

    def handle_event(self, event: dict) -> None:
        """吃一个**通用事件**，翻译成相位。

        事件长这样（引擎发的，UI 不需要知道更多）：
            {"kind": "tool", "name": "search_memory"}
            {"kind": "phase", "name": "search"}
        """
        if not self.enabled or not isinstance(event, dict):
            return
        kind = str(event.get("kind", ""))
        name = str(event.get("name", ""))
        if kind == "tool":
            self.set_phase(_TOOL_PHASE.get(name, DEFAULT_PHASE))
        elif kind == "phase":
            self.set_phase(name or DEFAULT_PHASE)

    # ---------- 绘制 ----------

    def _loop(self) -> None:
        index = 0
        interval = 1.0 / self.fps
        while not self._stop.is_set():
            self._draw(index)
            index += 1
            # 用事件等待代替 sleep：stop() 能立刻把它叫醒，
            # 不用等满一帧——那点延迟在终端里是能看出来的。
            self._stop.wait(interval)

    def _draw(self, index: int) -> None:
        with self._lock:
            line = frame_for(self.phase, index, color=self.color)
            try:
                self.stream.write(CLEAR_LINE + line)
                self.stream.flush()
                self._drawn = True
            except Exception:
                self.enabled = False
