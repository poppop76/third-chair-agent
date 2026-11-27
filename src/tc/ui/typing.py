# -*- coding: utf-8 -*-
"""打字机渲染：把「模型产出」和「界面显示」分成两条速率。

问题
    模型生成比人读快几十倍。如果按生成速度直接打出去，
    文字一眨眼就没了——用户还在读，后台已经闲下来了。
    他读完再输入下一句，那一句就要重新等一次完整生成。

做法
    生成的内容先进缓冲，渲染线程按**人读的速度**吐字。
    于是显示永远落后于生成，后台始终有余量：
    用户在这段时间里把下一句说了，后台立刻开始下一轮；
    等显示追上来，答案已经在那儿了。

    这跟「流式输出」不冲突：
        流式说的是**模型什么时候给**（引擎的事），
        这里说的是**界面什么时候显示**（宿主的事），
        两者之间隔着一个缓冲。

为什么缓冲要放在宿主层
    显示策略是产品决定：终端里按打字机效果打，
    App 里可能整段出现、也可能按字打。
    引擎只管把内容交出来（on_event 的 delta 事件），
    **怎么显示是宿主的事**——所以这个类在 ui/ 里，不在 agent/ 里。

补充
    缓冲也解决另一件事：中途作废。
    模型这一版的回复被判废了（形态闸门拦下），
    已经吐出去的半截要擦掉、没吐出去的直接丢——
    两边都要处理，只有一个缓冲做不到。
"""

from __future__ import annotations

import sys
import threading
import time
from collections import deque
from typing import Any, Callable


class Typewriter:
    """按目标速率把文字打出来。

    cps：每秒多少字。默认 18——
        比人读快（中文阅读约 5–8 字/秒），
        比模型生成慢（几十到上百字/秒），
        所以缓冲会稳定地积压一小段，那就是后台的余量。
    """

    # 一次吐多少字。太小会让 sleep 频繁，太大会让节奏发顿。
    TICK = 0.05

    def __init__(self, stream: Any = None, *, cps: float = 18.0,
                 on_write: Callable[[], None] | None = None,
                 on_idle: Callable[[], None] | None = None) -> None:
        # stream 留 None 就在**写的时候**取 sys.stdout——
        # 否则测试里 redirect_stdout 之后它还写老地方。
        self.stream = stream
        self.cps = max(1.0, float(cps))
        # 第一次真正写出之前的回调（终端用它停掉像素动效）。
        self.on_write = on_write
        # 缓冲清空时的回调（终端用它把提示符打回来）。
        self.on_idle = on_idle
        self._buf: deque[str] = deque()
        self._cv = threading.Condition()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wrote = False
        self._idle_notified = False
        self._writing = False
        # 已经推入、但还没打出去的文字（作废时要一起丢）。
        self._pending = ""
        # 已经写出去、还没换行的字数（擦行时要用）。
        self._written = 0

    # ---------- 生命周期 ----------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="tc-typewriter")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._cv:
            self._cv.notify_all()
        t = self._thread
        self._thread = None
        if t is not None:
            t.join(timeout=0.5)

    # ---------- 写入 ----------
    def push(self, text: str) -> None:
        """把一段文字推进缓冲。"""
        if not text:
            return
        with self._cv:
            self._buf.append(text)
            self._pending += text
            self._idle_notified = False
            self._cv.notify_all()

    def pending(self) -> str:
        """已经推进缓冲、但还没打出去的文字。"""
        with self._cv:
            return self._pending

    def written(self) -> str:
        """已经写出去、还没换行的那一段的**长度**。"""
        with self._cv:
            return self._written

    def clear(self) -> None:
        """作废：丢掉没打出去的，并擦掉已经写出去的那一行。

        两边都要处理——
        只擦不丢，用户会看到作废的半截后面又接上新内容；
        只丢不擦，屏幕上会留着一段没人解释的残句。
        """
        with self._cv:
            self._buf.clear()
            self._pending = ""
        if self._written:
            try:
                out = self._out()
                out.write("\r" + " " * (self._written + 1) + "\r")
                out.flush()
            except Exception:
                pass
        with self._cv:
            self._written = 0

    def drain(self, timeout: float | None = None) -> bool:
        """等缓冲里的字全部打完。返回是否打完了。"""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cv:
            while self._buf or self._pending:
                if deadline is not None and time.monotonic() > deadline:
                    return False
                self._cv.wait(0.05)
            return True

    # ---------- 渲染线程 ----------
    def _run(self) -> None:
        while not self._stop.is_set():
            with self._cv:
                while not self._buf and not self._stop.is_set():
                    self._cv.wait(0.1)
                    if not self._buf and not self._idle_notified:
                        self._idle_notified = True
                        cb = self.on_idle
                        if cb is not None:
                            try:
                                cb()
                            except Exception:
                                pass
                if self._stop.is_set():
                    break
                chunk = self._buf.popleft()
            self._type(chunk)

    def _out(self):
        return self.stream if self.stream is not None else sys.stdout

    def busy(self) -> bool:
        """现在有字正在打吗（缓冲里有、或者正在写）。

        终端用它决定要不要开像素动效：
        字还在打的时候再画动效，两个都往同一行写，会糊成一团。
        """
        with self._cv:
            return bool(self._buf) or self._writing

    def _type(self, text: str) -> None:
        if not text:
            return
        if not self._wrote:
            self._wrote = True
            if self.on_write is not None:
                try:
                    self.on_write()
                except Exception:
                    pass
        per_tick = max(1, int(self.cps * self.TICK))
        i = 0
        with self._cv:
            self._writing = True
        try:
            self._type_inner(text, per_tick)
        finally:
            with self._cv:
                self._writing = False

    def _type_inner(self, text: str, per_tick: int) -> None:
        i = 0
        while i < len(text):
            if self._stop.is_set():
                return
            n = min(per_tick, len(text) - i)
            piece = text[i:i + n]
            try:
                out = self._out()
                out.write(piece)
                out.flush()
            except Exception:
                return
            with self._cv:
                self._pending = self._pending[len(piece):] if \
                    self._pending.startswith(piece) else self._pending
                self._written += len(piece)
            i += n
            time.sleep(self.TICK)