package com.thirdchair.location.providers

import android.content.Context
import com.amap.location.AMapLocation
import com.amap.location.AMapLocationClient
import com.amap.location.AMapLocationClientOption
import com.amap.location.AMapLocationListener
import com.thirdchair.location.*

/**
 * 高德定位。
 *
 * 高德原生就是 GCJ-02，**不用换算**。
 *
 * ## 为什么不用高德自带的后台定位服务
 *
 * 高德有 `enableBackgroundLocation()`（它自己的常驻服务），
 * 百度有 `enableLocInForeground()`。本模块**都不用**，
 * 因为我们自己有前台服务（`LocationForegroundService`）：
 *  - 两套常驻服务会**互相打架**（两个前台通知、两个 WakeLock）；
 *  - 省电感知、采样间隔、上报节流这些策略我们自己要控制；
 *  - 通知栏只需要一个，那应该是我们的（写清楚「正在采集定位」）。
 *
 * 高德 SDK 只用来「取一个点」，其余都归我们管。
 */
class AmapLocationProvider(context: Context) : ILocationProvider {

    override val provider: MapProvider = MapProvider.AMAP

    private val appContext: Context = context.applicationContext
    private var client: AMapLocationClient? = null
    private var listener: ILocationProvider.Listener? = null
    private var intervalMillis: Long = DEFAULT_INTERVAL_MILLIS
    private var running = false

    private val amapListener = object : AMapLocationListener {
        override fun onLocation(location: AMapLocation?) {
            val fix = location?.let { toFix(it) } ?: return
            listener?.onLocation(fix)
        }

        override fun onError(error: Int, message: String?) {
            listener?.onError(mapErrorCode(error), message ?: "")
        }
    }

    override fun start() {
        if (running) return
        // 隐私合规：2021 年起高德 SDK 必须先「同意隐私政策」才能用。
        // 第一次启动时弹一次同意框，同意之后记下来（这两个调用就是干这个的）。
        runCatching {
            AMapLocationClient.updatePrivacyShow(appContext, true, true)
            AMapLocationClient.updatePrivacyAgree(appContext)
        }
        val created = runCatching { AMapLocationClient.getInstance(appContext) }
            .getOrElse {
                listener?.onError(ILocationProvider.ERROR_SDK, it.message ?: "高德 SDK 初始化失败")
                return
            }
        client = created
        created.setLocationOption(buildOption())
        created.setLocationListener(amapListener)
        created.startLocation()
        running = true
    }

    override fun stop() {
        running = false
        runCatching { client?.stopLocation() }
        runCatching { client?.setLocationListener(null) }
        // 客户端本身不复用：省电模式切回来要重新起，
        // 重新起一个干净的实例比「停了再开」可靠。
        runCatching { client?.onDestroy() }
        client = null
    }

    override fun isRunning(): Boolean = running

    override fun setIntervalMillis(interval: Long) {
        val safe = interval.coerceAtLeast(MIN_INTERVAL_MILLIS)
        if (safe == intervalMillis) return
        intervalMillis = safe
        // 已经在跑的话要重建：SDK 的 interval 在建 client 时定，
        // 改它得重新配一次（stop + start）。
        if (running) {
            stop()
            start()
        }
    }

    override fun setListener(listener: ILocationProvider.Listener?) {
        this.listener = listener
    }

    private fun buildOption(): AMapLocationClientOption =
        AMapLocationClientOption().apply {
            locationMode = AMapLocationClientOption.LOCATION_MODE_Hight_Accuracy
            interval = intervalMillis
            isOnceLocation = false
            isOnceLocationLatest = false
        }

    private fun toFix(location: AMapLocation): LocationFix {
        val lon = location.longitude
        val lat = location.latitude
        val speed = if (location.speed.isNaN()) LocationFix.UNKNOWN else location.speed
        val bearing = if (location.bearing.isNaN()) LocationFix.UNKNOWN else location.bearing
        return LocationFix(
            timestampMillis = location.time.takeIf { it > 0 } ?: System.currentTimeMillis(),
            longitude = lon,
            latitude = lat,
            accuracyMeters = if (location.accuracy.isNaN()) 0f else location.accuracy,
            speedMps = speed,
            bearingDegrees = bearing,
            providerId = provider.id,
            nativeCoordinateSystem = CoordinateSystem.GCJ02,
            gcj02Longitude = lon,
            gcj02Latitude = lat,
        )
    }

    private fun mapErrorCode(code: Int): String = when (code) {
        10001 -> ILocationProvider.ERROR_KEY_INVALID      // KEY 不对
        10002 -> ILocationProvider.ERROR_SDK               // 服务不可用
        10003 -> ILocationProvider.ERROR_NETWORK          // 网络失败
        12 -> ILocationProvider.ERROR_NO_PERMISSION       // 权限没给
        else -> ILocationProvider.ERROR_SDK
    }

    companion object {
        const val DEFAULT_INTERVAL_MILLIS = 20_000L
        const val MIN_INTERVAL_MILLIS = 15_000L
    }
}
