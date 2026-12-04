# -*- coding: utf-8 -*-
"""坐标与采集判定的回归探针。

跑法：
    python tools/check_geo.py

为什么要有它：
    定位判定是**静默出错**的那一类——
    判错了不会报错，只会让用户看到「你今天一直在家」
    （其实他在地铁上）或者「你开车开了 200 公里」（其实是走路）。
    这种错没人会来报障，所以只能自己盯着。

检查七件事：
    1. 坐标换算能往返还原（误差 < 1 厘米）
    2. 境外坐标**不加**偏移
    3. 认不出来的坐标系要报错（不猜）
    4. 站着不动 -> 判成一次停留
    5. 走路 / 开车 -> **不能**判成停留
    6. 出行方式判对（步行 / 骑行 / 开车），点不够时降级
    7. 同一批点报两次 -> 不会多出一段（幂等）
    8. 路径规划回填 -> 行程和当天的里程一起改对

退出码 0 = 通过，1 = 有问题。
"""

from __future__ import annotations

import math
import shutil
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tc.memory import geo  # noqa: E402
from tc.memory.collector import (  # noqa: E402
    LocationCollector, PointBuffer, RawPoint, segment,
)
from tc.memory.observation import (  # noqa: E402
    MODE_BIKE, MODE_CAR, MODE_UNKNOWN, MODE_WALK, ObservationStore,
)

BASE_TS = datetime(2026, 12, 4, 1, 0, 0, tzinfo=timezone.utc)

# 出发点（北京 somewhere），米 -> 度 的换算常数
LON0, LAT0 = 116.397, 39.908
M_PER_DEG_LAT = 111320.0
M_PER_DEG_LON = 111320.0 * math.cos(math.radians(LAT0))


def _jitter(i: int, salt: int = 0) -> tuple[float, float]:
    """确定性的「GPS 抖动」——不用 random，测试要可复现。"""
    a = math.sin(i * 12.9898 + salt * 78.233) * 43758.5453
    b = math.sin(i * 39.3468 + salt * 11.135) * 24634.6345
    return (a - math.floor(a) - 0.5) * 40.0, (b - math.floor(b) - 0.5) * 40.0


def walk_points(minutes: float, speed_mps: float, *,
                start: datetime = BASE_TS, interval_s: int = 20,
                jitter_m: float = 8.0, lon0: float = LON0,
                lat0: float = LAT0) -> list[dict]:
    """一段匀速移动的点。"""
    n = int(minutes * 60 / interval_s)
    out: list[dict] = []
    dist = 0.0
    for i in range(n):
        jx, jy = _jitter(i)
        out.append({
            "ts": (start + timedelta(seconds=i * interval_s)).isoformat(),
            "lon": lon0 + (dist + jx) / M_PER_DEG_LON,
            "lat": lat0 + jy / M_PER_DEG_LAT,
            "accuracy_m": 10.0,
            "speed_mps": speed_mps,
            "provider": "amap",
        })
        dist += speed_mps * interval_s
    return out


def idle_points(minutes: float, *, start: datetime = BASE_TS,
                interval_s: int = 20, jitter_m: float = 20.0,
                lon0: float = LON0, lat0: float = LAT0) -> list[dict]:
    """一段「站着不动」的点（带漂移）。"""
    n = int(minutes * 60 / interval_s)
    out: list[dict] = []
    for i in range(n):
        jx, jy = _jitter(i, salt=3)
        out.append({
            "ts": (start + timedelta(seconds=i * interval_s)).isoformat(),
            "lon": lon0 + jx / M_PER_DEG_LON,
            "lat": lat0 + jy / M_PER_DEG_LAT,
            "accuracy_m": 12.0,
            "speed_mps": 0.0,
            "provider": "amap",
        })
    return out


def _one(name: str, ok: bool, detail: str = "") -> bool:
    mark = "OK  " if ok else "FAIL"
    print(f"{mark} {name}" + (f"  —— {detail}" if detail else ""))
    return ok


# ---------- 1~3：坐标 ----------

def check_coordinates() -> bool:
    ok = True
    lon, lat = 116.397, 39.908
    g = geo.to_gcj02(lon, lat, geo.CS_WGS84)
    back = geo.gcj02_to_wgs84(*g)
    err = max(abs(back[0] - lon), abs(back[1] - lat))
    ok &= _one("WGS-84 -> GCJ-02 -> WGS-84 能往返还原",
               err < 1e-6, f"最大误差 {err:.2e} 度")

    b = geo.gcj02_to_bd09(lon, lat)
    back_b = geo.gcj02_to_bd09(*geo.bd09_to_gcj02(*b))
    err_b = max(abs(back_b[0] - b[0]), abs(back_b[1] - b[1]))
    ok &= _one("BD-09 -> GCJ-02 -> BD-09 能往返还原",
               err_b < 1e-6, f"最大误差 {err_b:.2e} 度")

    out_lon, out_lat = geo.to_gcj02(139.6917, 35.6895, geo.CS_WGS84)
    ok &= _one("境外坐标不加偏移",
               abs(out_lon - 139.6917) < 1e-9 and abs(out_lat - 35.6895) < 1e-9,
               f"得到 {out_lon:.6f},{out_lat:.6f}")

    try:
        geo.to_gcj02(lon, lat, "火星坐标系")
        ok &= _one("认不出来的坐标系要报错", False, "居然没报错")
    except ValueError:
        ok &= _one("认不出来的坐标系要报错", True)
    return ok


# ---------- 4~5：停留 ----------

def check_stays() -> bool:
    ok = True
    pts = [RawPoint(ts=BASE_TS + timedelta(seconds=i * 20),
                     lon=LON0 + _jitter(i, 3)[0] / M_PER_DEG_LON,
                     lat=LAT0 + _jitter(i, 3)[1] / M_PER_DEG_LAT,
                     accuracy_m=12.0, speed_mps=0.0)
           for i in range(int(20 * 60 / 20))]
    stays, trips = segment(pts, finalize=True)
    ok &= _one("站着不动 20 分钟 -> 判成一次停留",
               len(stays) == 1, f"得到 {len(stays)} 段")
    if stays:
        ok &= _one("停留时长在 20 分钟左右",
                   19.0 <= stays[0].minutes <= 21.0,
                   f"{stays[0].minutes:.1f} 分钟")
        ok &= _one("停留的置信度是 normal",
                   stays[0].confidence == "normal", stays[0].confidence)

    walker = [RawPoint(ts=BASE_TS + timedelta(seconds=i * 20),
                       lon=LON0 + (i * 20 * 1.4) / M_PER_DEG_LON,
                       lat=LAT0,
                       accuracy_m=10.0, speed_mps=1.4)
              for i in range(int(20 * 60 / 20))]
    stays_w, _ = segment(walker, finalize=True)
    ok &= _one("走路 20 分钟 -> 不该判成停留",
               len(stays_w) == 0, f"得到 {len(stays_w)} 段")

    driver = [RawPoint(ts=BASE_TS + timedelta(seconds=i * 20),
                       lon=LON0 + (i * 20 * 20.0) / M_PER_DEG_LON,
                       lat=LAT0,
                       accuracy_m=8.0, speed_mps=20.0)
              for i in range(int(30 * 60 / 20))]
    stays_d, _ = segment(driver, finalize=True)
    ok &= _one("开车 30 分钟 -> 不该判成停留",
               len(stays_d) == 0, f"得到 {len(stays_d)} 段")
    return ok


# ---------- 6：出行方式 ----------

def check_modes() -> bool:
    ok = True
    pts = idle_points(10)
    mover = walk_points(12, speed_mps=1.4,
                        start=BASE_TS + timedelta(minutes=10),
                        lon0=LON0)
    tail = idle_points(10, start=BASE_TS + timedelta(minutes=22),
                       lon0=LON0 + 12 * 60 * 1.4 / M_PER_DEG_LON)
    raw = [RawPoint(ts=_ts(p["ts"]), lon=p["lon"], lat=p["lat"],
                     accuracy_m=10.0, speed_mps=p["speed_mps"])
           for p in (pts + mover + tail)]
    stays, trips = segment(raw, finalize=True)
    ok &= _one("「静止 -> 走 -> 静止」切出一段行程",
               len(trips) == 1, f"得到 {len(trips)} 段")
    if trips:
        t = trips[0]
        ok &= _one("步行被判成 walk", t.mode == MODE_WALK,
                   f"{t.mode} 置信度 {t.mode_confidence}")
        ok &= _one("步行里程在 1 公里上下",
                   0.8 <= t.distance_m / 1000.0 <= 1.6,
                   f"{t.distance_m/1000.0:.2f} 公里")

    bike = walk_points(12, speed_mps=5.0,
                       start=BASE_TS + timedelta(minutes=10),
                       lon0=LON0)
    raw_b = [RawPoint(ts=_ts(p["ts"]), lon=p["lon"], lat=p["lat"],
                      accuracy_m=10.0, speed_mps=p["speed_mps"])
             for p in (pts + bike + tail)]
    _, trips_b = segment(raw_b, finalize=True)
    ok &= _one("骑行被判成 bike",
               bool(trips_b) and trips_b[0].mode == MODE_BIKE,
               trips_b[0].mode if trips_b else "没有行程")

    car = walk_points(12, speed_mps=20.0,
                      start=BASE_TS + timedelta(minutes=10),
                      lon0=LON0)
    raw_c = [RawPoint(ts=_ts(p["ts"]), lon=p["lon"], lat=p["lat"],
                      accuracy_m=8.0, speed_mps=p["speed_mps"])
             for p in (pts + car + tail)]
    _, trips_c = segment(raw_c, finalize=True)
    ok &= _one("开车被判成 car",
               bool(trips_c) and trips_c[0].mode == MODE_CAR,
               trips_c[0].mode if trips_c else "没有行程")
    ok &= _one("开车判定的置信度过了门槛",
               bool(trips_c) and trips_c[0].mode_confidence >= 0.7,
               f"{trips_c[0].mode_confidence:.2f}" if trips_c else "-")

    # 点不够 -> 降级成估算，置信度必须压在门槛以下
    few = [RawPoint(ts=BASE_TS + timedelta(seconds=i * 20),
                    lon=LON0 + (i * 20 * 20.0) / M_PER_DEG_LON,
                    lat=LAT0, accuracy_m=8.0, speed_mps=20.0)
           for i in range(5)]
    from tc.memory.collector import classify_mode
    from tc.memory.collector import _speeds
    mode, conf, est = classify_mode(few, _speeds(few))
    ok &= _one("点不够时降级成估算，且置信度压在门槛下",
               est and conf < 0.7, f"{mode} {conf} estimated={est}")
    return ok


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


# ---------- 7~8：落盘 / 幂等 / 回填 ----------

def check_store() -> bool:
    ok = True
    base = ROOT / ".tmp_tests"
    base.mkdir(parents=True, exist_ok=True)
    tmp = base / f"geo-{uuid.uuid4().hex[:8]}"
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        obs = ObservationStore(tmp / "obs")
        buf = PointBuffer(tmp / "geo")
        col = LocationCollector(obs, buf, ledger_root=tmp / "geo")
        now = BASE_TS + timedelta(hours=2)

        seq: list[dict] = []
        seq += idle_points(10)
        seq += walk_points(15, speed_mps=20.0,
                           start=BASE_TS + timedelta(minutes=10),
                           lon0=LON0)
        seq += idle_points(10, start=BASE_TS + timedelta(minutes=25),
                           lon0=LON0 + 15 * 60 * 20.0 / M_PER_DEG_LON)

        r1 = col.ingest(seq, user="A", now=now)
        ok &= _one("第一批点落出 1 段行程",
                   len(r1["trips"]) == 1, f"得到 {len(r1['trips'])} 段")
        ok &= _one("第一批点落出 2 段停留",
                   len(r1["stays"]) == 2, f"得到 {len(r1['stays'])} 段")

        r2 = col.ingest(seq, user="A", now=now)
        ok &= _one("重传的点被去重（缓冲不翻倍）",
                   r2["buffered"] == len(seq),
                   f"缓冲里有 {r2['buffered']} 个点，原始 {len(seq)} 个")
        ok &= _one("同一批点再报一次 -> 不多出段落（幂等）",
                   len(r2["trips"]) == 0 and len(r2["stays"]) == 0,
                   f"行程 {len(r2['trips'])} 停留 {len(r2['stays'])}")

        trips = obs.trips("A", days=400)
        ok &= _one("落盘的行程只有一条", len(trips) == 1, f"{len(trips)} 条")
        if trips:
            t = trips[0]
            ok &= _one("行程是开车", t.mode == MODE_CAR, t.mode)
            est_km = t.distance_km
            res = col.apply_routes([{
                "start": t.start, "end": t.end,
                "distance_km": 32.5, "duration_min": 17, "source": "route",
            }], user="A")
            ok &= _one("路径规划回填命中 1 段", res["updated"] == 1, str(res))
            trips2 = obs.trips("A", days=400)
            ok &= _one("回填后距离变成 32.5 公里",
                       abs(trips2[0].distance_km - 32.5) < 1e-6,
                       f"{trips2[0].distance_km}")
            ok &= _one("回填后标记成 route",
                       trips2[0].distance_source == "route",
                       trips2[0].distance_source)
            day = obs.daily("A", trips2[0].date)
            ok &= _one("当天的里程也跟着改（不是相加）",
                       day is not None and abs(day.driving_km - 32.5) < 0.05,
                       f"{day.driving_km if day else '-'}")
            ok &= _one("估算距离确实被替换了（不是两份）",
                       abs(est_km - 32.5) > 1.0, f"原来 {est_km}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return ok


def main() -> int:
    print("== 坐标换算 ==")
    a = check_coordinates()
    print("== 停留判定 ==")
    b = check_stays()
    print("== 出行方式 ==")
    c = check_modes()
    print("== 落盘 / 幂等 / 回填 ==")
    d = check_store()
    ok = a and b and c and d
    print("——")
    print("全部通过" if ok else "有问题")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
