package com.thirdchair.location

/**
 * 定位供应者的抽象。
 *
 * 上层（前台服务、采集器）**只依赖这个接口**，
 * 不直接引用任何一家 SDK 的类——否则换个地图要改十几处代码，
 * 而且三家 SDK 的类名会一路渗进业务层。
 *
 * 生命周期约定：
 *  - [start] 幂等：已经在跑就什么都不做；
 *  - [stop] 幂等：没在跑也不报错；
 *  - [stop] 之后 [start] 必须能重新起来（省电模式切回来就靠这个）。
 */
interface ILocationProvider {

    /** 这一家是谁。 */
    val provider: MapProvider

    /** 开始定位。 */
    fun start()

    /** 停止定位。 */
    fun stop()

    /** 现在是不是在定位。 */
    fun isRunning(): Boolean

    /**
     * 采样间隔（毫秒）。
     *
     * 为什么下限是 15 秒：
     *   更密并不会更准，只会更费电——而且在省电模式触发之前，
     *   就会被厂商的后台管控盯上。所以 15~30 秒是甜区。
     */
    fun setIntervalMillis(interval: Long)

    /** 换监听器。传 null = 不听了。 */
    fun setListener(listener: Listener?)

    interface Listener {
        /** 定位到了。坐标已经归一成 GCJ-02。 */
        fun onLocation(fix: LocationFix)

        /**
         * 出错了。
         *
         * [code] 是稳定的字符串（不是可读文案）——
         * 宿主拿它分支处理，文案自己本地化。
         */
        fun onError(code: String, message: String)
    }

    companion object {
        /** 错误码（宿主分支用）。 */
        const val ERROR_NO_PERMISSION = "no_permission"
        const val ERROR_KEY_INVALID = "key_invalid"
        const val ERROR_NETWORK = "network"
        const val ERROR_SDK = "sdk_error"
        const val ERROR_UNKNOWN = "unknown"
    }
}
