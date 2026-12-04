package com.thirdchair.location

/** 出行方式。id 要跟设备域的 `observation.py` 里的常量一致。 */
enum class TravelMode(val id: String, val displayName: String) {
    WALK("walk", "步行"),
    BIKE("bike", "骑行"),
    CAR("car", "驾车"),
    TRANSIT("transit", "公共交通"),
}

/**
 * 一段路的规划结果。
 *
 * [isEstimated] = true 表示这不是路网算出来的，
 * 而是「直线距离 × 经验系数」估的——
 * 界面要标成「估算」，不能当成精确值显示。
 */
data class RouteResult(
    val distanceMeters: Double,
    val durationSeconds: Int,
    val isEstimated: Boolean,
    val providerId: String,
    val ok: Boolean,
    val errorDetail: String = "",
)

/**
 * 路径规划的抽象。
 *
 * 跟 [ILocationProvider] 同一个理由：
 * 上层不直接依赖任何一家的 HTTP 协议。
 */
interface IRoutePlanner {
    val provider: MapProvider

    /**
     * 规划一段路。
     *
     * 坐标一律传 **GCJ-02**（归一化之后的那套）。
     * 需要 BD-09 的实现自己转（百度的路线接口收 BD-09）。
     */
    suspend fun plan(
        origin: DoubleArray,
        destination: DoubleArray,
        mode: TravelMode,
    ): RouteResult
}
