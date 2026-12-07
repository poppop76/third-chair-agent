package com.thirdchair.location

import org.json.JSONObject

/**
 * 三家路线接口的响应解析。
 *
 * ## 为什么单独抽出来
 *
 * 这是**纯函数**（不碰 Android、不碰网络），
 * 所以能在 JVM 单元测试里跑——
 * 而路线接口最容易错的地方就是**解析**：
 * 字段名三家都不一样、成功标志也不一样
 * （高德是字符串 "1"，百度和腾讯是数字 0）。
 *
 * ## 三家的成功标志不一样（最容易踩的坑）
 *
 * ```
 * 高德   {"status": "1", "info": "OK", "route": {"paths": [...]}}
 *        注意 v5 的时长在 paths[].cost.duration，
 *        顶层那个 duration 是 v3 的老写法
 * 百度   {"status": 0,    "message": "OK", "result": {"routes": [...]}}
 * 腾讯   {"status": 0,    "message": "query ok", "result": {"routes": [...]}}
 * ```
 *
 * 高德的 status 是**字符串**，写成 `"status": 1` 会被当成失败。
 */
object RouteResponseParser {

    /** 解析高德 v5。 */
    fun parseAmap(text: String, providerId: String): RouteResult {
        return try {
            val root = JSONObject(text)
            // 高德：成功是字符串 "1"
            if (root.optString("status") != "1") {
                return fail(providerId, root.optString("info", "接口返回失败"))
            }
            val paths = root.optJSONObject("route")?.optJSONArray("paths")
            if (paths == null || paths.length() == 0) {
                return fail(providerId, "没有可用路线")
            }
            val first = paths.optJSONObject(0) ?: return fail(providerId, "路线格式不对")
            val distance = first.optDouble("distance", 0.0)
            // v5 的时长在 **cost.duration** 里，不在 paths[0].duration。
            // 顶层那个 duration 是 v3 的老写法——留着当兜底（万一高德改版）。
            val duration = first.optJSONObject("cost")?.optInt("duration", 0)
                ?: first.optInt("duration", 0)
            if (distance <= 0.0) return fail(providerId, "路线距离为 0")
            RouteResult(distance, duration, false, providerId, ok = true)
        } catch (e: Exception) {
            fail(providerId, "解析失败")
        }
    }

    /** 解析百度 DirectionLite。 */
    fun parseBaidu(text: String, providerId: String): RouteResult {
        return try {
            val root = JSONObject(text)
            // 百度：成功是数字 0
            if (root.optInt("status", -1) != 0) {
                return fail(providerId, root.optString("message", "接口返回失败"))
            }
            val routes = root.optJSONObject("result")?.optJSONArray("routes")
            if (routes == null || routes.length() == 0) {
                return fail(providerId, "没有可用路线")
            }
            val first = routes.optJSONObject(0) ?: return fail(providerId, "路线格式不对")
            val distance = first.optDouble("distance", 0.0)
            val duration = first.optInt("duration", 0)
            if (distance <= 0.0) return fail(providerId, "路线距离为 0")
            RouteResult(distance, duration, false, providerId, ok = true)
        } catch (e: Exception) {
            fail(providerId, "解析失败")
        }
    }

    /** 解析腾讯位置服务 Web API。 */
    fun parseTencent(text: String, providerId: String): RouteResult {
        return try {
            val root = JSONObject(text)
            // 腾讯：成功是数字 0
            if (root.optInt("status", -1) != 0) {
                return fail(providerId, root.optString("message", "接口返回失败"))
            }
            val routes = root.optJSONObject("result")?.optJSONArray("routes")
            if (routes == null || routes.length() == 0) {
                return fail(providerId, "没有可用路线")
            }
            val first = routes.optJSONObject(0) ?: return fail(providerId, "路线格式不对")
            val distance = first.optDouble("distance", 0.0)
            val duration = first.optInt("duration", 0)
            if (distance <= 0.0) return fail(providerId, "路线距离为 0")
            RouteResult(distance, duration, false, providerId, ok = true)
        } catch (e: Exception) {
            fail(providerId, "解析失败")
        }
    }

    private fun fail(providerId: String, detail: String) = RouteResult(
        distanceMeters = 0.0,
        durationSeconds = 0,
        isEstimated = true,
        providerId = providerId,
        ok = false,
        errorDetail = detail,
    )
}
