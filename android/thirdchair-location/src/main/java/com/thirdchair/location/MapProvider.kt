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
) {
    AMAP(
        id = "amap",
        displayName = "高德地图",
        nativeCoordinateSystem = CoordinateSystem.GCJ02,
        manifestKeyName = "com.amap.api.v2.apikey",
        keyHint = "高德开放平台：控制台 -> 我的应用 -> 添加 key（Android 平台）",
    ),
    BAIDU(
        id = "baidu",
        displayName = "百度地图",
        nativeCoordinateSystem = CoordinateSystem.BD09,
        manifestKeyName = "com.baidu.lbs.API_KEY",
        keyHint = "百度开放平台：应用管理 -> 创建应用 -> Android 端 -> 填包名与 SHA1",
    ),
    TENCENT(
        id = "tencent",
        displayName = "腾讯地图",
        nativeCoordinateSystem = CoordinateSystem.GCJ02,
        manifestKeyName = "com.tencent.lbs.APPKEY",
        keyHint = "腾讯位置服务：应用管理 -> 创建应用 -> 勾选「产品 -> 定位」",
    );

    companion object {
        /** 按 id 找供应商。找不到返回 null（**不猜**）。 */
        fun fromId(id: String?): MapProvider? =
            values().firstOrNull { it.id == id?.trim()?.lowercase() }
    }
}
