package com.thirdchair.location

import android.content.Context
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.Bundle
import android.os.Looper

/**
 * 系统定位（Android 自带的 LocationManager）。
 *
 * ## 为什么要有第四家
 *
 * 三家地图 SDK 都是**闭源 AAR**：要用户自己去控制台下载、放进
 * `thirdchair-location-providers/libs/`、再打开那个模块的编译开关。
 * 对于「先跑起来看看」的开源用户来说，这是**最长的一道坎**——
 * 装不上 AAR 就一个点都采不到。
 *
 * 而 Android 自带的 LocationManager 是**系统的一部分**，零依赖、零 key：
 *   - GPS_PROVIDER   精度高，慢
 *   - NETWORK_PROVIDER  快，靠基站/ Wi-Fi 粗略
 * 两个都订上，谁先来用谁——这正是「混合定位」的常规做法。
 *
 * ## 坐标系
 *
 * 系统给的是 **WGS-84**（GPS 原始坐标）。
 * 采集层出口要的是 GCJ-02（跟高德底图一套），
 * 所以这里转一次——跟 `Coordinates.wgs84ToGcj02` 同一套公式。
 *
 * ## 它不是「第三家地图」
 *
 * 它不提供底图、不提供 POI、不提供路线规划——
 * 那些还是高德/百度/腾讯的事。它只负责**采集**这一环。
 */
class SystemLocationProvider(private val context: Context) : ILocationProvider {

    override val provider: MapProvider = MapProvider.SYSTEM

    private val lm: LocationManager? =
        context.getSystemService(Context.LOCATION_SERVICE) as? LocationManager

    private var listener: ILocationProvider.Listener? = null
    private var running = false
    private var intervalMillis = 20_000L

    /** 系统定位不用 key，所以没有「key 缺失」这一种错误。 */
    private inner class SysListener : LocationListener {
        override fun onLocationChanged(location: Location) {
            emit(location)
        }

        @Deprecated("系统在这个版本还这么回调", ReplaceWith(""))
        override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) = Unit

        override fun onProviderEnabled(provider: String) = Unit

        override fun onProviderDisabled(provider: String) {
            // 定位被关了要说出来——不然用户只会觉得「App 坏了」。
            listener?.onError(
                ILocationProvider.ERROR_NO_PERMISSION,
                "系统的定位服务被关了",
            )
        }
    }

    private val sysListener = SysListener()

    private fun emit(location: Location) {
        android.util.Log.i(
            "TCLocation",
            "system fix from ${location.provider} acc=${location.accuracy}",
        )
        val wgs = Coordinates.wgs84ToGcj02(location.longitude, location.latitude)
        val speed = if (location.hasSpeed()) location.speed else LocationFix.UNKNOWN
        val bearing = if (location.hasBearing()) location.bearing else LocationFix.UNKNOWN
        listener?.onLocation(
            LocationFix(
                timestampMillis = location.time.takeIf { it > 0 }
                    ?: System.currentTimeMillis(),
                longitude = location.longitude,
                latitude = location.latitude,
                accuracyMeters = if (location.hasAccuracy()) location.accuracy else 0f,
                speedMps = speed,
                bearingDegrees = bearing,
                providerId = location.provider ?: "system",
                nativeCoordinateSystem = CoordinateSystem.WGS84,
                gcj02Longitude = wgs[0],
                gcj02Latitude = wgs[1],
            ),
        )
    }

    override fun start() {
        if (running) return
        val manager = lm
        if (manager == null) {
            listener?.onError(
                ILocationProvider.ERROR_SDK,
                "这台设备没有定位服务",
            )
            return
        }
        val missing = mutableListOf<String>()
        for (p in providers()) {
            try {
                if (!manager.isProviderEnabled(p)) {
                    missing += p
                    continue
                }
                manager.requestLocationUpdates(
                    p,
                    intervalMillis,
                    0f,
                    sysListener,
                    Looper.getMainLooper(),
                )
            } catch (e: SecurityException) {
                listener?.onError(
                    ILocationProvider.ERROR_NO_PERMISSION,
                    "没有定位权限",
                )
                return
            } catch (e: Exception) {
                // 某个 provider 不可用不算失败——另一个可能能用。
                continue
            }
        }
        if (missing.isNotEmpty() && missing.size == providers().size) {
            android.util.Log.i(
                "TCLocation",
                "system provider 没启动：${missing.joinToString(",")} 都不可用",
            )
            listener?.onError(
                ILocationProvider.ERROR_NO_PERMISSION,
                "系统的定位服务是关着的",
            )
            return
        }
        running = true
        android.util.Log.i("TCLocation", "system provider started")
    }

    override fun stop() {
        if (!running) return
        running = false
        runCatching { lm?.removeUpdates(sysListener) }
    }

    override fun isRunning(): Boolean = running

    override fun setIntervalMillis(interval: Long) {
        // 下限 15 秒：更密并不会更准，只会更费电。
        intervalMillis = interval.coerceAtLeast(15_000L)
        if (running) {
            // 换间隔要重新订一遍。
            stop()
            start()
        }
    }

    override fun setListener(listener: ILocationProvider.Listener?) {
        this.listener = listener
    }

    companion object {
        /**
         * 要订哪几个 provider。
         *
         * **FUSED_PROVIDER**（Android 12+）是系统融合后的位置：
         * 快、准、省电。国产 ROM 的「网络定位」往往被它接管，
         * 只订 GPS + NETWORK 的话，很可能**只有开机那一下有位置**，
         * 之后就再也不给了（实测小米上就是这样）。
         *
         * 老系统没有它，就退回 GPS + NETWORK。
         */
        fun providers(): List<String> {
            val list = mutableListOf<String>()
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                list.add(LocationManager.FUSED_PROVIDER)
            }
            list.add(LocationManager.GPS_PROVIDER)
            list.add(LocationManager.NETWORK_PROVIDER)
            return list
        }
    }
}
