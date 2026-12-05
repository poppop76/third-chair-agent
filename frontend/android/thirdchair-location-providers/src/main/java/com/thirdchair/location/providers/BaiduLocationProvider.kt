package com.thirdchair.location.providers

import android.content.Context
import com.baidu.location.BDLocation
import com.baidu.location.LocationClient
import com.baidu.location.LocationClientOption
import com.thirdchair.location.*

/**
 * 百度定位。
 *
 * ## 坐标系
 *
 * 百度原生是 BD-09。我们**向 SDK 要 GCJ-02**（`setCoorType("gcj02")`），
 * 这样拿到的就是对齐过的坐标，不需要我们自己转。
 *
 * 但换算代码还是要留着（`Coordinates.bd09ToGcj02`）：
 * 万一哪天 SDK 版本变化、或者别处又拿到一份 BD-09，
 * 出口那一步统一做换算才是**唯一正确**的做法。
 * 换句话说：**出口归一，不能指望上游永远是干净的**。
 */
class BaiduLocationProvider(context: Context) : ILocationProvider {

    override val provider: MapProvider = MapProvider.BAIDU

    private val appContext: Context = context.applicationContext
    private var client: LocationClient? = null
    private var listener: ILocationProvider.Listener? = null
    private var intervalMillis: Long = DEFAULT_INTERVAL_MILLIS
    private var running = false

    /** 要哪个坐标系。默认要 GCJ-02（跟高德 / 腾讯对齐）。 */
    private val coordinateType = COORD_TYPE_GCJ02

    private val bdListener = object : BDLocation.BDLocationListener {
        override fun onReceiveMessage(location: BDLocation?) {
            val bd = location ?: return
            if (bd.locType != 0) {
                listener?.onError(mapErrorCode(bd.locType), bd.message ?: "")
                return
            }
            listener?.onLocation(toFix(bd))
        }
    }

    override fun start() {
        if (running) return
        val created = runCatching {
            @Suppress("DEPRECATION")
            LocationClient.getInstance(appContext)
        }.getOrElse {
            listener?.onError(ILocationProvider.ERROR_SDK, it.message ?: "百度 SDK 初始化失败")
            return
        }
        client = created
        created.locOption = buildOption()
        created.registerLocationListener(bdListener)
        created.start()
        running = true
    }

    override fun stop() {
        running = false
        runCatching { client?.stop() }
        runCatching { client?.removeLocationListener(bdListener) }
        runCatching { client?.destroy() }
        client = null
    }

    override fun isRunning(): Boolean = running

    override fun setIntervalMillis(interval: Long) {
        val safe = interval.coerceAtLeast(MIN_INTERVAL_MILLIS)
        if (safe == intervalMillis) return
        intervalMillis = safe
        if (running) {
            stop()
            start()
        }
    }

    override fun setListener(listener: ILocationProvider.Listener?) {
        this.listener = listener
    }

    private fun buildOption(): LocationClientOption =
        LocationClientOption().apply {
            setCoorType(coordinateType)
            setScanSpan(intervalMillis)
            setIsOpenGps(true)
            setLocationMode(LocationClientOption.LOCATION_MODE_HIGHT_ACCURACY)
            // 关掉离线缓存定位：它给的可能是几小时前的点，
            // 混进轨迹里就是一条「人在原地」的假停留。
            setNeedDeviceStation(false)
            setNeedWifi(false)
        }

    private fun toFix(bd: BDLocation): LocationFix {
        val lon = bd.longitude
        val lat = bd.latitude
        val native = if (coordinateType == COORD_TYPE_BD09LL) {
            CoordinateSystem.BD09
        } else {
            CoordinateSystem.GCJ02
        }
        val gcj = Coordinates.toGcj02(lon, lat, native)
        return LocationFix(
            timestampMillis = bd.time.takeIf { it > 0 } ?: System.currentTimeMillis(),
            longitude = lon,
            latitude = lat,
            accuracyMeters = if (bd.accuracy.isNaN()) 0f else bd.accuracy,
            speedMps = if (bd.speed.isNaN()) LocationFix.UNKNOWN else bd.speed,
            bearingDegrees = if (bd.direction.isNaN()) LocationFix.UNKNOWN else bd.direction,
            providerId = provider.id,
            nativeCoordinateSystem = native,
            gcj02Longitude = gcj[0],
            gcj02Latitude = gcj[1],
        )
    }

    private fun mapErrorCode(locType: Int): String = when (locType) {
        161 -> ILocationProvider.ERROR_NETWORK
        162 -> ILocationProvider.ERROR_NO_PERMISSION
        else -> ILocationProvider.ERROR_SDK
    }

    companion object {
        const val DEFAULT_INTERVAL_MILLIS = 20_000L
        const val MIN_INTERVAL_MILLIS = 15_000L
        private const val COORD_TYPE_GCJ02 = "gcj02"
        private const val COORD_TYPE_BD09LL = "bd09ll"
    }
}
