package com.thirdchair.location

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/**
 * 高德路径规划（Web 服务 API v5）。
 *
 * ## 两套 key，别搞混
 *
 *   Android SDK key   编译进 APK，给定位 SDK 用
 *   Web 服务 key      给 HTTPS 路线接口用
 *
 * 同一个控制台，但要**分别创建**（类型不同）。
 * 这里读的是 manifest 里那份——如果只配了 SDK key，
 * 路线接口会返回 `INVALID_USER_KEY`，这时候就退到兜底。
 *
 * ## 为什么要自己发请求
 *
 * 高德 SDK 里的「路线规划」是**画图用的**（要地图 SDK 的鉴权上下文，
 * 还得起地图引擎），我们只要「距离和时长」两个数字，
 * 直接打 Web 服务接口更轻。
 */
class AmapRoutePlanner(
    context: Context,
    private val apiKey: String,
) : IRoutePlanner {

    override val provider: MapProvider = MapProvider.AMAP

    private val appContext = context.applicationContext

    override suspend fun plan(
        origin: DoubleArray,
        destination: DoubleArray,
        mode: TravelMode,
    ): RouteResult = withContext(Dispatchers.IO) {
        if (apiKey.isBlank()) {
            return@withContext RouteResult(
                0.0, 0, true, provider.id, ok = false,
                errorDetail = "没配高德 Web 服务 key",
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
            TravelMode.BIKE -> "bicycling"
            TravelMode.CAR -> "driving"
            // 高德 Web 服务没有「公共交通」这个路径规划类型。
            // 宁可给兜底估算，也不要给一个错的路。
            TravelMode.TRANSIT -> return@withContext RouteFallback.estimate(
                origin, destination, mode, provider.id,
            )
        }
        val url = URL(
            "https://restapi.amap.com/v5/direction/$path" +
                "?origin=${origin[0]},${origin[1]}" +
                "&destination=${destination[0]},${destination[1]}" +
                "&key=$apiKey",
        )
        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 5_000
            readTimeout = 8_000
        }
        try {
            val code = conn.responseCode
            if (code !in 200..299) {
                return@withContext RouteResult(
                    0.0, 0, true, provider.id, ok = false,
                    errorDetail = "HTTP $code",
                )
            }
            val text = conn.inputStream.bufferedReader().use { it.readText() }
            parse(text)
        } catch (e: Exception) {
            RouteResult(
                0.0, 0, true, provider.id, ok = false,
                errorDetail = e.message ?: "请求失败",
            )
        } finally {
            runCatching { conn.disconnect() }
        }
    }

    private fun parse(text: String): RouteResult {
        return try {
            val root = JSONObject(text)
            val status = root.optString("status")
            if (status != "1") {
                return RouteResult(
                    0.0, 0, true, provider.id, ok = false,
                    errorDetail = root.optString("info", "接口返回失败"),
                )
            }
            val paths = root.optJSONObject("route")?.optJSONArray("paths")
            if (paths == null || paths.length() == 0) {
                return RouteResult(
                    0.0, 0, true, provider.id, ok = false,
                    errorDetail = "没有可用路线",
                )
            }
            val first = paths.optJSONObject(0) ?: return RouteResult(
                0.0, 0, true, provider.id, ok = false,
                errorDetail = "路线数据格式不对",
            )
            val distance = first.optDouble("distance", 0.0)
            val duration = first.optInt("duration", 0)
            if (distance <= 0.0) {
                return RouteResult(
                    0.0, 0, true, provider.id, ok = false,
                    errorDetail = "路线距离为 0",
                )
            }
            RouteResult(
                distanceMeters = distance,
                durationSeconds = duration,
                isEstimated = false,
                providerId = provider.id,
                ok = true,
            )
        } catch (e: Exception) {
            RouteResult(
                0.0, 0, true, provider.id, ok = false,
                errorDetail = "解析失败",
            )
        }
    }
}
