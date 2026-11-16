"""可注入时钟。

所有涉及时间的状态量（思念值、开口门槛、勿扰到期、调解 deadline、TTL、去重窗口、
熔断计数）都必须通过 Clock 取时间，禁止在业务代码里直接调用 datetime.now。
没有这条，涉及时间的逻辑就无法被测试（4.7 E24）。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    """生产用时钟。统一返回带时区的 UTC 时间。"""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class ManualClock:
    """测试用时钟。advance() 用来模拟「过了 6 小时」而不是真的等 6 小时。"""

    def __init__(self, start: datetime | None = None) -> None:
        self._t = start or datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self._t

    def advance(self, **kw: float) -> datetime:
        self._t = self._t + timedelta(**kw)
        return self._t


UTC = timezone.utc
