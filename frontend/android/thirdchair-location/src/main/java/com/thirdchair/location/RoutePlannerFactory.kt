package com.thirdchair.location

import android.content.Context

/**
 * 造路径规划实现。
 *
 * ## 怎么挑用哪家
 *
 * 优先用**用户选的那家**（地图供应商里的选择）；
 * 那家没配 Web 服务 key 就**退到有 key 的那家**；
 * 一家都没有 -> 走直线距离 × 系数的兜底。
 *
 * ## 为什么「没配 key」不是「用户没选」
 *
 * 定位 key 和 Web 服务 key 是**两套**（同一个控制台、不同的 key 类型）。
 * 用户可能只配了定位的 key——那他能正常采集，
 * 只是里程停在估算值上。这是**正常状态**，不是故障。
 *
 * ## 反射的理由
 *
 * 跟 LocationProviderFactory 一样：三家的规划器在 providers 模块里，
 * 那个模块要三家的闭源 AAR 才编得过。核心不直接引用它们。
 */
object RoutePlannerFactory {

    /** 造一个能用的规划器；一家都没配 key（或模块没接进来）就返回 null（调用方走兜底）。 */
    fun create(
        context: Context,
        preferred: MapProvider?,
        available: List<MapProvider>,
    ): IRoutePlanner? {
        val order = buildList {
            if (preferred != null) add(preferred)
            addAll(available.filter { it != preferred })
        }
        for (p in order) {
            val key = ProviderAvailability.readRouteKey(context, p)
            if (key.isBlank()) continue
            val planner = reflect(p, key)
            if (planner != null) return planner
        }
        return null
    }

    private fun reflect(provider: MapProvider, apiKey: String): IRoutePlanner? {
        val className = "com.thirdchair.location.providers.${provider.classSuffix}RoutePlanner"
        return try {
            val type = Class.forName(className)
            val ctor = type.getDeclaredConstructor(String::class.java)
            ctor.newInstance(apiKey) as? IRoutePlanner
        } catch (_: Throwable) {
            null
        }
    }
}
