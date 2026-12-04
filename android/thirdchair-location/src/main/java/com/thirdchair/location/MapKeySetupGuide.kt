package com.thirdchair.location

/**
 * 一家地图的 key 申请指引。
 *
 * ## 这个产品为什么需要它
 *
 * 这是**开源项目**，地图 key **不归项目所有**——
 * 每个用户用自己的 key（用自己的账号、自己的额度、
 * 自己的隐私边界）。所以：
 *
 *   - 仓库里**没有**任何 key；
 *   - 发行包里也**没有**（CI 构建全是空串）；
 *   - 每个用户克隆之后填自己的 key，自己构建。
 *
 * 那用户从哪知道「去哪儿申请、填什么、填哪个包名」？
 * 就是这个类——设置页直接把它渲染成一张「申请清单」。
 *
 * ## 为什么不在 App 里让用户直接输 key
 *
 * 因为**三家的 SDK 都只从 AndroidManifest 的 meta-data 读 key**，
 * 没有运行时设置 key 的官方接口。
 * 所以 key 只能编译期进去——
 * 那 App 里能做的最有价值的事，就是
 * **把「要填什么」清清楚楚地摆在用户面前**，
 * 外加**把 SHA1 替他算好**（见 [AppSignature]）。
 */
data class MapKeySetupStep(
    val providerId: String,
    val displayName: String,
    /** 去哪申请。 */
    val consoleUrl: String,
    /** 平台上要选的关键类型。填错的话接口会回 key 无效。 */
    val keyType: String,
    /** 填进 local.properties 的键名。 */
    val propertyKey: String,
    /** 要填的包名。 */
    val applicationId: String,
    /** 要填的签名 SHA1。 */
    val signingSha1: String,
    /** 一句话提示。 */
    val note: String,
)

object MapKeySetupGuide {

    /**
     * 生成三家的申请清单。
     *
     * [applicationId] / [signingSha1] 由调用方从 [AppSignature] 取
     * （测试的时候可以随便传）。
     */
    fun steps(
        applicationId: String,
        signingSha1: String,
    ): List<MapKeySetupStep> = listOf(
        MapKeySetupStep(
            providerId = MapProvider.AMAP.id,
            displayName = MapProvider.AMAP.displayName,
            consoleUrl = "https://console.amap.com/dev/key/app",
            keyType = "\u670d\u52a1\u5e73\u53f0\u9009\u300cAndroid \u5e73\u53f0\u300d",
            propertyKey = "AMAP_KEY",
            applicationId = applicationId,
            signingSha1 = signingSha1,
            note = "\u65b0\u5efa\u5e94\u7528 -> \u6dfb\u52a0 key -> \u7c7b\u578b\u9009 Android \u5e73\u53f0",
        ),
        MapKeySetupStep(
            providerId = MapProvider.BAIDU.id,
            displayName = MapProvider.BAIDU.displayName,
            consoleUrl = "https://lbsyun.baidu.com/apiconsole/key",
            keyType = "\u7c7b\u578b\u9009\u300cAndroid \u7aef\u300d",
            propertyKey = "BAIDU_AK",
            applicationId = applicationId,
            signingSha1 = signingSha1,
            note = "\u5e94\u7528\u7ba1\u7406 -> \u521b\u5efa\u5e94\u7528 -> Android \u7aef -> \u586b\u5305\u540d\u4e0e SHA1",
        ),
        MapKeySetupStep(
            providerId = MapProvider.TENCENT.id,
            displayName = MapProvider.TENCENT.displayName,
            consoleUrl = "https://lbs.qq.com/dev/console/quadKey",
            keyType = "\u4ea7\u54c1\u52fe\u9009\u300c\u5b9a\u4f4d\u300d\uff08\u8981\u8def\u7ebf\u89c4\u5212\u5c31\u52fe\u300cWebServiceAPI\u300d\uff09",
            propertyKey = "TENCENT_KEY",
            applicationId = applicationId,
            signingSha1 = signingSha1,
            note = "\u5e94\u7528\u7ba1\u7406 -> \u521b\u5efa\u5e94\u7528 -> \u52fe\u4ea7\u54c1 -> \u586b\u5305\u540d\u4e0e SHA1",
        ),
    )

    /** 路线规划用的 key（跟定位的 key 不是同一把）。 */
    fun routeKeySteps(
        applicationId: String,
        signingSha1: String,
    ): List<MapKeySetupStep> = listOf(
        MapKeySetupStep(
            providerId = MapProvider.AMAP.id,
            displayName = MapProvider.AMAP.displayName + "\uff08\u8def\u7ebf\u89c4\u5212\uff09",
            consoleUrl = "https://console.amap.com/dev/key/app",
            keyType = "\u670d\u52a1\u5e73\u53f0\u9009\u300cWeb \u670d\u52a1\u300d",
            propertyKey = "AMAP_ROUTE_KEY",
            applicationId = applicationId,
            signingSha1 = signingSha1,
            note = "\u8def\u7ebf\u63a5\u53e3\u8981\u53e6\u5916\u4e00\u628a\u94a5\u5319",
        ),
        MapKeySetupStep(
            providerId = MapProvider.BAIDU.id,
            displayName = MapProvider.BAIDU.displayName + "\uff08\u8def\u7ebf\u89c4\u5212\uff09",
            consoleUrl = "https://lbsyun.baidu.com/apiconsole/key",
            keyType = "\u7c7b\u578b\u9009\u300c\u670d\u52a1\u7aef\u300d",
            propertyKey = "BAIDU_ROUTE_AK",
            applicationId = applicationId,
            signingSha1 = signingSha1,
            note = "\u8def\u7ebf\u63a5\u53e3\u8981\u53e6\u5916\u4e00\u628a\u94a5\u5319",
        ),
        MapKeySetupStep(
            providerId = MapProvider.TENCENT.id,
            displayName = MapProvider.TENCENT.displayName + "\uff08\u8def\u7ebf\u89c4\u5212\uff09",
            consoleUrl = "https://lbs.qq.com/dev/console/quadKey",
            keyType = "\u4ea7\u54c1\u52fe\u300cWebServiceAPI\u300d",
            propertyKey = "TENCENT_ROUTE_KEY",
            applicationId = applicationId,
            signingSha1 = signingSha1,
            note = "\u8def\u7ebf\u63a5\u53e3\u8981\u53e6\u5916\u4e00\u628a\u94a5\u5319",
        ),
    )
}
