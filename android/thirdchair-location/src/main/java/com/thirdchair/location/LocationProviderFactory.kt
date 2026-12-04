package com.thirdchair.location

import android.content.Context

/**
 * 按供应商造定位实现。
 *
 * **只有这一处**知道「哪家是哪家」——
 * 换一家地图，只需要改这里 + 换一个实现类。
 */
object LocationProviderFactory {

    fun create(provider: MapProvider, context: Context): ILocationProvider =
        when (provider) {
            MapProvider.AMAP -> AmapLocationProvider(context)
            MapProvider.BAIDU -> BaiduLocationProvider(context)
            MapProvider.TENCENT -> TencentLocationProvider(context)
        }
}
