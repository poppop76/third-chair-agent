# -*- coding: utf-8 -*-
"""此刻的环境：天气、自己的位置、说好的事。

这一层不是记忆，也不是设备观察，而是**这一分钟能拿到的事实**：
    外面几度、她是不是刚从公司出来、下周三几点看展。
它解决的是「回复很对，但不像活在这一刻」——模型知道她难受，
却不知道她正站在冷风里。

数据边界：
    - 只放**粗粒度**的东西：温度、地点锚点、时间段，不放坐标。
    - 对方的位置只走共享层；这里不读对方位置。
    - 没有文件就返回 None，不猜。
    - 文件由宿主/模拟器写入；引擎只读。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Ambient:
    weather: str = ""
    temp_c: float | None = None
    user_place: str = ""
    user_trip: str = ""
    calendar: tuple[str, ...] = ()
    partner_place: str = ""
    partner_note: str = ""
    now: str = ""


def _clean(v: object, limit: int = 80) -> str:
    s = str(v or "").strip().replace("\n", " ")
    return s[:limit]


def load_ambient(state_dir: Path | str | None) -> Ambient | None:
    """读 state/ambient.json；没有、坏了、空的，都返回 None。

    为什么坏文件也返回 None：
        这一层是锦上添花。为了它让整轮对话挂掉，不值得。
    """
    if not state_dir:
        return None
    p = Path(state_dir) / "ambient.json"
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(d, dict):
        return None

    temp: float | None
    try:
        temp = float(d["temp_c"]) if d.get("temp_c") is not None else None
    except (TypeError, ValueError):
        temp = None

    cal = d.get("calendar") or []
    if not isinstance(cal, (list, tuple)):
        cal = []
    calendar = tuple(x for x in (_clean(v, 60) for v in cal) if x)[:3]

    out = Ambient(
        weather=_clean(d.get("weather")),
        temp_c=temp,
        user_place=_clean(d.get("user_place")),
        user_trip=_clean(d.get("user_trip")),
        calendar=calendar,
        partner_place=_clean(d.get("partner_place")),
        partner_note=_clean(d.get("partner_note")),
        now=_clean(d.get("now"), 20),
    )
    if not (out.weather or out.temp_c is not None or out.user_trip
            or out.calendar or out.partner_place):
        return None
    return out
