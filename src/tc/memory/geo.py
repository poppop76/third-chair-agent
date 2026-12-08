# -*- coding: utf-8 -*-
"""坐标换算与地理计算。

**为什么这一层要自己写，不直接用地图 SDK 的换算**：

    1. 引擎是**唯一**知道数据落到哪里的人。三家 SDK 各自的坐标系
       换算各写各的，迟早有一家漏掉——而坐标偏了几百米，
       停留判定会整个错掉（「在家」被算成「在路上」）。
    2. 地图 SDK 只在 Android 上跑；这一层在设备域里，
       桌面端、单元测试、迁移校验都能用同一套。
    3. 换算是**纯函数**——没有网络、没有状态、没有 SDK 依赖，
       所以能被测到每一个边界（境外坐标不许被加偏移）。

**坐标系统一 GCJ-02**（国测局）：

    高德   原生 GCJ-02
    腾讯   原生 GCJ-02
    百度   原生 BD-09  -> 要转

    引擎内部、落盘、路径规划参数**一律 GCJ-02**。
    原始坐标不上云（既定决策），也不进记忆层——
    行程与停留只存**语义锚点**（见 observation.py）。
"""

from __future__ import annotations

import math

# ---------- 坐标系 ----------
CS_GCJ02 = "gcj02"      # 国测局（高德 / 腾讯原生）
CS_WGS84 = "wgs84"      # GPS 原始（GPS 芯片吐的）
CS_BD09 = "bd09"        # 百度原生

COORD_SYSTEMS = (CS_GCJ02, CS_WGS84, CS_BD09)

#: 引擎内部统一用的坐标系。
CANONICAL_CS = CS_GCJ02

# ---------- 判定阈值 ----------
#
# 为什么阈值集中在这里，而不是散在采集器里：
#     这些数字是**产品口径**（多大算「停留」、多快算「开车」），
#     改一个就要全链路对一遍。放在一个地方，
#     Android 侧要改的时候也只需要对这一张表。
#
# 为什么「停留」的半径是 150 米：
#     室内 GPS 漂移在 10~50 米；150 米能盖住漂移，
#     又不至于大到「在小区里走路」也算停留。
#     但**走路**本身每小时 5 公里，光靠半径判不出来——
#     所以停留还要过**时间**这一关（8 分钟），
#     而且要以「整段的空间散布」为准，不只是「离质心多近」。
STAY_RADIUS_M = 150.0
STAY_MIN_MINUTES = 8.0

# 多长时间才算「**到过一个地方**」（更短的是「临时有事耽搁」）。
#
# ## 为什么 8 分钟的门槛不够
#
# 8 分钟回答的是「他**停下来**了吗」——
# 等人、等红灯、接个电话、公交进站，全都会超过 8 分钟。
#
# 但「在路边停了 9 分钟」跟「在咖啡馆待了 9 分钟」是两回事：
# 前者是**临时有事耽搁**，后者是**到了一个地方**。
#
# 混在一起会有两个坏处：
#   1. 地图上多出一堆「去过的地方」，其实他哪也没去；
#   2. AI 会把「他在路边等了 9 分钟」说成「他去了 XX」——
#      这是**把临时停靠说成行程**，比不说更糟。
#
# 所以分两级：
#     8 ~ 20 分钟    临时停留（temporary）
#     >= 20 分钟     到过的地方（place）
STAY_PLACE_MIN_MINUTES = 20.0
#: 停留判定的滚动窗口（分钟）。只看最近这段时间的分布。
STAY_WINDOW_MINUTES = 10.0
#: 单次停留最长多久就切一段。防止「一整天没出门」变成一条巨 stay。
STAY_MAX_SPAN_MINUTES = 240.0

#: 精度差到多少算「坏点」。50 米是室内 + 城市峡谷的常见量级。
BAD_ACCURACY_M = 50.0
#: 坏点占比超过这个比例，这一段就降级成速度阈值法。
BAD_ACCURACY_RATIO = 0.30
#: 速度阈值（米/秒）。0.5 m/s ≈ 1.8 km/h，站着不动的那种速度。
LOW_SPEED_MPS = 0.5
#: 连续几个低速点算一次「疑似停留」。
LOW_SPEED_RUN = 5

#: 一段行程至少要移动这么多米才算「出行」（滤掉原地抖动）。
MIN_TRIP_DISTANCE_M = 200.0
#: 一段行程至少要这么久。
MIN_TRIP_MINUTES = 1.0

#: 出行方式的速度分档（km/h）。
MODE_P85_WALK_KMH = 7.0
MODE_P85_BIKE_KMH = 20.0
#: 少于这么多个点，就改用「位移 / 时间」估算（并标成估算）。
MODE_MIN_POINTS = 10

#: 采集断了多久，就把还开着的段落结算掉（别让「还在家」永远不落盘）。
FINALIZE_IDLE_MINUTES = 15.0

#: 直线距离 -> 实际路程的经验系数。
#:
#: 为什么要有：路不是直线。没有路径规划 API 时（断网 / 配额用完），
#: 只能拿直线距离乘一个系数顶一下，并**明确标成估算**。
#: 系数来自经验值，步行绕路最多（小路、门禁、绕行），
#: 驾车次之（高速是直线），骑行居中。
ROUTE_DETOUR_FACTOR = {
    "walk": 1.3,
    "bike": 1.2,
    "car": 1.4,
    "transit": 1.3,
    "unknown": 1.3,
}

# 克拉索夫斯基椭球
_A = 6378245.0
_EE = 0.00669342162296594323


def out_of_china(lon: float, lat: float) -> bool:
    """这个点在国测局坐标系的作用范围之外吗。

    境外（含港澳台之外的境外、以及公海）**不加偏移**——
    加了就是纯错。GPS 芯片在境外吐的就是 WGS-84。
    """
    return not (72.004 <= lon <= 137.8347 and 0.8293 <= lat <= 55.8271)


def _transform_lat(x: float, y: float) -> float:
    ret = (-100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y
           + 0.2 * math.sqrt(abs(x)))
    ret += (20.0 * math.sin(6.0 * x * math.pi)
            + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * math.pi)
            + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * math.pi)
            + 320.0 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lon(x: float, y: float) -> float:
    ret = (300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y
           + 0.1 * math.sqrt(abs(x)))
    ret += (20.0 * math.sin(6.0 * x * math.pi)
            + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * math.pi)
            + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * math.pi)
            + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return ret


def wgs84_to_gcj02(lon: float, lat: float) -> tuple[float, float]:
    """WGS-84（GPS 原始）-> GCJ-02。"""
    if out_of_china(lon, lat):
        return lon, lat
    dlat = _transform_lat(lon - 105.0, lat - 35.0)
    dlon = _transform_lon(lon - 105.0, lat - 35.0)
    radlat = lat / 180.0 * math.pi
    magic = math.sin(radlat)
    magic = 1 - _EE * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_A * (1 - _EE)) / (magic * sqrtmagic) * math.pi)
    dlon = (dlon * 180.0) / (_A / sqrtmagic * math.cos(radlat) * math.pi)
    return lon + dlon, lat + dlat


def gcj02_to_wgs84(lon: float, lat: float, *,
                   iterations: int = 8) -> tuple[float, float]:
    """GCJ-02 -> WGS-84。

    没有解析反函数，只能**迭代逼近**：
        正变换是「WGS + 偏移 = GCJ」，
        反过来就是解方程 ``wgs84_to_gcj02(x) == 目标``。
    用不动点迭代：算一次、差多少退多少、再算……
    差值小于 1e-9 度（约 0.1 毫米）就停。
    """
    if out_of_china(lon, lat):
        return lon, lat
    glon, glat = lon, lat
    wlon, wlat = lon, lat
    for _ in range(max(1, iterations)):
        calc_lon, calc_lat = wgs84_to_gcj02(wlon, wlat)
        err_lon = calc_lon - glon
        err_lat = calc_lat - glat
        wlon -= err_lon
        wlat -= err_lat
        if abs(err_lon) < 1e-9 and abs(err_lat) < 1e-9:
            break
    return wlon, wlat


def gcj02_to_bd09(lon: float, lat: float) -> tuple[float, float]:
    """GCJ-02 -> BD-09（百度）。"""
    x, y = lon, lat
    z = math.sqrt(x * x + y * y) + 0.00002 * math.sin(
        y * math.pi * 3000.0 / 180.0)
    theta = math.atan2(y, x) + 0.000003 * math.cos(
        x * math.pi * 3000.0 / 180.0)
    return z * math.cos(theta) + 0.0065, z * math.sin(theta) + 0.006


def bd09_to_gcj02(lon: float, lat: float) -> tuple[float, float]:
    """BD-09（百度）-> GCJ-02。"""
    x, y = lon - 0.0065, lat - 0.006
    z = math.sqrt(x * x + y * y) - 0.00002 * math.sin(
        y * math.pi * 3000.0 / 180.0)
    theta = math.atan2(y, x) - 0.000003 * math.cos(
        x * math.pi * 3000.0 / 180.0)
    return z * math.cos(theta), z * math.sin(theta)


def to_gcj02(lon: float, lat: float, coord_system: str) -> tuple[float, float]:
    """任意已知坐标系 -> GCJ-02。

    认不出来的坐标系**不猜**：原样返回，让调用方去报错。
    猜错一次，所有下游数据都错，而且很难查。
    """
    cs = (coord_system or CANONICAL_CS).strip().lower()
    if cs == CS_GCJ02:
        return lon, lat
    if cs == CS_WGS84:
        return wgs84_to_gcj02(lon, lat)
    if cs == CS_BD09:
        return bd09_to_gcj02(lon, lat)
    raise ValueError(f"不认识的坐标系: {coord_system!r}")


# 地球平均半径（米，IUGG）
EARTH_RADIUS_M = 6371008.8


def haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """两点之间的球面距离（米）。"""
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = (math.sin(dp / 2.0) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2)
    return 2.0 * EARTH_RADIUS_M * math.asin(math.sqrt(min(1.0, a)))


def path_length_m(points: list[tuple[float, float]]) -> float:
    """一串点的累计路程（米）。少于两个点就是 0。"""
    total = 0.0
    for i in range(1, len(points)):
        total += haversine_m(points[i - 1][0], points[i - 1][1],
                             points[i][0], points[i][1])
    return total


def percentile(values: list[float], q: float) -> float:
    """百分位数（线性插值）。

    要 p85 而不是 p50 或最大值：
        中位数会被「停下来等红灯」拖低；
        最大值会被一个跳点的定位误差带飞。
    """
    if not values:
        return 0.0
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    q = min(1.0, max(0.0, q))
    pos = q * (len(xs) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return xs[lo]
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def centroid(points: list[tuple[float, float]]) -> tuple[float, float]:
    """一串点的质心（经纬度直接取算术平均）。

    为什么经纬度可以直接平均：
        一屏之内的经纬度差是**小角度**，在这个尺度上
        经度每度的距离处处近似相等，所以算术平均 ≈ 几何平均。
        （跨洲那种尺度才需要先投影，那是另一回事。）
    """
    if not points:
        return 0.0, 0.0
    lon = sum(p[0] for p in points) / len(points)
    lat = sum(p[1] for p in points) / len(points)
    return lon, lat


def detour_distance_m(straight_m: float, mode: str) -> float:
    """直线距离 -> 估算路程（乘经验系数）。"""
    factor = ROUTE_DETOUR_FACTOR.get(mode or "unknown",
                                    ROUTE_DETOUR_FACTOR["unknown"])
    return straight_m * factor
