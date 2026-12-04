package com.thirdchair.location

/**
 * 一个定位结果。
 *
 * [speedMps] 与 [bearingDegrees] 用 -1 表示「不知道」——
 * **不用 0**。0 是有意义的值（真的站着不动、朝正北），
 * 拿 0 冒充「不知道」，下游会把「速度 0」当成「他停住了」来算。
 */
data class LocationFix(
    val timestampMillis: Long,
    val longitude: Double,
    val latitude: Double,
    val accuracyMeters: Float,
    val speedMps: Float = UNKNOWN,
    val bearingDegrees: Float = UNKNOWN,
    val providerId: String = "",
    /** 这个坐标**原生**是什么坐标系（换算前的）。 */
    val nativeCoordinateSystem: CoordinateSystem = CoordinateSystem.GCJ02,
    /** 已经归一化成 GCJ-02 的坐标。 */
    val gcj02Longitude: Double = longitude,
    val gcj02Latitude: Double = latitude,
) {
    val hasSpeed: Boolean get() = speedMps >= 0f
    val hasBearing: Boolean get() = bearingDegrees >= 0f

    companion object {
        const val UNKNOWN = -1f
    }
}
