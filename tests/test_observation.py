# -*- coding: utf-8 -*-
"""设备观察层的用例。

守的是三件事：
    1. **没有坐标**——这一层只认语义锚点；
    2. **不确定就不说**——交通方式判不准就是判不准；
    3. **默认不出设备**——设备观察的传递策略是 none。
"""

from __future__ import annotations
import sys
from pathlib import Path

import unittest
from dataclasses import fields
from datetime import date

# 测试目录要在路径上：这样按模块名跑（python -m unittest tests.test_x）
# 也能 import 到 helpers——两种跑法都能跑，才不会有人踩坑。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempAppCase  # noqa: F401  （把 src/ 放进 sys.path）
from tc.memory.labels import (
    LABEL_DEVICE_MILESTONE, LABEL_DEVICE_SCHEDULE, LABEL_DEVICE_TRIP,
    TRANSMIT_NONE, transmit_policy,
)
from tc.memory.observation import (
    MODE_CAR, MODE_CONFIDENCE_FLOOR, MODE_UNKNOWN, Daily, ObservationStore,
    Trip, synthetic_day,
)


class TestNoCoordinates(unittest.TestCase):
    """坐标不落盘：只留地点名与语义锚点。"""

    def test_trip_has_no_coordinate_fields(self):
        """这一层的输入里没有经纬度。

        为什么这么要紧：
            坐标能还原你的全部生活（「家在哪」「几点到的那」）；
            锚点只能说明「从家到公司」。
            真要还原，得同时拿到坐标**和**一份「家在哪」的地图——
            后者才是真正危险的东西，而这一层永远拿不到。
        """
        names = {f.name for f in fields(Trip)}
        for bad in ("lat", "lng", "lon", "latitude", "longitude",
                    "coords", "points", "track"):
            self.assertNotIn(bad, names)

    def test_trip_only_carries_place_anchors(self):
        t = Trip(from_place="home", to_place="work")
        self.assertEqual(t.from_place, "home")
        self.assertEqual(t.to_place, "work")


class TestModeConfidence(unittest.TestCase):
    """交通方式判定：置信度不够就不许说「开车」。"""

    def test_low_confidence_is_not_known(self):
        t = Trip(mode=MODE_CAR, mode_confidence=0.4)
        self.assertFalse(t.mode_known)

    def test_high_confidence_is_known(self):
        t = Trip(mode=MODE_CAR, mode_confidence=0.9)
        self.assertTrue(t.mode_known)

    def test_unknown_mode_is_never_known(self):
        t = Trip(mode=MODE_UNKNOWN, mode_confidence=1.0)
        self.assertFalse(t.mode_known)

    def test_floor_is_a_real_number(self):
        self.assertGreater(MODE_CONFIDENCE_FLOOR, 0.5)
        self.assertLessEqual(MODE_CONFIDENCE_FLOOR, 1.0)


class TestStore(unittest.TestCase):
    """观测存储：写入读回、按天汇总、别人看不到。"""

    def setUp(self):
        self.store = ObservationStore()

    def _trip(self, **kw):
        base = dict(user="A", date="2026-11-25", start="2026-11-25T08:12:00",
                    end="2026-11-25T08:41:00", from_place="home",
                    to_place="work", distance_km=29.4, duration_min=29,
                    mode=MODE_CAR, mode_confidence=0.95)
        base.update(kw)
        return Trip(**base)

    def test_add_and_read_back(self):
        self.store.add_trip(self._trip())
        got = self.store.trips("A", days=30)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].distance_km, 29.4)

    def test_daily_rolls_up(self):
        self.store.add_trip(self._trip())
        self.store.add_trip(self._trip(to_place="other", distance_km=10.0,
                                       start="2026-11-25T18:00:00",
                                       end="2026-11-25T18:20:00",
                                       duration_min=20))
        d = self.store.daily("A", "2026-11-25")
        self.assertIsNotNone(d)
        self.assertEqual(d.trips, 2)
        self.assertAlmostEqual(d.driving_km, 39.4, places=1)

    def test_unknown_mode_does_not_count_as_driving(self):
        """判不准的方式，不许算进里程。"""
        self.store.add_trip(self._trip(mode=MODE_UNKNOWN, mode_confidence=0.2))
        d = self.store.daily("A", "2026-11-25")
        self.assertEqual(d.driving_km, 0.0)
        self.assertEqual(d.trips, 1)

    def test_other_user_cannot_see(self):
        self.store.add_trip(self._trip())
        self.assertEqual(self.store.trips("B", days=30), [])
        self.assertIsNone(self.store.daily("B", "2026-11-25"))

    def test_summary_is_structured(self):
        """给模型看的是**结构化**摘要，不是一段话。

        模型读到「今天开了 128 公里」会照抄；
        读到 {driving_km: 128} 会自己判断怎么说。
        **数字要轻**，这是陪伴不是数据面板。
        """
        self.store.add_trip(self._trip())
        s = self.store.summary("A", "2026-11-25")
        self.assertTrue(s["has_data"])
        self.assertAlmostEqual(s["driving_km"], 29.4, places=1)
        self.assertIsInstance(s["driving_km"], float)
        self.assertIsInstance(s["trips"], int)

    def test_summary_without_data(self):
        s = self.store.summary("A", "2026-11-01")
        self.assertFalse(s["has_data"])

    def test_clear(self):
        self.store.add_trip(self._trip())
        self.store.clear("A")
        self.assertEqual(self.store.trips("A", days=30), [])

    def test_expire_drops_old_trips(self):
        from datetime import datetime, timezone
        self.store.add_trip(self._trip(date="2020-01-01",
                                       start="2020-01-01T08:00:00"))
        self.store.add_trip(self._trip())
        n = self.store.expire("A", now=datetime(2026, 11, 25,
                                                  tzinfo=timezone.utc))
        self.assertGreaterEqual(n, 1)
        got = self.store.trips("A", days=3650)
        self.assertEqual(len(got), 1)


class TestOutingsVsLegs(unittest.TestCase):
    """段数不等于出门次数。

    探针实测照到过模型说「跑了四趟」——它把**段数**当成了**次数**。
    合成数据里 4 段其实是**出门 2 次**
    （家->公司->别处->家 是同一次出门）。
    修法在**数据层**：两个字段分开，工具输出只给「出门 N 次」。
    数据里没有的东西，模型就不会编。
    """

    def test_synthetic_day_has_coherent_outings(self):
        from tc.memory.observation import synthetic_day
        trips, day = synthetic_day(date="2026-11-25")
        self.assertEqual(len(trips), 4)
        self.assertEqual(day.outings, 2)

    def test_rollup_counts_outings(self):
        store = ObservationStore()
        base = dict(user="A", date="2026-11-25", mode=MODE_CAR,
                    mode_confidence=0.95, distance_km=10.0, duration_min=10)
        store.add_trip(Trip(start="2026-11-25T08:00:00",
                            end="2026-11-25T08:10:00",
                            from_place="home", to_place="work", **base))
        store.add_trip(Trip(start="2026-11-25T12:00:00",
                            end="2026-11-25T12:10:00",
                            from_place="work", to_place="other", **base))
        store.add_trip(Trip(start="2026-11-25T13:00:00",
                            end="2026-11-25T13:10:00",
                            from_place="other", to_place="home", **base))
        d = store.daily("A", "2026-11-25")
        self.assertEqual(d.trips, 3)
        self.assertEqual(d.outings, 1)

    def test_summary_exposes_outings(self):
        store = ObservationStore()
        trips, day = synthetic_day(date="2026-11-25")
        for t in trips:
            store.add_trip(t)
        s = store.summary("A", "2026-11-25")
        self.assertEqual(s["outings"], 2)
        self.assertEqual(s["trips"], 4)


class TestSharedScopeHasNoAnchors(unittest.TestCase):
    """共享的是**聚合值**，锚点永远不进共享层。

    这是结构性底线，不是策略：
        锚点（「家」「公司」「TA 家」）一旦共享，对方就能推出住址。
        所以共享层里存的是**去掉了锚点的聚合值**。
    """

    def test_shared_days_have_no_places(self):
        store = ObservationStore()
        store.shared_user = "B"
        trips, day = synthetic_day(date="2026-11-25", user="A")
        for t in trips:
            store.add_trip(t)
        shared = store.shared_days()
        self.assertTrue(shared)
        for d in shared:
            self.assertEqual(d.places, [])

    def test_no_shared_scope_without_opt_in(self):
        store = ObservationStore()
        trips, day = synthetic_day(date="2026-11-25", user="A")
        for t in trips:
            store.add_trip(t)
        self.assertEqual(store.shared_days(), [])

    def test_clear_also_clears_shared(self):
        store = ObservationStore()
        store.shared_user = "B"
        trips, day = synthetic_day(date="2026-11-25", user="A")
        for t in trips:
            store.add_trip(t)
        self.assertTrue(store.shared_days())
        store.clear("A")
        self.assertEqual(store.shared_days(), [])
        self.assertEqual(store.trips("A", days=30), [])


class TestShareToggle(unittest.TestCase):
    """「让 TA 看到我的行程数据」默认关，由用户自己按。"""

    def test_default_is_off(self):
        from tc.plugin import ThirdChair
        from tc.plugin.storage import InMemoryStorage
        chair = ThirdChair(target=__import__(
            "tc.llm.providers.base", fromlist=["x"]).MockTarget("m",
                                                                is_local=True),
            storage=InMemoryStorage())
        try:
            self.assertFalse(chair.device_share())
        finally:
            chair.close()

    def test_toggle_roundtrip(self):
        from tc.plugin import ThirdChair
        from tc.plugin.storage import InMemoryStorage
        chair = ThirdChair(target=__import__(
            "tc.llm.providers.base", fromlist=["x"]).MockTarget("m",
                                                                is_local=True),
            storage=InMemoryStorage())
        try:
            self.assertTrue(chair.set_device_share(True))
            self.assertTrue(chair.device_share())
            self.assertFalse(chair.set_device_share(False))
            self.assertFalse(chair.device_share())
        finally:
            chair.close()


class TestShareFields(unittest.TestCase):
    """共享的四个小权限。

    分级的判据只有一条：**对方看你的移动能不能自己看出来**。

        冗余级（里程 / 停留时长 / 作息）
            对方自己看移动就能看出来 -> 共享它买到的是
            **「不用问」**，不是「不知道」。
        不可还原级（**地点锚点**）
            同样冗余，但它多了一样东西：
            **住址级别的行踪视野**。
            这不是「冗余」，是「新增了一种能力」——
            该不该给只能由用户自己决定，所以**默认关**。
    """

    def setUp(self):
        from tc.llm.providers.base import MockTarget
        from tc.plugin import ThirdChair
        from tc.plugin.storage import InMemoryStorage
        self.chair = ThirdChair(target=MockTarget("m", is_local=True),
                                storage=InMemoryStorage())
        self.store = self.chair.storage.observations

    def tearDown(self):
        self.chair.close()

    def test_places_is_off_by_default(self):
        from tc.memory.observation import SHARE_PLACES
        fields = self.chair.device_share_fields()
        self.assertNotIn(SHARE_PLACES, fields)

    def test_redundant_fields_are_on_by_default(self):
        from tc.memory.observation import (SHARE_MILEAGE, SHARE_SCHEDULE,
                                          SHARE_STAYS)
        fields = self.chair.device_share_fields()
        for f in (SHARE_MILEAGE, SHARE_STAYS, SHARE_SCHEDULE):
            self.assertIn(f, fields)

    def test_big_switch_off_means_no_shared_user(self):
        self.chair.set_device_share(True, user="A")
        self.assertEqual(self.store.shared_user, "B")
        self.chair.set_device_share(False, user="A")
        self.assertIsNone(self.store.shared_user)

    def test_small_switch_toggles_one_field(self):
        from tc.memory.observation import SHARE_PLACES
        self.chair.set_device_share(True, user="A")
        self.chair.set_device_share_field(SHARE_PLACES, True, user="A")
        self.assertIn(SHARE_PLACES, self.chair.device_share_fields())
        self.chair.set_device_share_field(SHARE_PLACES, False, user="A")
        self.assertNotIn(SHARE_PLACES, self.chair.device_share_fields())

    def test_unknown_field_is_rejected(self):
        with self.assertRaises(KeyError):
            self.chair.set_device_share_field("whatever", True, user="A")

    def test_places_off_means_no_anchor_in_shared_daily(self):
        from tc.memory.observation import synthetic_day
        self.chair.set_device_share(True, user="A")
        trips, day = synthetic_day(date="2026-11-25", user="A")
        for t in trips:
            self.store.add_trip(t)
        shared = self.store.shared_days()
        self.assertTrue(shared)
        for d in shared:
            self.assertEqual(d.places, [])

    def test_places_on_means_anchor_is_shared(self):
        from tc.memory.observation import SHARE_PLACES, synthetic_day
        self.chair.set_device_share(True, user="A")
        self.chair.set_device_share_field(SHARE_PLACES, True, user="A")
        trips, day = synthetic_day(date="2026-11-25", user="A")
        for t in trips:
            self.store.add_trip(t)
        shared = self.store.shared_days()
        self.assertTrue(shared)
        self.assertTrue(any(d.places for d in shared))

    def test_mileage_off_means_no_mileage_shared(self):
        from tc.memory.observation import SHARE_MILEAGE, synthetic_day
        self.chair.set_device_share(True, user="A")
        self.chair.set_device_share_field(SHARE_MILEAGE, False, user="A")
        trips, day = synthetic_day(date="2026-11-25", user="A")
        for t in trips:
            self.store.add_trip(t)
        for d in self.store.shared_days():
            self.assertEqual(d.driving_km, 0.0)


class TestFrontendView(unittest.TestCase):
    """给前端的视图：权限关掉的字段不是「不显示」，是「不存在」。"""

    def setUp(self):
        from tc.llm.providers.base import MockTarget
        from tc.plugin import ThirdChair
        from tc.plugin.storage import InMemoryStorage
        self.chair = ThirdChair(target=MockTarget("m", is_local=True),
                                storage=InMemoryStorage())
        self.store = self.chair.storage.observations

    def tearDown(self):
        self.chair.close()

    def _fill(self):
        from tc.memory.observation import synthetic_day
        trips, day = synthetic_day(date="2026-11-25", user="A")
        for t in trips:
            self.store.add_trip(t)
        self.store.add_day(day)

    def test_mine_has_everything(self):
        self._fill()
        v = self.chair.observation_view(user="A")
        d = v["mine"]["days"][0]
        self.assertIn("driving_km", d)
        self.assertIn("out_at", d)
        self.assertIn("longest_stay_min", d)
        self.assertIn("map", d)

    def test_places_off_means_no_map_at_all(self):
        """没有锚点就画不出地图——地图段整体不存在，
        不是「画一条没有地名的线」（那还是有信息）。"""
        from tc.memory.observation import SHARE_PLACES
        self.chair.set_device_share(True, user="A")
        self._fill()
        v = self.chair.observation_view(user="A")
        d = v["my_share"]["view"]["days"][0]
        self.assertNotIn("map", d)
        self.assertIn("driving_km", d)

    def test_places_on_means_map_is_there(self):
        from tc.memory.observation import SHARE_PLACES
        self.chair.set_device_share(True, user="A")
        self.chair.set_device_share_field(SHARE_PLACES, True, user="A")
        self._fill()
        v = self.chair.observation_view(user="A")
        d = v["my_share"]["view"]["days"][0]
        self.assertIn("map", d)
        self.assertTrue(d["map"]["segments"])

    def test_mileage_off_means_no_mileage_in_the_shared_view(self):
        from tc.memory.observation import SHARE_MILEAGE
        self.chair.set_device_share(True, user="A")
        self.chair.set_device_share_field(SHARE_MILEAGE, False, user="A")
        self._fill()
        v = self.chair.observation_view(user="A")
        d = v["my_share"]["view"]["days"][0]
        self.assertNotIn("driving_km", d)
        self.assertNotIn("outings", d)

    def test_map_carries_anchors_not_coordinates(self):
        self._fill()
        v = self.chair.observation_view(user="A")
        segs = v["mine"]["days"][0]["map"]["segments"]
        self.assertTrue(segs)
        for seg in segs:
            self.assertIn("from", seg)
            self.assertIn("to", seg)
            for bad in ("lat", "lng", "coords", "points"):
                self.assertNotIn(bad, seg)

    def test_shared_map_has_all_segments_with_distances(self):
        """地图要显示对方的**全天行程**，每一段带距离。"""
        from tc.memory.observation import SHARE_PLACES, synthetic_day
        self.chair.set_device_share(True, user="A")
        self.chair.set_device_share_field(SHARE_PLACES, True, user="A")
        trips, day = synthetic_day(date="2026-11-25", user="A")
        for t in trips:
            self.store.add_trip(t)
        segs = self.store.shared_segments()
        self.assertEqual(len(segs), len(trips))
        for seg in segs:
            self.assertIn("km", seg)
            self.assertIn("from", seg)
            self.assertIn("to", seg)
            self.assertGreaterEqual(seg["km"], 0)

    def test_no_shared_segments_without_places(self):
        from tc.memory.observation import synthetic_day
        self.chair.set_device_share(True, user="A")
        trips, day = synthetic_day(date="2026-11-25", user="A")
        for t in trips:
            self.store.add_trip(t)
        self.assertEqual(self.store.shared_segments(), [])

    def test_shared_map_appears_in_the_view(self):
        from tc.memory.observation import SHARE_PLACES, synthetic_day
        self.chair.set_device_share(True, user="A")
        self.chair.set_device_share_field(SHARE_PLACES, True, user="A")
        trips, day = synthetic_day(date="2026-11-25", user="A")
        for t in trips:
            self.store.add_trip(t)
        v = self.chair.observation_view(user="A")
        day = v["shared_with_me"]["days"][0]
        self.assertIn("map", day)
        self.assertTrue(day["map"]["segments"])
        # 每一段都要标出距离
        for seg in day["map"]["segments"]:
            self.assertIn("km", seg)

    def test_share_off_means_the_other_side_sees_nothing(self):
        """共享关着 -> 对方什么都看不到（不只是字段被过滤过）。"""
        self._fill()
        self.chair.set_device_share(False, user="A")
        v = self.chair.observation_view(user="A")
        self.assertEqual(v["my_share"]["view"]["days"], [])
        self.assertFalse(v["my_share"]["on"])

    def test_share_on_means_the_other_side_sees_something(self):
        self._fill()
        self.chair.set_device_share(True, user="A")
        v = self.chair.observation_view(user="A")
        self.assertTrue(v["my_share"]["view"]["days"])

    def test_view_has_three_parts(self):
        v = self.chair.observation_view(user="A")
        for k in ("mine", "shared_with_me", "my_share"):
            self.assertIn(k, v)


class TestDeviceLabelsNeverTransmit(unittest.TestCase):
    """设备观察**默认不出设备**。

    位置数据比对话内容敏感一个量级，
    而且对方不需要知道你的行踪才能被关心。
    """

    def test_all_device_labels_are_none(self):
        for lb in (LABEL_DEVICE_TRIP, LABEL_DEVICE_SCHEDULE,
                   LABEL_DEVICE_MILESTONE):
            self.assertEqual(transmit_policy(lb), TRANSMIT_NONE)

    def test_device_labels_are_in_the_table(self):
        from tc.memory.labels import LABELS
        for lb in (LABEL_DEVICE_TRIP, LABEL_DEVICE_SCHEDULE,
                   LABEL_DEVICE_MILESTONE):
            self.assertIn(lb, LABELS)


class TestReadObservationsTool(unittest.TestCase):
    """观测读取工具：注册了、没数据时明说、返回摘要。"""

    def test_tool_is_registered(self):
        from tc.agent.tools import memory_tools
        tools = memory_tools(None, store=None)
        names = {t.name for t in tools}
        self.assertIn("read_observations", names)

    def test_tool_without_store_says_so(self):
        from tc.agent.tools import memory_tools
        from tc.core.protocol import Context
        tools = memory_tools(None, store=None)
        t = next(t for t in tools if t.name == "read_observations")
        ctx = Context(mode="chat", user="A",
                      allowed_scopes=frozenset({"shared", "p_A"}))
        out = str(t.handler({}, ctx))
        self.assertIn("没有接入设备观察", out)

    def test_tool_returns_the_summary(self):
        from tc.agent.tools import memory_tools
        from tc.core.protocol import Context
        store = ObservationStore()
        # summary() 只统计「今天」，所以这里不能写死某一天——
        # 否则过了那天这条用例就会自己变红。
        today = date.today().isoformat()
        store.add_trip(Trip(user="A", date=today,
                            start=today + "T08:12:00",
                            end=today + "T08:41:00",
                            from_place="home", to_place="work",
                            distance_km=29.4, duration_min=29,
                            mode=MODE_CAR, mode_confidence=0.95))
        tools = memory_tools(None, store=None, observations=store)
        t = next(t for t in tools if t.name == "read_observations")
        # 这一轮的话要指向行程——工具层有一道触发闸，
        # 没指向行程就不给数据（情绪场景里硬接行程是监视感）。
        ctx = Context(mode="chat", user="A",
                      allowed_scopes=frozenset({"shared", "p_A"}),
                      last_user_text="我今天开车到公司了")
        out = str(t.handler({}, ctx))
        # 数字要轻：绝对值不进模型，模型只能拿到软描述。
        self.assertNotIn("29.4", out,
                         "绝对里程不该给模型——数字要轻")
        self.assertTrue(any(w in out for w in ("路上", "出门", "跑了好几趟",
                                               "出去过一趟", "到家")),
                        f"应该给的是软描述：{out}")
        # 没指向行程的时候不给数据。
        ctx2 = Context(mode="chat", user="A",
                       allowed_scopes=frozenset({"shared", "p_A"}),
                       last_user_text="最近有点撑不住了")
        out2 = str(t.handler({}, ctx2))
        self.assertTrue(out2.startswith("@@status@@"),
                        f"情绪场景不该给观测数据：{out2}")


class TestDailyDefaults(unittest.TestCase):
    """观测的日默认值。"""

    def test_daily_defaults(self):
        d = Daily()
        self.assertEqual(d.driving_km, 0.0)
        self.assertEqual(d.trips, 0)
        self.assertEqual(d.places, [])


if __name__ == "__main__":
    unittest.main()