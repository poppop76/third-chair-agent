package com.thirdchair.location

import kotlin.math.abs
import kotlin.math.asin
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * 坐标换算与地理计算。
 *
 * **这份实现必须和设备域的 `src/tc/memory/geo.py` 逐字对齐**
 * （同样的公式、同样的阈值）。
 * 两边各写一份是没办法的办法——Kotlin 侧要**立刻**拿到归一化坐标
 * （不然百度坐标会污染别的数据），Python 侧要能**单独测**。
 * 所以：
 *   - 公式抄不到的地方，两边都用同一段注释说明；
 *   - 阈值（150 米 / 8 分钟 / 85 分位）只在 Python 侧定义，
 *     Android 侧不重复定义，只在这里留一份**兜底系数**的镜像
 *     （路径规划失败时的直线距离修正）。
 *
 * 换算是纯函数，没有 SDK 依赖，所以能在 JVM 单元测试里跑。
 */
object Coordinates {

    private const val A = 6378245.0
    private const val EE = 0.00669342162296594323
    private const val EARTH_RADIUS_M = 6371008.8

    /** 这个点在国测局坐标系的作用范围之外吗（境外不加偏移）。 */
    @JvmStatic
    fun outOfChina(lon: Double, lat: Double): Boolean =
        !(72.004 <= lon && lon <= 137.8347 && 0.8293 <= lat && lat <= 55.8271)

    private fun transformLat(x: Double, y: Double): Double {
        var ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y +
            0.2 * sqrt(abs(x))
        ret += (20.0 * sin(6.0 * x * Math.PI) + 20.0 * sin(2.0 * x * Math.PI)) * 2.0 / 3.0
        ret += (20.0 * sin(y * Math.PI) + 40.0 * sin(y / 3.0 * Math.PI)) * 2.0 / 3.0
        ret += (160.0 * sin(y / 12.0 * Math.PI) + 320 * sin(y * Math.PI / 30.0)) * 2.0 / 3.0
        return ret
    }

    private fun transformLon(x: Double, y: Double): Double {
        var ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y +
            0.1 * sqrt(abs(x))
        ret += (20.0 * sin(6.0 * x * Math.PI) + 20.0 * sin(2.0 * x * Math.PI)) * 2.0 / 3.0
        ret += (20.0 * sin(x * Math.PI) + 40.0 * sin(x / 3.0 * Math.PI)) * 2.0 / 3.0
        ret += (150.0 * sin(x / 12.0 * Math.PI) + 300.0 * sin(x / 30.0 * Math.PI)) * 2.0 / 3.0
        return ret
    }

    /** WGS-84（GPS 原始）-> GCJ-02。返回 [lon, lat]。 */
    @JvmStatic
    fun wgs84ToGcj02(lon: Double, lat: Double): DoubleArray {
        if (outOfChina(lon, lat)) return doubleArrayOf(lon, lat)
        var dLat = transformLat(lon - 105.0, lat - 35.0)
        var dLon = transformLon(lon - 105.0, lat - 35.0)
        val radLat = lat / 180.0 * Math.PI
        var magic = sin(radLat)
        magic = 1 - EE * magic * magic
        val sqrtMagic = sqrt(magic)
        dLat = (dLat * 180.0) / ((A * (1 - EE)) / (magic * sqrtMagic) * Math.PI)
        dLon = (dLon * 180.0) / (A / sqrtMagic * cos(radLat) * Math.PI)
        return doubleArrayOf(lon + dLon, lat + dLat)
    }

    /**
     * GCJ-02 -> WGS-84。
     *
     * 没有解析反函数，用不动点迭代：算一次、差多少退多少、再算……
     * 差值小于 1e-9 度（约 0.1 毫米）就停。
     */
    @JvmStatic
    fun gcj02ToWgs84(lon: Double, lat: Double, iterations: Int = 8): DoubleArray {
        if (outOfChina(lon, lat)) return doubleArrayOf(lon, lat)
        val gLon = lon
        val gLat = lat
        var wLon = lon
        var wLat = lat
        repeat(maxOf(1, iterations)) {
            val calc = wgs84ToGcj02(wLon, wLat)
            val errLon = calc[0] - gLon
            val errLat = calc[1] - gLat
            wLon -= errLon
            wLat -= errLat
            if (abs(errLon) < 1e-9 && abs(errLat) < 1e-9) return@repeat
        }
        return doubleArrayOf(wLon, wLat)
    }

    /** GCJ-02 -> BD-09（百度）。返回 [lon, lat]。 */
    @JvmStatic
    fun gcj02ToBd09(lon: Double, lat: Double): DoubleArray {
        val x = lon
        val y = lat
        val z = sqrt(x * x + y * y) + 0.00002 * sin(y * Math.PI * 3000.0 / 180.0)
        val theta = atan2(y, x) + 0.000003 * cos(x * Math.PI * 3000.0 / 180.0)
        return doubleArrayOf(z * cos(theta) + 0.0065, z * sin(theta) + 0.006)
    }

    /** BD-09（百度）-> GCJ-02。返回 [lon, lat]。 */
    @JvmStatic
    fun bd09ToGcj02(lon: Double, lat: Double): DoubleArray {
        val x = lon - 0.0065
        val y = lat - 0.006
        val z = sqrt(x * x + y * y) - 0.00002 * sin(y * Math.PI * 3000.0 / 180.0)
        val theta = atan2(y, x) - 0.000003 * cos(x * Math.PI * 3000.0 / 180.0)
        return doubleArrayOf(z * cos(theta), z * sin(theta))
    }

    /**
     * 任意已知坐标系 -> GCJ-02。
     *
     * 认不出来的坐标系**原样返回**（不猜）：猜错一次，
     * 后面所有数据都错，而且很难查。
     */
    @JvmStatic
    fun toGcj02(lon: Double, lat: Double, system: CoordinateSystem): DoubleArray =
        when (system) {
            CoordinateSystem.GCJ02 -> doubleArrayOf(lon, lat)
            CoordinateSystem.WGS84 -> wgs84ToGcj02(lon, lat)
            CoordinateSystem.BD09 -> bd09ToGcj02(lon, lat)
        }

    /** 两点之间的球面距离（米）。 */
    @JvmStatic
    fun haversineMeters(lon1: Double, lat1: Double, lon2: Double, lat2: Double): Double {
        val p1 = Math.toRadians(lat1)
        val p2 = Math.toRadians(lat2)
        val dp = p2 - p1
        val dl = Math.toRadians(lon2 - lon1)
        val a = sin(dp / 2.0) * sin(dp / 2.0) +
            cos(p1) * cos(p2) * sin(dl / 2.0) * sin(dl / 2.0)
        return 2.0 * EARTH_RADIUS_M * asin(sqrt(min(1.0, a)))
    }

    /**
     * 直线距离 -> 估算路程的经验系数。
     *
     * **必须和 `geo.py` 的 `ROUTE_DETOUR_FACTOR` 一致**：
     * walk 1.3 / bike 1.2 / car 1.4 / transit 1.3 / unknown 1.3。
     * 路径规划 API 失败时用它兜底——它只是「大概」，所以结果要标成估算。
     */
    @JvmStatic
    fun detourFactor(mode: String): Double = when (mode) {
        "walk" -> 1.3
        "bike" -> 1.2
        "car" -> 1.4
        "transit" -> 1.3
        else -> 1.3
    }

    /** 百分位数（线性插值）。 */
    @JvmStatic
    fun percentile(values: List<Double>, q: Double): Double {
        if (values.isEmpty()) return 0.0
        val xs = values.sorted()
        if (xs.size == 1) return xs[0]
        val qq = q.coerceIn(0.0, 1.0)
        val pos = qq * (xs.size - 1)
        val lo = floor(pos).toInt()
        val hi = Math.ceil(pos).toInt()
        if (lo == hi) return xs[lo]
        return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)
    }
}
