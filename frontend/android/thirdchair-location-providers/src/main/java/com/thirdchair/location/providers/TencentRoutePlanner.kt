package com.thirdchair.location.providers

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.net.HttpURLConnection
import java.net.URL
import com.thirdchair.location.*

/**
 * 腾讯路径规划（位置服务 Web API v1）。
 *
 * ## 两件跟高德不一样的事
 *
 * 1. **坐标顺序反了**：腾讯要 `lat,lng`，高德要 `lon,lat`。
 * 2. **坐标系是 GCJ-02**：跟高德一样，**不用转**。
 *
 * ## key
 *
 * 要 **WebServiceAPI key**（跟 Android SDK 用的那个 key 不是同一个）。
 */
class TencentRoutePlanner(
    private val apiKey: String,
) : IRoutePlanner {

    override val provider: MapProvider = MapProvider.TENCENT

    override suspend fun plan(
        origin: DoubleArray,
        destination: DoubleArray,
        mode: TravelMode,
    ): RouteResult = withContext(Dispatchers.IO) {
        if (apiKey.isBlank()) {
            return@withContext RouteResult(
                0.0, 0, true, provider.id, ok = false,
                errorDetail = "没配腾讯 WebServiceAPI key",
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
            TravelMode.BIKE -> "biking"
            TravelMode.CAR -> "driving"
            TravelMode.TRANSIT -> return@withContext RouteFallback.estimate(
                origin, destination, mode, provider.id,
            )
        }
        // 腾讯的参数顺序是 lat,lng
        val url = URL(
            "https://apis.map.qq.com/ws/direction/v1/$path/" +
                "?from=${origin[1]},${origin[0]}" +
                "&to=${destination[1]},${destination[0]}" +
                "&key=$apiKey",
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
            RouteResponseParser.parseTencent(text, provider.id)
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
