package com.thirdchair.location.providers

import android.content.Context
import com.tencent.lbs.location.TencentLocation
import com.tencent.lbs.location.TencentLocationClient
import com.tencent.lbs.location.TencentLocationClientOption
import com.tencent.lbs.location.TencentLocationListener
import com.tencent.lbs.location.TencentLocationListenerListener
import com.thirdchair.location.*

/**
 * 腾讯定位。
 *
 * 腾讯原生是 GCJ-02，**不用换算**。
 *
 * 注意：腾讯 SDK 的定位是「请求式」的——
 * 先 `requestLocationUpdates` 订阅，再由它按间隔回调。
 * 所以「停止」必须**取消订阅**，不然它会自己把 App 唤醒。
 */
class TencentLocationProvider(context: Context) : ILocationProvider {

    override val provider: MapProvider = MapProvider.TENCENT

    private val appContext: Context = context.applicationContext
    private var client: TencentLocationClient? = null
    private var listener: ILocationProvider.Listener? = null
    private var intervalMillis: Long = DEFAULT_INTERVAL_MILLIS
    private var running = false

    private val tencentListener = object : TencentLocationListener {
        override fun onLocationChanged(location: TencentLocation?) {
            val fix = location?.let { toFix(it) } ?: return
            listener?.onLocation(fix)
        }

        override fun onStatusChanged(status: Int, message: String?) {
            // 只把「明确的失败」往上送；status 0 是正常状态。
            if (status == 0) return
            listener?.onError(mapErrorCode(status), message ?: "")
        }
    }

    private val requestListener = object : TencentLocationListenerListener {
        override fun onRequestLocationUpdateSuccess() {
            running = true
        }

        override fun onRequestLocationUpdateFailure(error: TencentLocation) {
            running = false
            listener?.onError(
                ILocationProvider.ERROR_SDK,
                error.message ?: "腾讯定位订阅失败",
            )
        }
    }

    override fun start() {
        if (running) return
        val created = runCatching { TencentLocationClient.create(appContext) }
            .getOrElse {
                listener?.onError(ILocationProvider.ERROR_SDK, it.message ?: "腾讯 SDK 初始化失败")
                return
            }
        client = created
        created.setLocationOption(buildOption())
        created.requestLocationUpdates(tencentListener, intervalMillis, requestListener)
    }

    override fun stop() {
        running = false
        runCatching { client?.cancelLocationUpdates(tencentListener) }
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

    private fun buildOption(): TencentLocationClientOption =
        TencentLocationClientOption().apply {
            // 不同版本常量位置不一样：
            // 老的在 TencentLocationClientOption 上，新的搬到了 LocationAccuracy。
            // 换 SDK 版本时先看这里。
            locationAccuracy = TencentLocationClientOption.GPS
            interval = intervalMillis
            allowMock = false
        }

    private fun toFix(location: TencentLocation): LocationFix {
        val lon = location.longitude
        val lat = location.latitude
        return LocationFix(
            timestampMillis = location.time.takeIf { it > 0 } ?: System.currentTimeMillis(),
            longitude = lon,
            latitude = lat,
            accuracyMeters = if (location.accuracy.isNaN()) 0f else location.accuracy,
            speedMps = if (location.speed.isNaN()) LocationFix.UNKNOWN else location.speed,
            bearingDegrees = if (location.direction.isNaN()) LocationFix.UNKNOWN else location.direction,
            providerId = provider.id,
            nativeCoordinateSystem = CoordinateSystem.GCJ02,
            gcj02Longitude = lon,
            gcj02Latitude = lat,
        )
    }

    private fun mapErrorCode(status: Int): String = when (status) {
        TencentLocationClientOption.ERR_NETWORK -> ILocationProvider.ERROR_NETWORK
        TencentLocationClientOption.ERR_PERMISSION -> ILocationProvider.ERROR_NO_PERMISSION
        else -> ILocationProvider.ERROR_SDK
    }

    companion object {
        const val DEFAULT_INTERVAL_MILLIS = 20_000L
        const val MIN_INTERVAL_MILLIS = 15_000L
    }
}
