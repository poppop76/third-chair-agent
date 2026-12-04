package com.thirdchair.location

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs

/**
 * 坐标换算的回归测试。
 *
 * 这几段是**能自动验证**的部分（纯函数，不碰 Android）。
 * 真机上的部分（SDK 能不能起、权限弹窗、省电广播）没法在这里跑，
 * 要在设备上验。
 *
 * 注意：这些断言必须和设备域 `src/tc/memory/geo.py` 的行为一致。
 * 两边各有一份实现，所以**改一边就要改另一边**——
 * 这也是为什么这里的期望值写死成具体数字，而不是「跟 Python 对一下」
 * （对不了：JVM 测试跑不到 Python）。
 */
class CoordinatesTest {

    @Test
    fun wgs84ToGcj02RoundTrips() {
        val lon = 116.397
        val lat = 39.908
        val gcj = Coordinates.wgs84ToGcj02(lon, lat)
        val back = Coordinates.gcj02ToWgs84(gcj[0], gcj[1])
        assertTrue("经度还原误差 ${abs(back[0] - lon)}", abs(back[0] - lon) < 1e-6)
        assertTrue("纬度还原误差 ${abs(back[1] - lat)}", abs(back[1] - lat) < 1e-6)
    }

    @Test
    fun bd09RoundTrips() {
        val lon = 116.397
        val lat = 39.908
        val bd = Coordinates.gcj02ToBd09(lon, lat)
        val back = Coordinates.bd09ToGcj02(bd[0], bd[1])
        assertTrue(abs(back[0] - lon) < 1e-6)
        assertTrue(abs(back[1] - lat) < 1e-6)
    }

    @Test
    fun outsideChinaIsNotShifted() {
        // 东京：境外不应该被加偏移
        val shifted = Coordinates.wgs84ToGcj02(139.6917, 35.6895)
        assertEquals(139.6917, shifted[0], 1e-9)
        assertEquals(35.6895, shifted[1], 1e-9)
    }

    @Test
    fun gcj02ToBd09ShiftsEastAndNorth() {
        val bd = Coordinates.gcj02ToBd09(116.397, 39.908)
        // 百度坐标在 GCJ-02 的东北方向
        assertTrue("经度应该变大", bd[0] > 116.397)
        assertTrue("纬度应该变大", bd[1] > 39.908)
    }

    @Test
    fun haversineIsAboutOnePointFourKilometers() {
        val d = Coordinates.haversineMeters(116.397, 39.908, 116.407, 39.918)
        assertTrue("算出来 $d 米", d in 1350.0..1450.0)
    }

    /**
     * 兜底系数必须和 Python 侧的 `geo.ROUTE_DETOUR_FACTOR` 一致。
     *
     * 改了一边就要改另一边——不然「路径规划失败时的估算距离」
     * 在两个平台上会差一大截。
     */
    @Test
    fun detourFactorsMatchDeviceDomain() {
        assertEquals(1.3, Coordinates.detourFactor("walk"), 1e-9)
        assertEquals(1.2, Coordinates.detourFactor("bike"), 1e-9)
        assertEquals(1.4, Coordinates.detourFactor("car"), 1e-9)
        assertEquals(1.3, Coordinates.detourFactor("transit"), 1e-9)
        assertEquals(1.3, Coordinates.detourFactor("unknown"), 1e-9)
    }

    @Test
    fun percentileInterpolates() {
        val values = (1..10).map { it.toDouble() }
        assertEquals(8.65, Coordinates.percentile(values, 0.85), 1e-9)
        assertEquals(1.0, Coordinates.percentile(values, 0.0), 1e-9)
        assertEquals(10.0, Coordinates.percentile(values, 1.0), 1e-9)
    }

    @Test
    fun toGcj02PassesThroughUnchanged() {
        val out = Coordinates.toGcj02(116.397, 39.908, CoordinateSystem.GCJ02)
        assertEquals(116.397, out[0], 1e-12)
        assertEquals(39.908, out[1], 1e-12)
    }
}
