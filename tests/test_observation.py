# -*- coding: utf-8 -*-
"""设备观察层的用例。

守的是三件事：
    1. **没有坐标**——这一层只认语义锚点；
    2. **不确定就不说**——交通方式判不准就是判不准；
    3. **默认不出设备**——设备观察的传递策略是 none。
"""

from __future__ import annotations

import unittest
from dataclasses import fields

from helpers import TempAppCase  # noqa: F401  （把 src/ 放进 sys.path）
from tc.memory.labels import (
    LABEL_DEVICE_MILESTONE, LABEL_DEVICE_SCHEDULE, LABEL_DEVICE_TRIP,
    TRANSMIT_NONE, transmit_policy,
)
from tc.memory.observation import (
    MODE_CAR, MODE_CONFIDENCE_FLOOR, MODE_UNKNOWN, Daily, ObservationStore,
    Trip,
)


class TestNoCoordinates(unittest.TestCase):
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
        store.add_trip(Trip(user="A", date="2026-11-25",
                            start="2026-11-25T08:12:00",
                            end="2026-11-25T08:41:00",
                            from_place="home", to_place="work",
                            distance_km=29.4, duration_min=29,
                            mode=MODE_CAR, mode_confidence=0.95))
        tools = memory_tools(None, store=None, observations=store)
        t = next(t for t in tools if t.name == "read_observations")
        ctx = Context(mode="chat", user="A",
                      allowed_scopes=frozenset({"shared", "p_A"}))
        out = str(t.handler({}, ctx))
        self.assertIn("29.4", out)


class TestDailyDefaults(unittest.TestCase):
    def test_daily_defaults(self):
        d = Daily()
        self.assertEqual(d.driving_km, 0.0)
        self.assertEqual(d.trips, 0)
        self.assertEqual(d.places, [])


if __name__ == "__main__":
    unittest.main()