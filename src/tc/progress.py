# -*- coding: utf-8 -*-
"""进度状态：把引擎里的动作翻译成人话，供宿主显示。

为什么要有这一层
    引擎里跑的是「检索记忆」「读对方共享的位置」「复核形态」，
    宿主要显示的是「翻记忆…」「查看 TA 的位置…」。
    两套说法之间必须有一张**明确的对照表**——
    否则每个宿主项目各自猜一套，屏幕上显示的东西五花八门。

    这张表顺带是一道**隐私闸**：
    表里只有人话，没有内部字段名与作用域，
    宿主不可能不小心把「私密层」打到屏幕上。

对外只有一种事件：
    {"kind": "progress", "step": <标识>, "text": <人话>, "done": <bool>}

「人话」是什么意思
    它是**给用户看的**，不是给开发者看的。所以：
      - 不出现字段名、作用域、层名（不出现「private」「共享层」）；
      - 不出现检索词、记忆内容、路径；
      - 用「TA」而不是「他/她」——用户没说过对方是谁；
      - 进行中的动作带「…」。
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

# 步骤 -> 人话。
#
# 为什么是「人话」而不是标识：
#     这一层是**给用户看的**。
#     宿主把 text 直接显示出来就行，不需要自己再翻译一遍。
_STEP_TEXT = {
    "think": "正在思考…",
    "extract": "整理记忆…",
    "review": "检查一下这段话…",
    "repair": "重写一下…",
    # 「记下这一轮…」而不是「记下来…」——
    # 后者会被读成「她说的那件事被记住了」，
    # 而值得记的事实还要等用户点头才算数。
    "write": "记下这一轮…",
    "relay": "准备递一句话过去…",
    "crisis": "先停一下…",
    "done": "想好了",
}

# 工具 -> 人话。
#
# 注意这里只有**七个**工具，而且措辞里不出现「层」「作用域」这类词：
#     检索发生在哪一层、命中了什么，是系统内部的事；
#     用户只需要知道「它在翻记忆」。
_TOOL_TEXT = {
    "search_memory": "翻记忆…",
    "recall_episodes": "看你们之前聊过什么…",
    "list_shared": "看共同的约定…",
    "list_impressions": "看我对 TA 的印象…",
    "read_observations": "看今天的行程…",
    "read_partner_sharing": "查看 TA 的位置…",
    "read_date_mode": "看约会的进度…",
}

# 认不出来的工具给一句含糊的——不把工具名原样透出去，
# 免得宿主把内部接口名显示成「正在调用 read_xxx」。
_FALLBACK_TOOL_TEXT = "翻找一些东西…"


def describe_tool(name: str) -> str:
    """工具名 -> 人话。"""
    return _TOOL_TEXT.get(str(name or "").strip(), _FALLBACK_TOOL_TEXT)


def describe_step(step: str) -> str:
    """步骤标识 -> 人话。"""
    return _STEP_TEXT.get(str(step or "").strip(), "处理中…")


@dataclass(frozen=True)
class ProgressEvent:
    """一次进度状态。

    frozen：状态一旦发出就不该再被改——
    宿主可能已经把它渲染到屏幕上了。
    """

    step: str = ""
    text: str = ""
    detail: str = ""
    done: bool = False
    at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "progress", "step": self.step, "text": self.text,
                "detail": self.detail, "done": self.done}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ProgressEvent":
        """从引擎发来的事件字典还原。"""
        return cls(step=str(d.get("step", "") or ""),
                   text=str(d.get("text", "") or ""),
                   detail=str(d.get("detail", "") or ""),
                   done=bool(d.get("done", False)),
                   at=float(d.get("at", 0.0) or 0.0))


class ProgressTracker:
    """进度账本：宿主随时能问「它现在在干嘛」。

    线程安全：一轮里有两个调用并发（生成回复 + 提取记忆），
    少记一次账，界面上的状态就会卡在上一条。
    """

    def __init__(self, *, keep: int = 200) -> None:
        self._lock = threading.Lock()
        self._keep = max(1, int(keep))
        self._current: ProgressEvent | None = None
        self._history: list[ProgressEvent] = []
        # 订阅者：每记一条就通知一次。
        # App 用它把进度转发到事件总线（宿主项目在那儿接）。
        self._sinks: list[Callable[[ProgressEvent], None]] = []

    def subscribe(self, sink: Callable[[ProgressEvent], None]) -> None:
        """订阅进度通知。"""
        if sink is None:
            return
        with self._lock:
            self._sinks.append(sink)

    def record(self, ev: ProgressEvent) -> None:
        """记一条进度。"""
        if ev is None:
            return
        with self._lock:
            if ev.done:
                # 结束事件不改变「当前在做什么」——
                # 宿主自己决定要不要把那一行抹掉。
                self._history.append(ev)
            else:
                self._current = ev
                self._history.append(ev)
            if len(self._history) > self._keep:
                del self._history[:len(self._history) - self._keep]
            sinks = list(self._sinks)
        for sink in sinks:
            try:
                sink(ev)
            except Exception:
                # 订阅者挂了不许影响对话。
                pass

    def current(self) -> ProgressEvent | None:
        """当前正在做的事；没有就是 None。"""
        with self._lock:
            return self._current

    def current_text(self) -> str:
        """当前正在做的事（人话）。没有就是空串。"""
        ev = self.current()
        return ev.text if ev else ""

    def history(self) -> list[ProgressEvent]:
        with self._lock:
            return list(self._history)

    def finish(self) -> None:
        """这一轮结束了——清掉「正在做什么」，但**保留流水**。

        为什么单独一个方法：
            reset() 是「新的一轮开始」，连历史一起清；
            finish() 是「这一轮做完了」，宿主可能还想回看这一轮
            做过哪些步骤。
        """
        with self._lock:
            self._current = None

    def reset(self) -> None:
        """一轮开始时清账。"""
        with self._lock:
            self._current = None
            self._history.clear()


def emit_progress(on_event, step: str, text: str = "", *,
                  detail: str = "", done: bool = False) -> dict[str, Any]:
    """发一个进度事件（引擎侧用）。

    事件里只有**动作与人话**，没有内容——
    检索词、记忆原文、路径都不进事件。
    """
    ev = ProgressEvent(step=step, text=text or describe_step(step),
                       detail=detail, done=done, at=time.time())
    if on_event is not None:
        try:
            on_event(ev.to_dict())
        except Exception:
            # 界面画崩了不该让对话跟着崩。
            pass
    return ev.to_dict()
