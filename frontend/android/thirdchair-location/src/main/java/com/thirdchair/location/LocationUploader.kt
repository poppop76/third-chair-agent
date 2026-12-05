package com.thirdchair.location

import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.time.Instant

/** 一个要上报的点（已经归一成 GCJ-02）。 */
data class PointPayload(
    val timestampMillis: Long,
    val longitude: Double,
    val latitude: Double,
    val accuracyMeters: Float,
    val speedMps: Float,
    val bearingDegrees: Float,
    val providerId: String,
    val anchor: String = "",
)

/**
 * 把点送到设备域（127.0.0.1 上的 Python 引擎）。
 *
 * ## 为什么走 HTTP 而不是直接调 Python
 *
 * 因为**契约只有一份**：桌面端的 TS 网关和手机端的 Python 服务
 * 暴露的是同一套 `tc-api-v1`。走 HTTP，宿主侧就永远只有一种调用方式，
 * 契约校验也只有一处实现。
 *
 * ## 为什么失败不重试到死
 *
 * 采集是**后台常驻**的：如果网络（其实是本地端口）出问题，
 * 一直重试只会耗电。失败就**留在缓冲里**，下一批一起发。
 * 引擎那边会**按时间戳去重**，所以重复送达没有副作用。
 */
class LocationUploader(
    private val baseUrl: String,
    private val token: String,
) {

    /**
     * 上报一批点。返回成功与否。
     *
     * 必须在**后台线程**调（它会阻塞）。
     */
    fun upload(points: List<PointPayload>, flush: Boolean = false): Boolean {
        if (points.isEmpty() && !flush) return true
        val url = URL(baseUrl.trimEnd('/') + "/v1/observation/points")
        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 5_000
            readTimeout = 10_000
            doOutput = true
            setRequestProperty("content-type", "application/json")
            setRequestProperty("authorization", "Bearer $token")
        }
        return try {
            val body = buildJson(points, flush)
            conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
            val code = conn.responseCode
            if (code in 200..299) {
                conn.inputStream.use { it.readBytes() }
                true
            } else {
                conn.errorStream?.use { it.readBytes() }
                false
            }
        } catch (e: Exception) {
            false
        } finally {
            runCatching { conn.disconnect() }
        }
    }

    private fun buildJson(points: List<PointPayload>, flush: Boolean): String {
        val arr = JSONArray()
        for (p in points) {
            arr.put(
                JSONObject()
                    .put("ts", Instant.ofEpochMilli(p.timestampMillis).toString())
                    .put("lon", p.longitude)
                    .put("lat", p.latitude)
                    .put("accuracy_m", p.accuracyMeters.toDouble())
                    .put("speed_mps", p.speedMps.toDouble())
                    .put("bearing", p.bearingDegrees.toDouble())
                    .put("coord_system", CoordinateSystem.GCJ02.id)
                    .put("provider", p.providerId)
                    .put("anchor", p.anchor),
            )
        }
        return JSONObject()
            .put("points", arr)
            .put("flush", flush)
            .toString()
    }
}
