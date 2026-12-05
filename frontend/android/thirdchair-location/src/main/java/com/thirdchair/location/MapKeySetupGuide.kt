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
            keyType = "服务平台选「Android 平台」",
            propertyKey = "AMAP_KEY",
            applicationId = applicationId,
            signingSha1 = signingSha1,
            note = "新建应用 -> 添加 key -> 类型选 Android 平台",
        ),
        MapKeySetupStep(
            providerId = MapProvider.BAIDU.id,
            displayName = MapProvider.BAIDU.displayName,
            consoleUrl = "https://lbsyun.baidu.com/apiconsole/key",
            keyType = "类型选「Android 端」",
            propertyKey = "BAIDU_AK",
            applicationId = applicationId,
            signingSha1 = signingSha1,
            note = "应用管理 -> 创建应用 -> Android 端 -> 填包名与 SHA1",
        ),
        MapKeySetupStep(
            providerId = MapProvider.TENCENT.id,
            displayName = MapProvider.TENCENT.displayName,
            consoleUrl = "https://lbs.qq.com/dev/console/quadKey",
            keyType = "产品勾选「定位」（要路线规划就勾「WebServiceAPI」）",
            propertyKey = "TENCENT_KEY",
            applicationId = applicationId,
            signingSha1 = signingSha1,
            note = "应用管理 -> 创建应用 -> 勾产品 -> 填包名与 SHA1",
        ),
    )

    /** 路线规划用的 key（跟定位的 key 不是同一把）。 */
    fun routeKeySteps(
        applicationId: String,
        signingSha1: String,
    ): List<MapKeySetupStep> = listOf(
        MapKeySetupStep(
            providerId = MapProvider.AMAP.id,
            displayName = MapProvider.AMAP.displayName + "（路线规划）",
            consoleUrl = "https://console.amap.com/dev/key/app",
            keyType = "服务平台选「Web 服务」",
            propertyKey = "AMAP_ROUTE_KEY",
            applicationId = applicationId,
            signingSha1 = signingSha1,
            note = "路线接口要另外一把钥匙",
        ),
        MapKeySetupStep(
            providerId = MapProvider.BAIDU.id,
            displayName = MapProvider.BAIDU.displayName + "（路线规划）",
            consoleUrl = "https://lbsyun.baidu.com/apiconsole/key",
            keyType = "类型选「服务端」",
            propertyKey = "BAIDU_ROUTE_AK",
            applicationId = applicationId,
            signingSha1 = signingSha1,
            note = "路线接口要另外一把钥匙",
        ),
        MapKeySetupStep(
            providerId = MapProvider.TENCENT.id,
            displayName = MapProvider.TENCENT.displayName + "（路线规划）",
            consoleUrl = "https://lbs.qq.com/dev/console/quadKey",
            keyType = "产品勾「WebServiceAPI」",
            propertyKey = "TENCENT_ROUTE_KEY",
            applicationId = applicationId,
            signingSha1 = signingSha1,
            note = "路线接口要另外一把钥匙",
        ),
    )
}
