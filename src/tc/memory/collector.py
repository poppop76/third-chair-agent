# -*- coding: utf-8 -*-
"""采集器：原始定位点 -> 停留 / 行程。

**为什么判定放在引擎里，而不是 Android 侧**：

    1. 它是**纯计算**：给一串坐标，算出停在哪、走多远、怎么走的。
       纯计算就该住在能被测的地方——这台机器上就能跑回归。
    2. 判定口径（150 米算停留、20 km/h 算开车）是**产品口径**，
       引擎是唯一知道这些口径含义的地方；Android 侧只负责
       「把点采上来」和「把结果画出来」。
    3. 原始坐标**不出设备**：Android 和引擎都在手机里，
       点从一层挪到另一层，**没有离开这台设备**。
       但落盘的是**语义**（停在哪、走多远、怎么走的），
       坐标本身不进记忆层、不上云（既定决策）。

**判定为什么不能只看「离质心多近」**：

    光看半径，走路的人也会被判成「一直在原地」——
    因为人在走，窗口的质心一直落在身后几百米处，
    越走越「不像在动」。所以停留要同时过三关：

        时间   至少 8 分钟（站着不动 vs 停下来系鞋带）
        空间   这一堆点**散得开不开**（半径 150 米）
        精度   坏点太多就降级成速度阈值法（不硬判）

    而「在动」的判据是**反过来的**：一段移动要能连成
    「从这里到那里」才算出行程，原地抖动不算出行。
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from ..infra.atomicio import atomic_write_json
from . import geo
from .observation import (
    MODE_BIKE,
    MODE_CAR,
    MODE_TRANSIT,
    MODE_UNKNOWN,
    MODE_WALK,
    ObservationStore,
    Stay,
    Trip,
)

#: 原始点缓冲保留多久（小时）。
#:
#: 为什么是 48 小时：判定只需要最近几十分钟；
#: 留更久只是白占空间，而且原始坐标留在本机的时间越长，
#: 泄露面越大（手机丢了、root 了、备份被翻）。
BUFFER_TTL_HOURS = 48

#: 结算台账保留多久（天）。用来防止同一段被反复落盘。
LEDGER_TTL_DAYS = 30

#: 候选点里最多留多少个用于算散布。
#:
#: 为什么抽样：停留可以长达好几小时（20 秒一个点 = 上千个点），
#: 每加一个点就重算一遍散布是平方级的开销。
#: 但「散布」只需要看个大概——抽稀到几百个点足够准，
#: 而**时间跨度**用首尾点算，不受抽稀影响。
SPREAD_SAMPLE_MAX = 240

#: 去重的容差：多久之内算「同一个点」。
#:
#: 为什么不是「时间戳完全相等」：
#:     宿主重传时，时间戳可能带一点点偏差（时钟抖动、序列化精度）。
#:     完全相等就漏掉了。
#: 为什么不能太大：
#:     20 m/s 开车时，1 秒就跑 20 米——窗口开太大，
#:     会把「真的在开的两段路」误并成一段。
DEDUPE_WINDOW_S = 1.0
#: 去重时算「同一个点」的距离上限（米）。
DEDUPE_RADIUS_M = 15.0


# ---------- 原始点 ----------

@dataclass
class RawPoint:
    """一个定位点（坐标已归一到 GCJ-02）。"""

    ts: datetime
    lon: float
    lat: float
    accuracy_m: float = 0.0
    speed_mps: float = -1.0     # -1 = 未知（SDK 没给）
    bearing: float = -1.0
    provider: str = ""          # 谁采的（amap / baidu / tencent / system）
    anchor: str = ""            # 语义锚点（home / work / other…），宿主给的

    def to_json(self) -> dict:
        return {
            "ts": self.ts.isoformat(),
            "lon": self.lon,
            "lat": self.lat,
            "accuracy_m": self.accuracy_m,
            "speed_mps": self.speed_mps,
            "bearing": self.bearing,
            "provider": self.provider,
            "anchor": self.anchor,
        }

    @staticmethod
    def from_json(d: dict) -> "RawPoint | None":
        ts = _parse_dt(d.get("ts"))
        if ts is None:
            return None
        try:
            return RawPoint(
                ts=ts,
                lon=float(d.get("lon", 0.0)),
                lat=float(d.get("lat", 0.0)),
                accuracy_m=float(d.get("accuracy_m", 0.0) or 0.0),
                speed_mps=float(d.get("speed_mps", -1.0)),
                bearing=float(d.get("bearing", -1.0)),
                provider=str(d.get("provider", "") or ""),
                anchor=str(d.get("anchor", "") or ""),
            )
        except (TypeError, ValueError):
            return None


def _parse_dt(value: Any) -> datetime | None:
    """把时间串还原成 datetime（统一 UTC）。"""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    s = str(value or "").strip()
    if not s:
        return None
    s = s.replace(" ", "T")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


# ---------- 缓冲 ----------

class PointBuffer:
    """原始定位点的短期缓冲（按人分目录，JSONL 追加写）。

    为什么要有缓冲（而不是来一点算一点）：
        判「停留」至少要 8 分钟的点，而上报是分批的。
        点必须先攒着，攒够了才能判。

    为什么是 JSONL 不是 JSON：
        采集是**持续追加**的。JSON 每次都要整个读出来改再写回去，
        几百个点的时候还行，几万个点就很难受了；
        JSONL 追加一行是一行，崩了也只丢最后一行。
    """

    def __init__(self, root: Path | str | None = None, *,
                 ttl_hours: int = BUFFER_TTL_HOURS) -> None:
        self.root = Path(root) if root is not None else None
        self.ttl = timedelta(hours=max(1, ttl_hours))
        self._mem: dict[str, list[RawPoint]] = {}

    def _dir(self, user: str) -> Path | None:
        if self.root is None:
            return None
        return self.root / str(user)

    def _file(self, user: str) -> Path | None:
        d = self._dir(user)
        return (d / "points.jsonl") if d is not None else None

    def append(self, user: str, points: Iterable[RawPoint]) -> int:
        new = list(points)
        if not new:
            return 0
        f = self._file(user)
        if f is None:
            self._mem.setdefault(str(user), []).extend(new)
            return len(new)
        d = self._dir(user)
        assert d is not None
        d.mkdir(parents=True, exist_ok=True)
        with f.open("a", encoding="utf-8") as fh:
            for p in new:
                fh.write(json.dumps(p.to_json(), ensure_ascii=False) + "\n")
        return len(new)

    def load(self, user: str) -> list[RawPoint]:
        """读全部点（按时间升序）。

        排序：上报**不保证有序**（批次之间会交错，
        而且补传的历史点会插到中间）。判定假定时间单调，
        所以这里统一排一次。
        """
        u = str(user)
        f = self._file(user)
        items: list[RawPoint] = []
        if f is None:
            items = list(self._mem.get(u, []))
        elif f.exists():
            try:
                with f.open("r", encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            d = json.loads(line)
                        except Exception:
                            continue      # 坏行跳过，不让一行垃圾毁掉整批
                        p = RawPoint.from_json(d)
                        if p is not None:
                            items.append(p)
            except OSError:
                items = []
        items.sort(key=lambda p: p.ts)
        return items

    def prune(self, user: str, now: datetime | None = None) -> int:
        """扔掉过期的点。返回扔了几条。"""
        now = now or datetime.now(timezone.utc)
        cutoff = now - self.ttl
        u = str(user)
        current = self.load(u)
        kept = [p for p in current if p.ts >= cutoff]
        removed = len(current) - len(kept)
        if removed <= 0:
            return 0
        f = self._file(user)
        if f is None:
            self._mem[u] = kept
            return removed
        d = self._dir(user)
        assert d is not None
        d.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".jsonl.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            for p in kept:
                fh.write(json.dumps(p.to_json(), ensure_ascii=False) + "\n")
        tmp.replace(f)
        return removed

    def dedupe(self, user: str) -> int:
        """同一个时间戳只留一个点。返回扔掉了几条。

        为什么必须去重：
            宿主可能**重传**（网络重试、App 重启后补传）。
            而「同一个时间戳有两个点」会让判定全错：
                路径长度翻倍、停留的起止被劈开、
                甚至同一段路被切成两段。
            所以去重不是优化，是**正确性**。

        为什么按**时间戳**去重：
            一个定位源在同一个时刻只会有一个定位结果。
            两家 SDK 同时在跑的情况（切供应商的那一瞬间）
            也是同一个时刻只该留一个——留先到的那个。
        """
        u = str(user)
        current = self.load(u)
        kept: list[RawPoint] = []
        for p in current:
            if kept:
                last = kept[-1]
                gap = (p.ts - last.ts).total_seconds()
                # 同一个点的两次上报，时间戳可能差一点点
                # （宿主重传、时钟抖动）。所以不只看时间戳相等，
                # 还要看「这么近的一会儿里，位置几乎没变」。
                if 0.0 <= gap <= DEDUPE_WINDOW_S:
                    near = geo.haversine_m(last.lon, last.lat,
                                           p.lon, p.lat) <= DEDUPE_RADIUS_M
                    if near:
                        continue
            kept.append(p)
        removed = len(current) - len(kept)
        if removed <= 0:
            return 0
        f = self._file(u)
        if f is None:
            self._mem[u] = kept
            return removed
        d = self._dir(u)
        assert d is not None
        d.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".jsonl.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            for p in kept:
                fh.write(json.dumps(p.to_json(), ensure_ascii=False) + "\n")
        tmp.replace(f)
        return removed

    def clear(self, user: str) -> int:
        u = str(user)
        f = self._file(user)
        n = len(self.load(u))
        if f is None:
            self._mem.pop(u, None)
            return n
        if f.exists():
            f.unlink()
        return n


# ---------- 判定 ----------

@dataclass
class StaySeg:
    """一次停留（下标区间 + 点）。"""

    first: int
    last: int
    points: list[RawPoint]
    confidence: str = "normal"     # normal / low

    @property
    def start(self) -> datetime:
        return self.points[0].ts

    @property
    def end(self) -> datetime:
        return self.points[-1].ts

    @property
    def minutes(self) -> float:
        return (self.end - self.start).total_seconds() / 60.0

    @property
    def anchor(self) -> str:
        return _majority([p.anchor for p in self.points])

    @property
    def kind(self) -> str:
        """这一段是「**到过的地方**」还是「**临时停留**」。

        ## 为什么还要再分一级

        8 分钟的门槛回答的是「他停下来了没有」——
        等人、等红灯、接个电话，全都会超过 8 分钟。

        但「在路边停了 9 分钟」跟「在咖啡馆待了 9 分钟」不是一回事：
        前者是**临时有事耽搁**，后者是**到了一个地方**。

        分级不是为了少记，是为了**说的时候不说错**：
        把「他在路边等了 9 分钟」说成「他去了 XX」，
        是把临时停靠说成行程——比不说更伤信任。
        """
        return ("place" if self.minutes >= geo.STAY_PLACE_MIN_MINUTES
                else "temporary")


@dataclass
class TripSeg:
    """一段行程（移动段）。"""

    points: list[RawPoint]          # 移动中的点
    start: datetime = None          # type: ignore[assignment]
    end: datetime = None            # type: ignore[assignment]
    from_anchor: str = ""
    to_anchor: str = ""
    distance_m: float = 0.0
    mode: str = MODE_UNKNOWN
    mode_confidence: float = 0.0
    estimated: bool = False

    @property
    def minutes(self) -> float:
        return (self.end - self.start).total_seconds() / 60.0


def _majority(values: list[str]) -> str:
    """出现最多的那个非空值。"""
    vals = [str(v) for v in values if str(v or "").strip()]
    if not vals:
        return ""
    return Counter(vals).most_common(1)[0][0]


def _bad_ratio(points: list[RawPoint]) -> float:
    """坏点占比（精度差到 50 米以上就算坏）。"""
    if not points:
        return 0.0
    known = [p for p in points if p.accuracy_m and p.accuracy_m > 0]
    if not known:
        return 0.0        # 没有精度信息 = 不知道差在哪，不算坏
    bad = sum(1 for p in known if p.accuracy_m > geo.BAD_ACCURACY_M)
    return bad / len(known)


def _speeds(points: list[RawPoint]) -> list[float | None]:
    """每个点的速度（米/秒）。

    优先用 SDK 给的（多普勒测速，比两点相减准得多）；
    SDK 没给才用两点相减**估**——估出来噪声大，
    所以宁可标成「未知」也不硬填。
    """
    out: list[float | None] = []
    for i, p in enumerate(points):
        if p.speed_mps is not None and p.speed_mps >= 0:
            out.append(float(p.speed_mps))
            continue
        if i == 0:
            out.append(None)
            continue
        prev = points[i - 1]
        dt = (p.ts - prev.ts).total_seconds()
        if dt <= 0:
            out.append(None)
            continue
        d = geo.haversine_m(prev.lon, prev.lat, p.lon, p.lat)
        out.append(d / dt)
    return out


def _spread(points: list[RawPoint], idxs: list[int]) -> float:
    """一堆点「散得开不开」：到质心的最大距离（米）。

    为什么用最大距离而不是平均：
        平均值会被一堆贴在一起的点稀释——
        一半点在 5 米内、一半在 200 米外，平均才 100 米，
        看起来还行，其实已经散了。最大值才拦得住。
    """
    sample = idxs if len(idxs) <= SPREAD_SAMPLE_MAX else idxs[::2]
    coords = [(points[i].lon, points[i].lat) for i in sample]
    if not coords:
        return 0.0
    cx, cy = geo.centroid(coords)
    return max(geo.haversine_m(lon, lat, cx, cy) for lon, lat in coords)


def _geometric_stays(points: list[RawPoint], *,
                     finalize: bool) -> list[StaySeg]:
    """几何法：找「在一处待了很久」的停留。

    判据（三条都要过）：
        空间   整堆点散得开不开（半径 150 米）
        时间   至少 8 分钟
        上限   单段不超过 4 小时（否则一整天出门一次 = 一条巨 stay）
    """
    out: list[StaySeg] = []
    if len(points) < 2:
        return out
    cand: list[int] = []
    for i in range(1, len(points)):
        prev, cur = points[i - 1], points[i]
        if cand:
            span = (cur.ts - points[cand[0]].ts).total_seconds() / 60.0
            close = geo.haversine_m(prev.lon, prev.lat,
                                    cur.lon, cur.lat) <= geo.STAY_RADIUS_M
            if (close and span <= geo.STAY_MAX_SPAN_MINUTES
                    and _spread(points, cand + [i]) <= geo.STAY_RADIUS_M):
                cand.append(i)
                continue
            # 候选结束：够久就是一次停留，不够就作废（点还回「移动」）
            seg = _make_stay(points, cand, "normal")
            if seg is not None:
                out.append(seg)
            cand = []
            continue
        # 没有候选：新起一个候选的条件是「这一步没走远」
        if geo.haversine_m(prev.lon, prev.lat,
                           cur.lon, cur.lat) <= geo.STAY_RADIUS_M:
            cand = [i - 1, i]
    # 尾巴
    if cand:
        seg = _make_stay(points, cand, "normal")
        if seg is not None and finalize:
            out.append(seg)
    return out


def _make_stay(points: list[RawPoint], idxs: list[int],
               confidence: str) -> StaySeg | None:
    """把一段候选点变成停留（不够格就返回 None）。"""
    if len(idxs) < 2:
        return None
    seg_pts = [points[i] for i in idxs]
    minutes = (seg_pts[-1].ts - seg_pts[0].ts).total_seconds() / 60.0
    if minutes < geo.STAY_MIN_MINUTES:
        return None
    return StaySeg(first=idxs[0], last=idxs[-1], points=seg_pts,
                   confidence=confidence)


def _speed_stays(points: list[RawPoint], speeds: list[float | None],
                 *, finalize: bool) -> list[StaySeg]:
    """速度阈值法：连续低速 = 疑似停留。

    这是**降级路径**：只在精度太差、几何法不可信时才用，
    而且标成低置信度。
    """
    out: list[StaySeg] = []
    run: list[int] = []

    def close_run() -> None:
        if len(run) >= geo.LOW_SPEED_RUN:
            seg = _make_stay(points, run, "low")
            if seg is not None:
                out.append(seg)
        run.clear()

    for i in range(len(points)):
        sp = speeds[i]
        if sp is not None and sp < geo.LOW_SPEED_MPS:
            run.append(i)
            continue
        close_run()
    if run:
        seg = _make_stay(points, run, "low")
        if seg is not None and finalize:
            out.append(seg)
    return out


def _overlaps(a: StaySeg, b: StaySeg) -> bool:
    return not (a.last < b.first or b.last < a.first)


def classify_mode(points: list[RawPoint],
                  speeds: list[float | None]) -> tuple[str, float, bool]:
    """出行方式判定。

    返回 (方式, 置信度, 是否估算)。

    **用 85 百分位速度，不用平均值**：
        平均速度会被「等红灯」和「走错路回头」拉低，
        85 分位更能代表「这段路大部分时间是怎么走的」。

    **公共交通为什么不判**：
        公交和地铁的速度特征跟开车几乎一样（都很快、都会停），
        没有路线信息根本分不开。宁可说「出行方式不明」，
        也不说一个可能错的事实——这跟记忆层的口径一致
        （mode_confidence 低于 0.7 就不算数，见 observation.py）。
    """
    if not points:
        return MODE_UNKNOWN, 0.0, True
    sp = [s for s in speeds if s is not None and s >= 0]
    estimated = len(points) < geo.MODE_MIN_POINTS
    if estimated:
        # 点不够，只能估。
        #
        # **优先用上报的速度。**
        # Android 的 speed_mps 是系统算的（GPS + 多普勒融合），
        # 比「位移 / 时间」准得多——后者会把「一路坐车」
        # 算成「骑车」（红绿灯、绕路都会拉低平均速度）。
        #
        # 只有**完全拿不到速度**时，才退化成「位移 / 时间」。
        if sp:
            kmh = geo.percentile(sp, 0.85) * 3.6
        else:
            coords = [(p.lon, p.lat) for p in points]
            dist = geo.path_length_m(coords)
            minutes = (points[-1].ts - points[0].ts).total_seconds() / 60.0
            if minutes <= 0:
                return MODE_UNKNOWN, 0.0, True
            kmh = (dist / 1000.0) / (minutes / 60.0)
        mode = _mode_by_speed(kmh)
        # 估算出来的置信度**故意压在门槛以下**：
        # 观察层只在 mode_confidence >= 0.7 时才让模型说「开车」。
        # 界面照样能显示（标「估算」），但 AI 不许当成事实说。
        return mode, 0.5, True
    p85 = geo.percentile(sp, 0.85) * 3.6        # m/s -> km/h
    mode = _mode_by_speed(p85)
    margin = _margin_ratio(p85, mode)
    conf = round(min(0.95, 0.70 + 0.25 * margin), 2)
    return mode, conf, False


def _mode_by_speed(kmh: float) -> str:
    if kmh < geo.MODE_P85_WALK_KMH:
        return MODE_WALK
    if kmh < geo.MODE_P85_BIKE_KMH:
        return MODE_BIKE
    return MODE_CAR


def _margin_ratio(kmh: float, mode: str) -> float:
    """离最近的分界线有多远（0~1）。

    为什么要有「离分界线多远」：
        19.5 km/h 判成「骑行」和判成「开车」其实差不多，
        但 25 km/h 判成「开车」就很有把握。
        置信度要反映**这个判断有多稳**，
        不是「非黑即白」。
    """
    walk, bike = geo.MODE_P85_WALK_KMH, geo.MODE_P85_BIKE_KMH
    if mode == MODE_WALK:
        return max(0.0, min(1.0, (walk - kmh) / walk))
    if mode == MODE_BIKE:
        span = bike - walk
        return max(0.0, min(1.0, min(kmh - walk, bike - kmh) / span))
    return max(0.0, min(1.0, (kmh - bike) / bike))


def segment(points: list[RawPoint], *,
            finalize: bool = False) -> tuple[list[StaySeg], list[TripSeg]]:
    """把一串点切成「停留 + 行程」。

    finalize=True 表示「采集到此为止」——
    还开着的段落（人还在那儿、或者还在路上）也可以结算。
    """
    if len(points) < 2:
        return [], []
    speeds = _speeds(points)
    stays = _geometric_stays(points, finalize=finalize)
    # 降级路径：精度太差的地方，几何法不可信，改用速度阈值法
    for seg in _speed_stays(points, speeds, finalize=finalize):
        if any(_overlaps(seg, s) for s in stays):
            continue
        if _bad_ratio(seg.points) <= geo.BAD_ACCURACY_RATIO:
            continue
        stays.append(seg)
    stays.sort(key=lambda s: s.first)

    trips = _build_trips(points, stays, speeds)
    return stays, trips


def _build_trips(points: list[RawPoint], stays: list[StaySeg],
                 speeds: list[float | None]) -> list[TripSeg]:
    """停留之间的空档就是行程。"""
    out: list[TripSeg] = []
    idx = 0
    n = len(points)
    for k, stay in enumerate(stays):
        run = list(range(idx, stay.first))
        prev_anchor = stays[k - 1].anchor if k > 0 else ""
        if run:
            trip = _make_trip(points, run, speeds,
                              prev_anchor=prev_anchor,
                              to_anchor=stay.anchor,
                              prev_index=(stays[k - 1].last if k > 0 else None),
                              next_index=stay.first)
            if trip is not None:
                out.append(trip)
        idx = stay.last + 1
    # 最后一段（后面没有停留了）
    run = list(range(idx, n))
    if run:
        prev_anchor = stays[-1].anchor if stays else ""
        trip = _make_trip(points, run, speeds,
                          prev_anchor=prev_anchor, to_anchor="",
                          prev_index=(stays[-1].last if stays else None),
                          next_index=None)
        if trip is not None:
            out.append(trip)
    return out


def _make_trip(points: list[RawPoint], run: list[int],
               speeds: list[float | None], *, prev_anchor: str,
               to_anchor: str, prev_index: int | None,
               next_index: int | None) -> TripSeg | None:
    """一段移动 -> 行程。"""
    if not run:
        return None
    # 路径要把两头的边界点算进来：
    #   停留的最后一个点 -> 移动段 -> 下一段停留的第一个点。
    # 这样地图上「这段路」和「这段停留」是**接得上**的。
    path_idx: list[int] = []
    if prev_index is not None:
        path_idx.append(prev_index)
    path_idx.extend(run)
    if next_index is not None:
        path_idx.append(next_index)
    coords = [(points[i].lon, points[i].lat) for i in path_idx]
    distance = geo.path_length_m(coords)
    start = points[path_idx[0]].ts
    end = points[path_idx[-1]].ts
    minutes = (end - start).total_seconds() / 60.0
    if distance < geo.MIN_TRIP_DISTANCE_M or minutes < geo.MIN_TRIP_MINUTES:
        return None        # 原地抖动，不算「出行」
    mode, conf, estimated = classify_mode([points[i] for i in run],
                                          [speeds[i] for i in run])
    return TripSeg(
        points=[points[i] for i in run],
        start=start, end=end,
        from_anchor=prev_anchor, to_anchor=to_anchor,
        distance_m=distance, mode=mode, mode_confidence=conf,
        estimated=estimated,
    )

# ---------- 落盘 ----------

def _seg_id(prefix: str, user: str, ts: datetime) -> str:
    """稳定的段落 id。

    为什么不用随机 uuid：
        同一段时间在多次运行里必须落到**同一条**记录上，
        否则「同一段路被记了三次」。
    """
    h = hashlib.sha1(f"{prefix}|{user}|{ts.isoformat()}".encode("utf-8"))
    return f"{prefix}_{h.hexdigest()[:12]}"


def _seg_key(kind: str, ts: datetime) -> str:
    """结算台账的键。"""
    return hashlib.sha1(f"{kind}|{ts.isoformat()}".encode("utf-8")).hexdigest()[:16]


class LocationCollector:
    """把原始点变成**语义**（停留 / 行程），并落进观察层。

    ## 幂等

        同一批点上报两次，**不会**产生两段行程——
        因为每落一段就往台账里记一笔（键 = 类型 + 起始时刻），
        下一轮再算出来时，键已经在了，直接跳过。

    ## 什么时候结算

        只有**闭合**的段落才落盘：

            停留  人离开了那一块地方（或者采集结束了）
            行程  下一段停留开始了（或者采集结束了）

        还开着的段落（「人现在还在那儿」「人正在路上」）
        留着等下次——因为它们随时会变长，
        现在落盘等于记一个假的结束时刻。
    """

    def __init__(self, observations: ObservationStore, buffer: PointBuffer, *,
                 ledger_root: Path | str | None = None) -> None:
        self.observations = observations
        self.buffer = buffer
        self.root = Path(ledger_root) if ledger_root is not None else None
        self._ledger_mem: dict[str, dict] = {}

    # ---- 台账 ----

    def _ledger_path(self, user: str) -> Path | None:
        if self.root is None:
            return None
        return self.root / str(user) / "ledger.json"

    def _load_ledger(self, user: str) -> dict:
        u = str(user)
        p = self._ledger_path(u)
        if p is None:
            data = dict(self._ledger_mem.get(u) or {})
        elif not p.exists():
            data = {}
        else:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        if not isinstance(data, dict):
            data = {}
        data.setdefault("stays", {})
        data.setdefault("trips", {})
        return data

    def _save_ledger(self, user: str, data: dict) -> None:
        u = str(user)
        p = self._ledger_path(u)
        if p is None:
            self._ledger_mem[u] = data
            return
        assert p.parent is not None
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(p, data)

    def _prune_ledger(self, ledger: dict, now: datetime) -> None:
        """台账别无限长。"""
        cutoff = now - timedelta(days=LEDGER_TTL_DAYS)
        for kind in ("stays", "trips"):
            items = ledger.get(kind) or {}
            keep = {}
            for k, v in items.items():
                ts = _parse_dt((v or {}).get("ts"))
                if ts is None or ts >= cutoff:
                    keep[k] = v
            ledger[kind] = keep

    # ---- 摄取 ----

    def _normalize(self, raw_points: Iterable[Any],
                   now: datetime) -> tuple[list[RawPoint], int]:
        """把宿主报上来的点整理成 RawPoint。返回 (好的, 坏的)。"""
        good: list[RawPoint] = []
        bad = 0
        for item in raw_points:
            if not isinstance(item, dict):
                bad += 1
                continue
            ts = _parse_dt(item.get("ts"))
            if ts is None:
                bad += 1
                continue
            if ts > now + timedelta(minutes=5):
                # 未来时间：不是「超前」就是**时钟错了**。
                # 收了会让「停留时长」变成负数。
                bad += 1
                continue
            try:
                lon = float(item.get("lon"))
                lat = float(item.get("lat"))
            except (TypeError, ValueError):
                bad += 1
                continue
            if not (-180.0 <= lon <= 180.0) or not (-90.0 <= lat <= 90.0):
                bad += 1
                continue
            if lat == 0.0 and lon == 0.0:
                bad += 1            # (0,0) 是「没有定位」的默认值
                continue
            cs = str(item.get("coord_system") or geo.CANONICAL_CS).lower()
            try:
                lon, lat = geo.to_gcj02(lon, lat, cs)
            except ValueError:
                bad += 1
                continue
            try:
                acc = float(item.get("accuracy_m", 0.0) or 0.0)
            except (TypeError, ValueError):
                acc = 0.0
            try:
                speed = float(item.get("speed_mps", -1.0))
            except (TypeError, ValueError):
                speed = -1.0
            try:
                bearing = float(item.get("bearing", -1.0))
            except (TypeError, ValueError):
                bearing = -1.0
            good.append(RawPoint(
                ts=ts, lon=lon, lat=lat,
                accuracy_m=max(0.0, acc),
                speed_mps=speed,
                bearing=bearing,
                provider=str(item.get("provider", "") or "")[:32],
                anchor=str(item.get("anchor", "") or "")[:64],
            ))
        return good, bad

    def ingest(self, points: Iterable[Any], *, user: str = "A",
               flush: bool = False, now: datetime | None = None) -> dict:
        """收一批原始点，算出停留与行程，落进观察层。

        flush=True 表示「采集到此为止」——
        还开着的段落也结算掉（宿主停止采集时用）。
        """
        now = now or datetime.now(timezone.utc)
        norm, rejected = self._normalize(points, now)
        if norm:
            self.buffer.append(user, norm)
        pruned = self.buffer.prune(user, now)
        # 重传 / 补传的点必须先去重：
        # 同一个时间戳出现两次，判定会全错（见 PointBuffer.dedupe）。
        deduped = self.buffer.dedupe(user)
        allpts = self.buffer.load(user)
        idle = bool(allpts) and (
            (now - allpts[-1].ts).total_seconds()
            >= geo.FINALIZE_IDLE_MINUTES * 60.0)
        stays, trips = segment(allpts, finalize=bool(flush or idle))

        ledger = self._load_ledger(user)
        new_stays: list[Stay] = []
        new_trips: list[Trip] = []
        for seg in stays:
            key = _seg_key("stay", seg.start)
            if key in ledger["stays"]:
                continue
            stay = self._to_stay(seg, user)
            self.observations.add_stay(stay)
            ledger["stays"][key] = {"ts": seg.start.isoformat(),
                                    "id": stay.id}
            new_stays.append(stay)
        for seg in trips:
            key = _seg_key("trip", seg.start)
            if key in ledger["trips"]:
                continue
            trip = self._to_trip(seg, user)
            self.observations.add_trip(trip)
            ledger["trips"][key] = {"ts": seg.start.isoformat(),
                                    "id": trip.id}
            new_trips.append(trip)
        self._prune_ledger(ledger, now)
        self._save_ledger(user, ledger)
        return {
            "accepted": len(norm),
            "rejected": rejected,
            "pruned": pruned,
            "deduped": deduped,
            "buffered": len(allpts),
            "stays": [s.to_json() for s in new_stays],
            "trips": [t.to_json() for t in new_trips],
        }

    def _to_stay(self, seg: StaySeg, user: str) -> Stay:
        return Stay(
            id=_seg_id("s", user, seg.start),
            user=user,
            date=seg.start.astimezone().strftime("%Y-%m-%d"),
            place=seg.anchor,
            start=seg.start.isoformat(),
            end=seg.end.isoformat(),
            minutes=int(round(seg.minutes)),
            confidence=seg.confidence,
            kind=seg.kind,
        )

    def _to_trip(self, seg: TripSeg, user: str) -> Trip:
        return Trip(
            id=_seg_id("t", user, seg.start),
            user=user,
            date=seg.start.astimezone().strftime("%Y-%m-%d"),
            start=seg.start.isoformat(),
            end=seg.end.isoformat(),
            from_place=seg.from_anchor,
            to_place=seg.to_anchor,
            distance_km=round(seg.distance_m / 1000.0, 2),
            duration_min=int(round(seg.minutes)),
            mode=seg.mode,
            mode_confidence=seg.mode_confidence,
            estimated=seg.estimated,
            distance_source="estimate",
        )

    # ---- 路径规划回填 ----

    def apply_routes(self, segments: Iterable[Any], *,
                     user: str = "A") -> dict:
        """把路径规划的结果**回填**到已经落盘的行程上。

        为什么用**时间窗**匹配，而不是按 id：
            id 是引擎生成的，宿主不认识；
            而「这一段路从几点到几点」两边都知道。
        为什么回填是必须的：
            引擎算的是「GPS 走过的折线」，
            而用户想知道的是「这条路有多长」——
            绕路、地铁、高架，只有路径规划知道。
        """
        trips = self.observations.trips(user, days=400, limit=2000)
        updated = 0
        unmatched = 0
        invalid = 0
        for seg in segments:
            if not isinstance(seg, dict):
                invalid += 1
                continue
            start = _parse_dt(seg.get("start"))
            end = _parse_dt(seg.get("end"))
            if start is None or end is None or end <= start:
                invalid += 1
                continue
            best: Trip | None = None
            best_ratio = 0.0
            for t in trips:
                ts = _parse_dt(t.start)
                te = _parse_dt(t.end)
                if ts is None or te is None or te <= ts:
                    continue
                overlap = (min(end, te) - max(start, ts)).total_seconds()
                span = min((end - start).total_seconds(),
                           (te - ts).total_seconds())
                if span <= 0:
                    continue
                ratio = overlap / span
                if ratio > best_ratio:
                    best_ratio = ratio
                    best = t
            if best is None or best_ratio < 0.6:
                unmatched += 1
                continue
            try:
                distance_km = float(seg.get("distance_km", 0.0) or 0.0)
                duration_min = int(float(seg.get("duration_min", 0) or 0))
            except (TypeError, ValueError):
                invalid += 1
                continue
            source = str(seg.get("source") or "route").lower()
            if source not in ("route", "estimate"):
                source = "route"
            if distance_km <= 0:
                invalid += 1
                continue
            best.distance_km = round(distance_km, 2)
            if duration_min > 0:
                best.duration_min = duration_min
            best.distance_source = source
            best.estimated = (source != "route")
            # **出行方式也一起回填**——
            # 路径规划那边知道这一段规划的是公交线路还是驾车路线，
            # 这比「从速度猜」准得多（速度分不出开车和坐公交）。
            # 所以：规划说公交就是公交，规划说驾车就是驾车；
            # 没给就不动它（宁可保留原来的猜测，也不乱改）。
            mode = str(seg.get("mode") or "").strip().lower()
            if mode in (MODE_WALK, MODE_BIKE, MODE_CAR, MODE_TRANSIT):
                best.mode = mode
                best.mode_confidence = 1.0
            self.observations.update_trip(best)
            updated += 1
        pending = sum(1 for t in trips if t.distance_source != "route")
        return {"updated": updated, "unmatched": unmatched,
                "invalid": invalid, "pending": pending}
