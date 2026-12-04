package com.thirdchair.location

/**
 * 坐标系。
 *
 * 三家地图 SDK 吐出来的坐标不是一回事：
 *  - 高德 / 腾讯：GCJ-02（国测局）
 *  - 百度：BD-09
 *
 * 直接混用会让位置偏出**几百米**——而偏几百米的后果不是「显示不准」，
 * 是「在家被算成在路上」「停留被算成移动」，整套行程数据都是错的。
 *
 * 所以：**采集层出口一律换算成 GCJ-02**，别的层不碰坐标系。
 */
enum class CoordinateSystem(val id: String) {
    GCJ02("gcj02"),
    WGS84("wgs84"),
    BD09("bd09");

    companion object {
        fun fromId(id: String?): CoordinateSystem? =
            values().firstOrNull { it.id.equals(id, ignoreCase = true) }
    }
}
