package com.thirdchair.location

/**
 * 路径规划失败时的兜底。
 *
 * ## 兜底的思路
 *
 * 路不是直线。没有路网数据时，只能拿**直线距离 × 经验系数**顶一下：
 *
 * ```
 * walk 1.3   步行绕路最多（小路、门禁、绕行）
 * bike 1.2   骑行居中
 * car  1.4   驾车次之（高速是直线，但路口还是绕）
 * ```
 *
 * **必须标成估算**（`isEstimated = true`）——
 * 界面显示「约 3.2 公里」，而不是假装是精确值。
 *
 * 耗时不用估：采集端本来就知道这段路**实际走了多久**，
 * 兜底只补「距离」这一项。
 */
object RouteFallback {

    fun estimate(
        origin: DoubleArray,
        destination: DoubleArray,
        mode: TravelMode,
        providerId: String,
    ): RouteResult {
        if (origin.size < 2 || destination.size < 2) {
            return RouteResult(
                distanceMeters = 0.0, durationSeconds = 0, isEstimated = true,
                providerId = providerId, ok = false, errorDetail = "坐标不完整",
            )
        }
        val straight = Coordinates.haversineMeters(
            origin[0], origin[1], destination[0], destination[1],
        )
        return RouteResult(
            distanceMeters = straight * Coordinates.detourFactor(mode.id),
            durationSeconds = 0,
            isEstimated = true,
            providerId = providerId,
            ok = true,
        )
    }
}
