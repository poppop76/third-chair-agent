package com.thirdchair.location

/**
 * 支持的地图供应商。
 *
 * [nativeCoordinateSystem] 是这一家的**原生**坐标系——
 * 采集层拿它做换算，路径规划层拿它决定要不要转成 BD-09 再去问百度。
 *
 * [manifestKeyName] 是这一家的 key 在 AndroidManifest 里放的 meta-data 名字。
 * 三家的 key 都是「包名 + 签名 SHA1」绑定的，所以：
 *  - **调试版和发布版的 SHA1 不一样**，key 要申请两套（或者用同一套的调试 SHA1）；
 *  - 换设备、换构建变体，key 就不成立了。
 */
enum class MapProvider(
    val id: String,
    val displayName: String,
    val nativeCoordinateSystem: CoordinateSystem,
    val manifestKeyName: String,
    val keyHint: String,
    /**
     * **路线规划**用的 key 在 manifest 里的名字。
     *
     * 为什么跟定位的 key 分开：
     *     三家的「定位 SDK key」和「Web 服务 key」是**两把不同的钥匙**
     *     （同一个控制台，但 key 的「服务平台」类型不一样）。
     *     拿定位的 key 去调 Web 服务接口，会被回 INVALID_USER_KEY。
     *
     *     所以用户可能只配了定位的 key——
     *     那他能正常采集，只是里程停在估算值上。**这是正常状态。**
     */
    val routeManifestKeyName: String,
    val routeKeyHint: String,
) {
    AMAP(
        id = "amap",
        displayName = "高德地图",
        nativeCoordinateSystem = CoordinateSystem.GCJ02,
        manifestKeyName = "com.amap.api.v2.apikey",
        keyHint = "高德开放平台：控制台 -> 我的应用 -> 添加 key（Android 平台）",
        routeManifestKeyName = "com.thirdchair.route.amap",
        routeKeyHint = "高德开放平台：添加 key 时服务平台选「Web服务」",
    ),
    BAIDU(
        id = "baidu",
        displayName = "百度地图",
        nativeCoordinateSystem = CoordinateSystem.BD09,
        manifestKeyName = "com.baidu.lbs.API_KEY",
        keyHint = "百度开放平台：应用管理 -> 创建应用 -> Android 端 -> 填包名与 SHA1",
        routeManifestKeyName = "com.thirdchair.route.baidu",
        routeKeyHint = "百度开放平台：应用管理 -> 服务端 AK（不是浏览器端）",
    ),
    TENCENT(
        id = "tencent",
        displayName = "腾讯地图",
        nativeCoordinateSystem = CoordinateSystem.GCJ02,
        manifestKeyName = "com.tencent.lbs.APPKEY",
        keyHint = "腾讯位置服务：应用管理 -> 创建应用 -> 勾选「产品 -> 定位」",
        routeManifestKeyName = "com.thirdchair.route.tencent",
        routeKeyHint = "腾讯位置服务：应用管理 -> 创建应用 -> 启用「路线规划」产品",
    ),

    /**
     * 系统定位。
     *
     * **不是一家地图**——它没有底图、没有 POI、没有路线规划，
     * 只负责「采集」这一环。
     *
     * 为什么把它列进同一个枚举：
     *     用户可能一张地图 SDK 都没装（AAR 要手动下载），
     *     但足迹、停留、行程这些还是要能记。
     *     系统定位零依赖、零 key，装上 APK 就能用。
     *
     * 原生坐标系是 **WGS-84**（GPS 原始），
     * 采集层照样统一换算成 GCJ-02 再往上送。
     */
    SYSTEM(
        id = "system",
        displayName = "系统定位",
        nativeCoordinateSystem = CoordinateSystem.WGS84,
        manifestKeyName = "",
        keyHint = "不需要 key：用 Android 自带的定位服务",
        routeManifestKeyName = "",
        routeKeyHint = "系统定位不提供路线规划",
    );

    companion object {
        /** 按 id 找供应商。找不到返回 null（**不猜**）。 */
        fun fromId(id: String?): MapProvider? =
            values().firstOrNull { it.id == id?.trim()?.lowercase() }
    }

    /**
     * 实现类的类名前缀。
     *
     * 用来拼出 `com.thirdchair.location.providers.<前缀>LocationProvider`——
     * 见 LocationProviderFactory：三家 SDK 是闭源 AAR，核心模块不直接引用它们，
     * 只能按名字反射找。
     */
    val classSuffix: String
        get() = when (this) {
            AMAP -> "Amap"
            BAIDU -> "Baidu"
            TENCENT -> "Tencent"
            SYSTEM -> "System"
        }

    /** 这一家要不要 key。系统定位不要。 */
    val needsKey: Boolean
        get() = this != SYSTEM
}
