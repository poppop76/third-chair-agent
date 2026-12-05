package com.thirdchair.location.providers

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.net.HttpURLConnection
import java.net.URL
import com.thirdchair.location.*

/**
 * 百度路径规划（Web 服务 DirectionLite）。
 *
 * ## 两件跟高德不一样的事（**最容易错的两点**）
 *
 * 1. **坐标顺序反了**：百度要 `lat,lng`，高德要 `lon,lat`。
 *    顺序写反不会报错，只会算出一条**看起来合理但完全错**的路线。
 * 2. **坐标系是 BD-09**：百度要它自己的坐标系。
 *    所以进来的是 GCJ-02（归一化之后的那套），
 *    要先转成 BD-09 再发出去。
 *
 * ## 路径类型
 *
 * `driving / walking / riding / transit` 四种都有。
 * 但**公共交通**的结果不如高德稳（百度没有「公交+地铁」的组合路径），
 * 所以 transit 走兜底估算，标成估算。
 *
 * ## key
 *
 * 要**服务端 AK**（不是 Android SDK 用的那个 AK）。
 */
class BaiduRoutePlanner(
    private val apiKey: String,
) : IRoutePlanner {

    override val provider: MapProvider = MapProvider.BAIDU

    override suspend fun plan(
        origin: DoubleArray,
        destination: DoubleArray,
        mode: TravelMode,
    ): RouteResult = withContext(Dispatchers.IO) {
        if (apiKey.isBlank()) {
            return@withContext RouteResult(
                0.0, 0, true, provider.id, ok = false,
                errorDetail = "没配百度服务端 AK",
            )
        }
        if (origin.size < 2 || destination.size < 2) {
            return@withContext RouteResult(
                0.0, 0, true, provider.id, ok = false,
                errorDetail = "坐标不完整",
            )
        }
        val path = when (mode) {
            TravelMode.WALK -> "walking"
            TravelMode.BIKE -> "riding"
            TravelMode.CAR -> "driving"
            TravelMode.TRANSIT -> return@withContext RouteFallback.estimate(
                origin, destination, mode, provider.id,
            )
        }
        // GCJ-02 -> BD-09
        val o = Coordinates.gcj02ToBd09(origin[0], origin[1])
        val d = Coordinates.gcj02ToBd09(destination[0], destination[1])
        // 注意参数顺序：百度是 lat,lng
        val url = URL(
            "https://api.map.baidu.com/directionlite/v1/$path" +
                "?origin=${o[1]},${o[0]}" +
                "&destination=${d[1]},${d[0]}" +
                "&ak=$apiKey",
        )
        request(url)
    }

    private fun request(url: URL): RouteResult {
        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 5_000
            readTimeout = 8_000
        }
        return try {
            val code = conn.responseCode
            if (code !in 200..299) {
                return RouteResult(
                    0.0, 0, true, provider.id, ok = false,
                    errorDetail = "HTTP $code",
                )
            }
            val text = conn.inputStream.bufferedReader().use { it.readText() }
            RouteResponseParser.parseBaidu(text, provider.id)
        } catch (e: Exception) {
            RouteResult(
                0.0, 0, true, provider.id, ok = false,
                errorDetail = e.message ?: "请求失败",
            )
        } finally {
            runCatching { conn.disconnect() }
        }
    }
}
