package com.thirdchair.location

import android.content.Context

/**
 * 按供应商造定位实现。
 *
 * ## 为什么用反射，而不是 when 表达式
 *
 * 三家的定位 SDK 是**闭源 AAR**，得从各家控制台手动下载，
 * 没法当普通依赖拉下来。所以它们被拆在独立模块
 * （`thirdchair-location-providers`）里，那个模块默认**不参与编译**——
 * 等用户的 AAR 到位再打开。
 *
 * 那这里就不能写 `when (provider) { AMAP -> AmapLocationProvider(...) }`：
 * 那样核心模块在编译期就得看见那三个类，
 * 等于把 AAR 绑死在每一次构建里——没配 key 的人根本装不了。
 *
 * 反射的代价是一次 `Class.forName`（几十微秒，只在采集启动时发生），
 * 换来的是「没配 SDK 也能编译、能装、能跑」。
 *
 * ## 拿不到实现时返回 null
 *
 * 调用方（前台服务）据此把通知栏写成「这家地图的 SDK 没就位」，
 * 而不是静默失败。
 */
object LocationProviderFactory {

    /** 造一个定位实现；这家没接进来（模块没编 / 类不在）就返回 null。 */
    fun create(provider: MapProvider, context: Context): ILocationProvider? {
        // 系统定位在**核心模块**里（零依赖、零 key），不用反射。
        if (provider == MapProvider.SYSTEM) {
            return SystemLocationProvider(context)
        }
        val className = "com.thirdchair.location.providers.${provider.classSuffix}LocationProvider"
        return try {
            val type = Class.forName(className)
            val ctor = type.getDeclaredConstructor(Context::class.java)
            ctor.newInstance(context) as? ILocationProvider
        } catch (_: Throwable) {
            // 类不存在 = 这个模块没编进来；构造失败 = 这家的 SDK 没配好。
            null
        }
    }

    /** 这个供应商的实现类在不在。 */
    fun isAvailable(provider: MapProvider): Boolean {
        if (provider == MapProvider.SYSTEM) return true
        val className = "com.thirdchair.location.providers.${provider.classSuffix}LocationProvider"
        return try {
            Class.forName(className)
            true
        } catch (_: Throwable) {
            false
        }
    }
}
