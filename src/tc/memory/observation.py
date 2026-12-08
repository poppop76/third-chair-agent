# -*- coding: utf-8 -*-
"""设备观察层：行程、里程、作息。

这不是记忆，是**观察**：
    记忆是「人说过的话」，观察是「设备看到的事」。
    两者可见性、生命周期、敏感度都不同，所以另起一层。

三条规矩（写死在模块里，不是写在文档里）：

1. **不存坐标。**
   这个模块的输入里**没有经纬度**。
   采集器在外面把坐标算成「行程」再交给它：
       起点锚点 -> 终点锚点、距离、方式、时长
   锚点是**语义**（「家」「公司」「TA 家」），不是**地理**。
   好处不只是省磁盘：坐标能还原你的全部生活，
   锚点只能说明「从家到公司」。
   真要还原，得同时拿到坐标**和**一份「家在哪」的地图——
   后者才是真正危险的东西，而这一层永远拿不到。

2. **不确定就不说。**
   交通方式判不准（mode_confidence 低）就记成 unknown，
   后面所有话术都不许说「你今天开车了」。
   理由跟「不下关系判断」是同一条纪律：
   **一个猜错的事实，比没有事实更伤信任。**

3. **默认不出设备。**
   位置数据比对话内容敏感一个量级。
   所以它的传递策略是 none（不传），
   而且它的生命周期比对话短得多。

为什么值得做（三个用途，价值递减）：
    a. **语境**——「我到了」这句话，AI 知道今天开了 45 分钟。
       最实在，也最不吓人。
    b. **关怀**——连续开了两小时 -> 「先歇会儿吧」。
       这是「像小爱同学」的部分，但它跟关系无关。
    c. **表达**——用户开了 180 公里去见一个人，
       AI 知道他为这件事花了多少 -> 能帮他把心意说得更好。
       这才是本产品真正的技能：**帮用户把心意翻译成对方能接收的话**。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..infra.atomicio import atomic_write_json

# ---------- 交通方式 ----------
MODE_CAR = "car"
MODE_TRANSIT = "transit"
MODE_BIKE = "bike"
MODE_WALK = "walk"
MODE_UNKNOWN = "unknown"

MODES = (MODE_CAR, MODE_TRANSIT, MODE_BIKE, MODE_WALK, MODE_UNKNOWN)

# 出行方式的**说法**。
#
# 「开车」这个说法太肯定了：速度只分得出「走路 / 骑车 / 坐车」，
# 分不出「自己开 / 坐公交 / 坐地铁」——三者在速度上几乎一样。
# 分不出来的时候**不猜**：统称「坐车」。
#
# 只有路径规划那边能给出更细的答案（它规划的是公交线路还是驾车路线），
# 那时候才说「坐公交」。
MODE_LABELS = {
    MODE_CAR: "坐车",
    MODE_TRANSIT: "坐公交",
    MODE_BIKE: "骑车",
    MODE_WALK: "步行",
    MODE_UNKNOWN: "出行方式不明",
}

# 交通方式判定的置信度门槛：低于它就只说「出门了」，不说「开车」。
#
# 为什么要有门槛：
#     「今天开了 128 公里」如果是走路，那是一句事实性谎言。
#     一个猜错的事实，比没有事实更伤信任——
#     用户会开始怀疑 AI 说的每一句话。
MODE_CONFIDENCE_FLOOR = 0.7

# ---------- 共享的四个小权限 ----------
#
# 为什么要有小权限（大开关下面再分）：
#     「共享定位数据」这一个大开关没法回答用户真正的问题——
#     **共享哪一部分**。
#     而不同部分的性质不一样。
#
# 分级（判据只有一条：**对方看你的移动能不能自己看出来**）：
#
#   冗余级：里程、出行次数、停留时长、作息
#       对方自己看移动就能看出来，所以共享它买到的是
#       **「不用问」**，不是「不知道」。
#       不危险，但**没有信息增量**——
#       所以 AI 拿到它只能用来**调整语气与提议**，
#       **不能当成「我刚发现的事」讲出来**
#       （B 的反应要么是「我早知道了」，要么是「你怎么知道」，都是负面的）。
#
#   不可还原级：地点锚点
#       对方看移动**也能**看出地点，所以它同样是冗余的——
#       但它多了一样东西：**住址级别的行踪视野**。
#       这不是「冗余」，是「新增了一种能力」，
#       而这种能力该不该给，只能由用户自己决定。
#       所以它**单独一个开关，默认关**。
#
SHARE_MILEAGE = "mileage"      # 里程 + 出行次数
SHARE_STAYS = "stays"          # 停留时长（不含锚点）
SHARE_SCHEDULE = "schedule"    # 作息：几点出门、几点到家
SHARE_PLACES = "places"        # 地点锚点（**不可还原级，默认关**）

SHARE_FIELDS = (SHARE_MILEAGE, SHARE_STAYS, SHARE_SCHEDULE, SHARE_PLACES)

# 冗余级：默认开（无增量但也无害，且用户愿意共享就是想少问一句）
SHARE_FIELDS_DEFAULT = (SHARE_MILEAGE, SHARE_STAYS, SHARE_SCHEDULE)

SHARE_FIELD_LABELS = {
    SHARE_MILEAGE: "里程与出行次数",
    SHARE_STAYS: "停留时长（不含地点）",
    SHARE_SCHEDULE: "作息（几点出门、几点到家）",
    SHARE_PLACES: "地点（家 / 公司 / TA 家）",
}

# ---------- 生命周期 ----------
# 行程明细：30 天。行程是「刚刚发生的事」，过期了没有价值。
TRIP_TTL_DAYS = 30
# 日聚合：400 天。里程里程碑、作息规律要用到跨季度。
DAILY_TTL_DAYS = 400


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


@dataclass
class Trip:
    """一次行程。

    字段里**没有坐标**——只有语义锚点（见模块注释的规矩一）。
    """

    id: str = ""
    user: str = ""
    date: str = ""            # YYYY-MM-DD
    start: str = ""           # ISO
    end: str = ""
    from_place: str = ""      # 语义锚点：home / work / other / ""
    to_place: str = ""
    distance_km: float = 0.0
    duration_min: int = 0
    mode: str = MODE_UNKNOWN
    mode_confidence: float = 0.0
    # 距离是「算出来的」还是「问地图 API 问出来的」。
    # 引擎算的是 GPS 折线（估算），真实路网距离只有路径规划知道。
    distance_source: str = "estimate"
    # 出行方式是**估**出来的（点不够 / 精度差）。
    # 估算的结果一律压在置信度门槛以下，不许对外当成事实说。
    estimated: bool = False

    @property
    def mode_known(self) -> bool:
        """交通方式够不够格被说出来。"""
        return (self.mode in (MODE_CAR, MODE_TRANSIT, MODE_BIKE, MODE_WALK)
                and self.mode_confidence >= MODE_CONFIDENCE_FLOOR)

    def to_json(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_json(d: dict) -> "Trip":
        return Trip(
            id=str(d.get("id", "")),
            user=str(d.get("user", "")),
            date=str(d.get("date", "")),
            start=str(d.get("start", "")),
            end=str(d.get("end", "")),
            from_place=str(d.get("from_place", "")),
            to_place=str(d.get("to_place", "")),
            distance_km=float(d.get("distance_km", 0.0) or 0.0),
            duration_min=int(d.get("duration_min", 0) or 0),
            mode=str(d.get("mode", MODE_UNKNOWN)),
            mode_confidence=float(d.get("mode_confidence", 0.0) or 0.0),
            distance_source=str(d.get("distance_source", "estimate")
                                or "estimate"),
            estimated=bool(d.get("estimated", False)),
        )


@dataclass
class Stay:
    """一段停留（在某个地方待了多久）。

    **本地层带锚点，共享层不带。**

    为什么这么分（第 16 章的采集粒度）：
        停留时序的敏感度不在「停留」本身，
        在**「停留 × 地点」的组合**——
        行程已经说了「从家到公司」，
        再叠上「在公司待了 8 小时」，
        合起来就是一整天的行踪。
        但停留**时长**本身是安全的：
        「今天有 6 个小时一直在一个地方」足够支撑
        「你今天是不是在公司待了很久」这类关怀，
        而且**不能定位**。

        所以：本地存全的（锚点 + 时长），
        共享只给时长。这跟 self_setback 的降级是同一条原则。
    """

    id: str = ""
    user: str = ""
    date: str = ""
    place: str = ""        # 语义锚点（**共享层不带**）
    start: str = ""
    end: str = ""
    minutes: int = 0
    # normal = 几何判定；low = 精度太差，只能靠速度阈值凑出来的。
    # 「凑出来的」不等于「假的」，但界面和模型都要知道它弱。
    confidence: str = "normal"
    # place     = 到过的地方（待够 geo.STAY_PLACE_MIN_MINUTES）
    # temporary = 临时停留（8~20 分钟：等人、等红灯、临时有事耽搁）
    #
    # 为什么还要分这一级：8 分钟只回答「他停下来了没有」。
    # 把临时停靠当成「去过的地方」，界面上会多出一堆假地点，
    # 模型也会把「他在路边等了 9 分钟」说成「他去了 XX」。
    kind: str = "place"

    def to_json(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_json(d: dict) -> "Stay":
        return Stay(
            id=str(d.get("id", "")),
            user=str(d.get("user", "")),
            date=str(d.get("date", "")),
            place=str(d.get("place", "")),
            start=str(d.get("start", "")),
            end=str(d.get("end", "")),
            minutes=int(d.get("minutes", 0) or 0),
            confidence=str(d.get("confidence", "normal") or "normal"),
            kind=str(d.get("kind", "place") or "place"),
        )


@dataclass
class Daily:
    """一天的聚合。"""

    user: str = ""
    date: str = ""
    driving_km: float = 0.0
    trips: int = 0             # 行程**段**数（home->work 算一段）
    outings: int = 0          # 出门**次数**（从家出发算一次）
    out_at: str = ""           # 第一次出门
    home_at: str = ""          # 最后一次到家
    longest_drive_min: int = 0
    longest_stay_min: int = 0     # 最长的一段停留
    stays: int = 0                # 停留段数（全部，含临时停留）
    place_stays: int = 0          # 其中「到过的地方」的次数
    temporary_stays: int = 0      # 其中「临时停留」的次数
    places: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_json(d: dict) -> "Daily":
        return Daily(
            user=str(d.get("user", "")),
            date=str(d.get("date", "")),
            driving_km=float(d.get("driving_km", 0.0) or 0.0),
            trips=int(d.get("trips", 0) or 0),
            outings=int(d.get("outings", 0) or 0),
            out_at=str(d.get("out_at", "")),
            home_at=str(d.get("home_at", "")),
            longest_drive_min=int(d.get("longest_drive_min", 0) or 0),
            longest_stay_min=int(d.get("longest_stay_min", 0) or 0),
            stays=int(d.get("stays", 0) or 0),
            place_stays=int(d.get("place_stays", 0) or 0),
            temporary_stays=int(d.get("temporary_stays", 0) or 0),
            places=[str(p) for p in (d.get("places") or [])],
        )


def synthetic_day(*, date: str = "", user: str = "A",
                   commute_km: float = 28.0, trips: int = 4,
                   driving_km: float = 128.4, out_at: str = "08:12",
                   home_at: str = "22:10", longest_min: int = 52,
                   places: tuple[str, ...] = ("home", "work")
                   ) -> tuple[list[Trip], Daily]:
    """造一天的**合成**观测数据。

    为什么需要它：
        采集器要真机才有（立项书 16.8 的 P2/P3），
        但 **AI 模块只负责读取**——
        所以 AI 侧的行为（什么时候用、怎么讲、数字轻不轻）
        **完全可以用合成数据先测出来**。

        这是「采集在系统层、AI 只读」这个架构边界带来的红利：
        不用等手机，先把 AI 那半边做扎实。

    数据要**像真的**：不是随机的数，是有形状的
    （早出门、晚回家、单程较长、中间出去过一趟）。
    因为模型对数据的反应也会被数据的形状影响。
    """
    date = date or _today()
    out: list[Trip] = []
    legs = [
        ("08:12", "08:41", "home", "work", commute_km, 29),
        ("12:20", "12:55", "work", "other", commute_km * 0.4, 35),
        ("18:10", "18:36", "other", "home", commute_km * 0.6, 26),
        ("20:05", "20:48", "home", "other", commute_km * 0.5, 43),
    ]
    for i, (st, en, a, b, km, mins) in enumerate(legs[:max(0, trips)]):
        out.append(Trip(
            user=user, date=date,
            start=f"{date}T{st}:00", end=f"{date}T{en}:00",
            from_place=a, to_place=b,
            distance_km=round(km, 1), duration_min=mins,
            mode=MODE_CAR, mode_confidence=0.93))
    # 出门次数 = 从「家」出发的次数。
    #
    # 为什么必须单独算：合成数据里 4 段行程其实是**出门 2 次**
    # （家->公司->别处->家 是同一次出门）。
    # 探针实测照到过模型说「跑了四趟」——它把**段数**当成了**次数**。
    outings = len([t for t in out if t.from_place == "home"])
    if driving_km:
        # 里程与行程对不上时，以里程为准（用户实际开的）。
        d = Daily(user=user, date=date, driving_km=driving_km, trips=len(out),
                  outings=outings, out_at=out_at, home_at=home_at,
                  longest_drive_min=longest_min, places=list(places))
    else:
        d = Daily(user=user, date=date, trips=len(out), outings=outings,
                  out_at=out_at, home_at=home_at,
                  longest_drive_min=longest_min, places=list(places))
    return out, d


class ObservationStore:
    """设备观察的存储（按人分目录，按月一个文件）。

    布局：
        memories/observations/private/A/2026-11.json
        memories/observations/private/B/2026-11.json

    **没有 shared。**
    行程永远不共享——要共享走的是别的机制（用户显式发起），
    不靠「顺手放进共享层」。
    """

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root is not None else None
        self._mem: dict[str, dict[str, Any]] = {}
        # 共享给谁（"B" / None）。**只有用户自己打开开关才有值。**
        #
        # 共享的是**哪些字段**：见上面的 SHARE_* 常量。
        # 关键的一条：**地点锚点（places）默认不共享**——
        # 它不是冗余，是「新增住址级别的行踪视野」。
        self.shared_user: str | None = None
        self.shared_fields: set[str] = set(SHARE_FIELDS_DEFAULT)
        if self.root is not None:
            self.root.mkdir(parents=True, exist_ok=True)

    # ---------- 存取 ----------
    def _scope_dir(self, user: str) -> Path:
        assert self.root is not None
        # 私密层只有一个：private/<owner>。
        return self.root / "private" / user

    def _shared_dir(self) -> Path:
        assert self.root is not None
        return self.root / "shared"

    def _month_file(self, user: str, month: str) -> Path:
        return self._scope_dir(user) / f"{month}.json"

    def _load(self, user: str, month: str) -> dict:
        if self.root is None:
            return self._mem.setdefault(user, {}).setdefault(month, {})
        f = self._month_file(user, month)
        if not f.exists():
            return {}
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save(self, user: str, month: str, data: dict) -> None:
        if self.root is None:
            self._mem.setdefault(user, {})[month] = data
            return
        d = self._scope_dir(user)
        d.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self._month_file(user, month), data)

    @staticmethod
    def _month_of(date: str) -> str:
        return (date or _today())[:7]

    # ---------- 写入 ----------
    def add_day(self, day: Daily) -> Daily:
        """直接写一天的聚合（合成数据用）。"""
        return self.set_daily(day)

    def add_trip(self, trip: Trip) -> Trip:
        if not trip.id:
            trip.id = "t_" + uuid.uuid4().hex[:10]
        if not trip.date:
            trip.date = (trip.start or _now().isoformat())[:10]
        month = self._month_of(trip.date)
        data = self._load(trip.user, month)
        trips = list(data.get("trips") or [])
        trips.append(trip.to_json())
        data["trips"] = trips
        self._save(trip.user, month, data)
        self._roll_daily(trip)
        # 共享的**行程段**（地图要画的东西）。
        #
        # 为什么单独写：共享层原本只有日聚合（里程、出行次数…），
        # 那样对方**画不出地图**——只有数字，没有「从哪到哪」。
        # 而地图是这一层最有用的呈现（见第 16.5 节）：
        # 一整天的行程、每一段多少距离。
        # 段里带起终点锚点，所以它归 `places` 那一档。
        if self.shared_user and SHARE_PLACES in self.shared_fields:
            self._share_trip(trip)
        # 共享**不在这里做**——见 set_daily。
        # 理由：共享层必须是**本地日聚合的投影**，
        # 如果它自己累加，就会和本地对不上
        # （实测踩到过：共享说 70 公里、本地说 128 公里，
        #  同一个人的两个视图数字不一致）。
        return trip

    def update_trip(self, trip: Trip) -> Trip:
        """按 id **覆盖**一段行程，并把差额并进当天的聚合。

        为什么需要覆盖写：
            行程先落盘的是「GPS 折线算出来的距离」（估算），
            路径规划回来之后才知道真实路网距离。
            这时候不能**再加**一段——那会变成「同一段路算了两遍」。
            只能覆盖，然后把差额修正到当天的聚合里。

        为什么不用「整天的聚合按行程重算」：
            日聚合里有些字段（里程）来自行程，但**不是**行程的简单和
            （实际开的车比折线里程长）。重算会把这些覆盖掉。
            所以这里只修正**差额**——改动最小，也不会碰别人的数。
        """
        month = self._month_of(trip.date)
        data = self._load(trip.user, month)
        trips = list(data.get("trips") or [])
        old: Trip | None = None
        for i, raw in enumerate(trips):
            if str(raw.get("id", "")) == trip.id:
                old = Trip.from_json(raw)
                trips[i] = trip.to_json()
                break
        if old is None:
            data["trips"] = trips
            self._save(trip.user, month, data)
            return self.add_trip(trip)
        data["trips"] = trips
        self._save(trip.user, month, data)

        day = self.daily(trip.user, trip.date) or Daily(
            user=trip.user, date=trip.date)
        old_km = old.distance_km if (old.mode_known
                                     and old.mode == MODE_CAR) else 0.0
        new_km = trip.distance_km if (trip.mode_known
                                      and trip.mode == MODE_CAR) else 0.0
        day.driving_km = round(max(0.0, day.driving_km - old_km + new_km), 1)
        # 最长一段开车：按当天所有开车行程重算（新的可能更长也更短）
        car_durations = [
            t.duration_min for t in self._day_trips(trip.user, trip.date)
            if t.mode_known and t.mode == MODE_CAR
        ]
        if car_durations:
            day.longest_drive_min = max(car_durations)
        self.set_daily(day)
        if self.shared_user and SHARE_PLACES in self.shared_fields:
            self._share_trip(trip)
        return trip

    def _day_trips(self, user: str, date: str) -> list[Trip]:
        """某一天的行程（从月文件里直接取，不受「最近 N 天」限制）。"""
        data = self._load(user, self._month_of(date))
        out: list[Trip] = []
        for raw in (data.get("trips") or []):
            t = Trip.from_json(raw)
            if t.date == date:
                out.append(t)
        return out

    def _roll_daily(self, trip: Trip) -> None:
        """把行程并进当天的聚合。"""
        day = self.daily(trip.user, trip.date) or Daily(user=trip.user,
                                                        date=trip.date)
        day.trips += 1
        # 出门次数：从「家」出发算一次。
        #
        # 为什么要单独算一个数：
        #     「四段行程」不等于「四个来回」。
        #     把段数当次数说，模型就会说「跑了四个来回」——
        #     那是自己归纳出来的，没有依据。
        if trip.from_place == "home":
            day.outings += 1
        if trip.mode_known and trip.mode == MODE_CAR:
            day.driving_km = round(day.driving_km + trip.distance_km, 1)
        if trip.mode_known and trip.mode == MODE_CAR:
            day.longest_drive_min = max(day.longest_drive_min,
                                        trip.duration_min)
        for p in (trip.from_place, trip.to_place):
            if p and p not in day.places:
                day.places.append(p)
        if trip.start and (not day.out_at or trip.start < day.out_at):
            day.out_at = trip.start
        if trip.end and (not day.home_at or trip.end > day.home_at):
            day.home_at = trip.end
        self.set_daily(day)

    def _share_trip(self, trip: Trip) -> dict:
        """共享一段行程（地图要画的东西）。

        带起终点锚点、**每段距离**、时长与时段。
        落在 `places` 那一档——地图就是「地点」这一档的产出。
        """
        seg = {
            "id": trip.id,
            "user": self.shared_user or trip.user,
            "date": trip.date,
            "from": trip.from_place,
            "to": trip.to_place,
            "km": trip.distance_km,
            "minutes": trip.duration_min,
            "mode": trip.mode if trip.mode_known else MODE_UNKNOWN,
            "start": trip.start,
            "end": trip.end,
        }
        if self.root is None:
            self._mem.setdefault("shared", {}).setdefault("segs", {})[
                trip.id] = seg
        else:
            d = self._shared_dir()
            d.mkdir(parents=True, exist_ok=True)
            atomic_write_json(d / f"seg_{trip.id}.json", seg)
        return seg

    def shared_segments(self, *, days: int = 7) -> list[dict]:
        """共享层里的行程段（对方地图上要画的）。"""
        if self.root is None:
            raw = (self._mem.get("shared") or {}).get("segs") or {}
            items = list(raw.values())
        else:
            d = self._shared_dir()
            items = []
            if d.exists():
                for f in sorted(d.glob("seg_*.json"), reverse=True)[:200]:
                    try:
                        items.append(json.loads(f.read_text(encoding="utf-8"))) 
                    except Exception:
                        continue
        items.sort(key=lambda x: str(x.get("start", "")), reverse=True)
        return items[:days * 12]

    def shared_map(self, *, date: str = "", days: int = 7) -> dict:
        """对方地图上要画的：**全天**行程段 + 停留点。

        date 给了就只看那一天（界面上通常一次画一天）。
        """
        segs = []
        for s in self.shared_segments(days=days):
            if date and str(s.get("date", "")) != date:
                continue
            if not (s.get("from") or s.get("to")):
                continue
            segs.append({"from": s.get("from", ""), "to": s.get("to", ""),
                         "km": s.get("km", 0.0),
                         "minutes": s.get("minutes", 0),
                         "mode": s.get("mode", MODE_UNKNOWN),
                         "start": s.get("start", ""), "end": s.get("end", "")})
        stays = [{"place": s.place, "minutes": s.minutes,
                  "start": s.start, "end": s.end}
                 for s in self.shared_stays(limit=days * 12)
                 if s.place and (not date or s.date == date)]
        if not segs and not stays:
            return {}
        return {"segments": segs, "stays": stays}

    def _share_daily(self, user: str, date: str) -> Daily | None:
        """把当天的**聚合值**写到共享层（锚点不带）。

        为什么共享的是聚合值而不是行程：
            行程带起点终点；对方拿到「从家到公司」就能推出住址。
            聚合值只说明「TA 今天开了 128 公里、6 次出门、22:10 到家」，
            这正是「共享行程」这个功能在健身 App 里的样子——
            明着的数据，不是 AI 包装过的暗示。
        """
        day = self.daily(user, date)
        if day is None:
            return None
        want = self.shared_fields
        shared = Daily(
            user=self.shared_user or user, date=day.date,
            driving_km=day.driving_km if SHARE_MILEAGE in want else 0.0,
            trips=day.trips if SHARE_MILEAGE in want else 0,
            outings=day.outings if SHARE_MILEAGE in want else 0,
            out_at=day.out_at if SHARE_SCHEDULE in want else "",
            home_at=day.home_at if SHARE_SCHEDULE in want else "",
            longest_drive_min=(day.longest_drive_min
                               if SHARE_MILEAGE in want else 0),
            longest_stay_min=(day.longest_stay_min
                              if SHARE_STAYS in want else 0),
            stays=day.stays if SHARE_STAYS in want else 0,
            # 地点锚点：**只有「地点」那个小开关开着才带**。
            places=list(day.places) if SHARE_PLACES in want else [])
        if self.root is None:
            self._mem.setdefault("shared", {})[day.date] = shared.to_json()
        else:
            d = self._shared_dir()
            d.mkdir(parents=True, exist_ok=True)
            f = d / f"{day.date}.json"
            atomic_write_json(f, shared.to_json())
        return shared

    def shared_days(self, *, limit: int = 7) -> list[Daily]:
        """共享层里的聚合值（对方看到的那些）。"""
        if self.root is None:
            data = self._mem.get("shared", {})
            out = [Daily.from_json(v) for v in data.values()]
        else:
            d = self._shared_dir()
            out = []
            if d.exists():
                for f in sorted(d.glob("*.json"), reverse=True)[:limit]:
                    try:
                        out.append(Daily.from_json(
                            json.loads(f.read_text(encoding="utf-8"))))
                    except Exception:
                        continue
        out.sort(key=lambda x: x.date, reverse=True)
        return out[:limit]

    def add_stay(self, stay: Stay) -> Stay:
        """记一段停留。

        共享层写的是**同一个时段的时长，没有锚点**——
        这是「本地存全、共享只给时长」那条规则的落点。
        """
        if not stay.id:
            stay.id = "s_" + uuid.uuid4().hex[:10]
        if not stay.date:
            stay.date = (stay.start or _now().isoformat())[:10]
        month = self._month_of(stay.date)
        data = self._load(stay.user, month)
        stays = list(data.get("stays") or [])
        stays.append(stay.to_json())
        data["stays"] = stays
        self._save(stay.user, month, data)
        day = self.daily(stay.user, stay.date) or Daily(
            user=stay.user, date=stay.date)
        day.stays += 1
        # 分开记：到过的地方和临时停留是两回事，
        # 混在一个数里就看不出「他今天去了几个地方」。
        if stay.kind == "temporary":
            day.temporary_stays += 1
        else:
            day.place_stays += 1
        day.longest_stay_min = max(day.longest_stay_min, stay.minutes)
        if stay.place and stay.place not in day.places:
            day.places.append(stay.place)
        self.set_daily(day)
        if self.shared_user and SHARE_STAYS in self.shared_fields:
            self._share_stay(stay)
        return stay

    def _share_stay(self, stay: Stay) -> Stay:
        """共享层：同一个时段，**没有锚点**。"""
        shared = Stay(id=stay.id, user=self.shared_user or stay.user,
                      date=stay.date,
                      place=(stay.place
                             if SHARE_PLACES in self.shared_fields else ""),
                      start=stay.start, end=stay.end,
                      minutes=stay.minutes,
                      kind=stay.kind)
        if self.root is None:
            self._mem.setdefault("shared", {}).setdefault("stays", {})[
                stay.id] = shared.to_json()
        else:
            d = self._shared_dir()
            d.mkdir(parents=True, exist_ok=True)
            atomic_write_json(d / f"stay_{stay.id}.json", shared.to_json())
        return shared

    def stays(self, user: str, *, days: int = 7,
              limit: int = 50) -> list[Stay]:
        """最近 days 天的停留（本地层，带锚点）。"""
        cutoff = (_now() - timedelta(days=max(0, days))).date()
        out: list[Stay] = []
        for _month, data in self._months(user):
            for d in (data.get("stays") or []):
                st = Stay.from_json(d)
                try:
                    if datetime.fromisoformat(st.date).date() < cutoff:
                        continue
                except Exception:
                    continue
                out.append(st)
        out.sort(key=lambda x: x.start or "", reverse=True)
        return out[:limit]

    def shared_stays(self, *, limit: int = 20) -> list[Stay]:
        """共享层的停留（**没有锚点**）。"""
        if self.root is None:
            raw = (self._mem.get("shared") or {}).get("stays") or {}
            out = [Stay.from_json(v) for v in raw.values()]
        else:
            d = self._shared_dir()
            out = []
            if d.exists():
                for f in sorted(d.glob("stay_*.json"), reverse=True)[:limit]:
                    try:
                        out.append(Stay.from_json(
                            json.loads(f.read_text(encoding="utf-8"))))
                    except Exception:
                        continue
        out.sort(key=lambda x: x.start or "", reverse=True)
        return out[:limit]

    def set_daily(self, day: Daily) -> Daily:
        """写一天的聚合——**共享层在这里同步**。

        为什么共享挂在写聚合上，而不是挂在写行程上：
            共享层必须是**本地日聚合的投影**。
            如果它自己累加，就会和本地对不上
            （实测踩到过：共享说 70 公里、本地说 128 公里——
            同一个人的两个视图数字不一致，那是最难查的一类错）。
        """
        month = self._month_of(day.date)
        data = self._load(day.user, month)
        days = dict(data.get("days") or {})
        days[day.date] = day.to_json()
        data["days"] = days
        self._save(day.user, month, data)
        if self.shared_user:
            self._share_daily(day.user, day.date)
        return day

    # ---------- 读取 ----------
    def trips(self, user: str, *, days: int = 7,
              limit: int = 50) -> list[Trip]:
        """最近 days 天的行程（新的在前）。"""
        cutoff = (_now() - timedelta(days=max(0, days))).date()
        out: list[Trip] = []
        for month, data in self._months(user):
            for d in (data.get("trips") or []):
                t = Trip.from_json(d)
                try:
                    if datetime.fromisoformat(t.date).date() < cutoff:
                        continue
                except Exception:
                    continue
                out.append(t)
        out.sort(key=lambda t: t.start or "", reverse=True)
        return out[:limit]

    def daily(self, user: str, date: str | None = None) -> Daily | None:
        date = date or _today()
        data = self._load(user, self._month_of(date))
        d = (data.get("days") or {}).get(date)
        return Daily.from_json(d) if d else None

    def days(self, user: str, *, limit: int = 14) -> list[Daily]:
        out: list[Daily] = []
        for _month, data in self._months(user):
            for d in (data.get("days") or {}).values():
                out.append(Daily.from_json(d))
        out.sort(key=lambda x: x.date, reverse=True)
        return out[:limit]

    def _months(self, user: str):
        if self.root is None:
            return [(m, d) for m, d in sorted(self._mem.get(user, {}).items(),
                                              reverse=True)]
        d = self._scope_dir(user)
        if not d.exists():
            return []
        out = []
        for f in sorted(d.glob("*.json"), reverse=True):
            try:
                out.append((f.stem, json.loads(f.read_text(encoding="utf-8"))))
            except Exception:
                continue
        return out

    def shared_view(self, *, days: int = 7) -> dict:
        """共享层给别人看的视图（已经按小权限裁剪过了）。"""
        out_days = []
        for d in self.shared_days(limit=days):
            item: dict = {"date": d.date}
            if d.driving_km:
                item["driving_km"] = d.driving_km
            if d.outings:
                item["outings"] = d.outings
            if d.out_at:
                item["out_at"] = d.out_at
            if d.home_at:
                item["home_at"] = d.home_at
            if d.longest_stay_min:
                item["longest_stay_min"] = d.longest_stay_min
            if d.stays:
                item["stays"] = d.stays
            m = self.shared_map(date=d.date, days=days)
            if m:
                item["map"] = m
            out_days.append(item)
        return {"days": out_days}

    # ---------- 前端视图（给界面渲染的） ----------

    def render_view(self, user: str, *, fields: set[str] | None = None,
                    days: int = 7) -> dict:
        """给前端渲染用的结构。

        **为什么要有这个，而不是让界面自己去读那两份 JSON**：
            界面的需求和模型的需求不一样。
            模型要的是「结构化的数字」（自己判断怎么说）；
            界面要的是「能直接画出来的东西」。
            而且——**权限关掉的字段，不是「不显示」，是「不存在」**：
            界面拿到一个空壳自己判断显示什么，
            等于把权限判断分散到了每一个界面元素上，迟早漏一个。

        fields=None 表示「全部」（本人看自己的）。
        传一个集合表示「只有这些小权限开着」（对方看我的）。

        **地图为什么必须有 places 才画得出来**：
            这一层**没有坐标**（见模块注释的规矩一），
            界面画的是**锚点之间的行程**（「家 -> 公司」），
            锚点对应的真实坐标由 app 本地持有。
            所以没有 places = 没有锚点 = **地图段整体不存在**，
            不是「画一条没有地名的线」（那还是有信息）。
        """
        allow = fields
        out_days = []
        for d in self.days(user, limit=days):
            item: dict = {"date": d.date}
            if allow is None or SHARE_MILEAGE in allow:
                item["driving_km"] = d.driving_km
                item["outings"] = d.outings
            if allow is None or SHARE_SCHEDULE in allow:
                item["out_at"] = d.out_at
                item["home_at"] = d.home_at
            if allow is None or SHARE_STAYS in allow:
                item["longest_stay_min"] = d.longest_stay_min
                item["stays"] = d.stays
                # 「去过几处」和「临时停了几次」要分开——
                # 混成一个数就看不出他今天到底去了几个地方。
                item["place_stays"] = d.place_stays
                item["temporary_stays"] = d.temporary_stays
            if allow is None or SHARE_PLACES in allow:
                m = self.render_map(user, date=d.date, days=days)
                if m:
                    item["map"] = m
            out_days.append(item)
        return {"days": out_days}

    def render_map(self, user: str, *, date: str = "",
                   days: int = 7) -> dict:
        """地图要画的：行程段 + 停留点（都是**锚点**，不是坐标）。"""
        segs = []
        for t in self.trips(user, days=days):
            if date and t.date != date:
                continue
            if not (t.from_place or t.to_place):
                continue
            segs.append({"from": t.from_place, "to": t.to_place,
                         "km": t.distance_km, "minutes": t.duration_min,
                         "mode": t.mode if t.mode_known else MODE_UNKNOWN,
                         "start": t.start, "end": t.end})
        stays = [{"place": s.place, "minutes": s.minutes,
                  "start": s.start, "end": s.end}
                 for s in self.stays(user, days=days)
                 if (not date or s.date == date) and s.place]
        if not segs and not stays:
            return {}
        return {"segments": segs, "stays": stays}

    # ---------- 摘要（给模型看的） ----------
    def summary(self, user: str, date: str | None = None) -> dict:
        """给模型看的一份**结构化**摘要。

        为什么是结构化而不是一段话：
            模型读到「今天开了 128 公里」会照抄；
            读到 {driving_km: 128, mode: "car"} 会自己判断该怎么用
            （说「今天开了挺远的」，还是「你今天路上挺久的」）。
            **数字要轻**，是这个产品跟数据面板的区别。
        """
        d = self.daily(user, date)
        if d is None:
            return {"date": date or _today(), "has_data": False}
        return {
            "date": d.date,
            "has_data": True,
            "driving_km": d.driving_km,
            "trips": d.trips,
            "outings": d.outings,
            "out_at": d.out_at,
            "home_at": d.home_at,
            "longest_drive_min": d.longest_drive_min,
            "longest_stay_min": d.longest_stay_min,
            "stays": d.stays,
            "place_stays": d.place_stays,
            "temporary_stays": d.temporary_stays,
            "places": d.places,
        }

    # ---------- 清理 ----------
    def clear(self, user: str) -> int:
        """删掉这个人的全部观察（**连共享层里他的那份**）。

        「删干净」是这个产品对位置数据的承诺——
        删了一半的观察比不删更糟。
        """
        n = 0
        if self.root is None:
            n += len(self._mem.pop(user, {}))
            n += len(self._mem.pop("shared", {}))
            return n
        d = self._scope_dir(user)
        if d.exists():
            for f in d.glob("*.json"):
                try:
                    f.unlink()
                    n += 1
                except OSError:
                    pass
        sd = self._shared_dir()
        if sd.exists():
            for f in sd.glob("*.json"):
                try:
                    f.unlink()
                    n += 1
                except OSError:
                    pass
        if self.root is None:
            shared = self._mem.get("shared") or {}
            n += len(shared.get("stays") or {})
            n += len(shared.get("segs") or {})
            shared.pop("stays", None)
            shared.pop("segs", None)
        return n

    def expire(self, user: str, *, now: datetime | None = None) -> int:
        """按生命周期清掉过期的行程明细。返回清掉条数。"""
        now = now or _now()
        trip_cut = (now - timedelta(days=TRIP_TTL_DAYS)).date()
        day_cut = (now - timedelta(days=DAILY_TTL_DAYS)).date()
        n = 0
        for month, data in self._months(user):
            trips = list(data.get("trips") or [])
            keep = []
            for d in trips:
                t = Trip.from_json(d)
                try:
                    if datetime.fromisoformat(t.date).date() < trip_cut:
                        n += 1
                        continue
                except Exception:
                    pass
                keep.append(d)
            days = {k: v for k, v in (data.get("days") or {}).items()
                    if k >= str(day_cut)}
            data["trips"] = keep
            data["days"] = days
            self._save(user, month, data)
        return n