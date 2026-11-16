"""事件总线。

调度线程（主动消息）与主线程（对话）通过它通信。
输出统一进队列，输入过程中不插入任何内容（5.2 E9）。
"""

from __future__ import annotations

import queue
import threading
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Event:
    kind: str
    payload: dict[str, Any] = field(default_factory=dict)


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, list[Callable[[Event], None]]] = {}
        self._lock = threading.Lock()

    def subscribe(self, kind: str, handler: Callable[[Event], None]) -> None:
        with self._lock:
            self._subs.setdefault(kind, []).append(handler)

    def publish(self, event: Event) -> None:
        with self._lock:
            handlers = list(self._subs.get(event.kind, []))
        for h in handlers:
            try:
                h(event)
            except Exception:
                pass


class OutputQueue:
    """单一输出通道。REPL 在读输入之前把队列里的内容统一打印。"""

    def __init__(self) -> None:
        self._q: "queue.Queue[str]" = queue.Queue()
        self._lock = threading.Lock()

    def emit(self, block: str) -> None:
        with self._lock:
            self._q.put(block)

    def drain(self) -> list[str]:
        out: list[str] = []
        while True:
            try:
                out.append(self._q.get_nowait())
            except queue.Empty:
                break
        return out

    def empty(self) -> bool:
        return self._q.empty()
