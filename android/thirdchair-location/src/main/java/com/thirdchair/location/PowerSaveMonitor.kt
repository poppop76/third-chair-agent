package com.thirdchair.location

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Build
import android.os.PowerManager

/**
 * 省电模式感知。
 *
 * ## 为什么要「主动停」
 *
 * 不同厂商在省电模式下对定位的处置**不一样**：
 *  - 小米 / OPPO：直接杀掉后台定位
 *  - 华为：限制前台服务的存活
 *  - 原生：照常给，但耗电统计会难看
 *
 * 如果只是「被动等着被限制」，用户看到的现象是
 * 「有时候有位置、有时候没有」——无法解释、无法排查。
 *
 * 所以本模块**主动检测、主动停**：
 *  - 停掉底层 SDK 的定位；
 *  - 通知文案改成「省电模式已开启，定位暂停」（用户看得见）；
 *  - 放开 WakeLock，让 CPU 正常休眠；
 *  - 省电模式关掉，自动恢复。
 *
 * ## 为什么还要在定位回调里再查一次
 *
 * 部分厂商 ROM 的省电开关**不发标准广播**，
 * 或者 `isPowerSaveMode()` 的返回值不可靠。
 * 所以定位回调里再查一次当二级保障。
 */
class PowerSaveMonitor(context: Context) {

    private val appContext: Context = context.applicationContext
    private val powerManager: PowerManager? =
        appContext.getSystemService(PowerManager::class.java)

    private var receiver: BroadcastReceiver? = null

    /** 现在是不是省电模式。 */
    fun isPowerSaveMode(): Boolean =
        runCatching { powerManager?.isPowerSaveMode == true }.getOrDefault(false)

    /**
     * 开始监听省电模式的变化。
     *
     * 回调参数是「变化后的状态」。
     */
    fun start(onChanged: (Boolean) -> Unit) {
        stop()
        val r = object : BroadcastReceiver() {
            override fun onReceive(context: Context?, intent: Intent?) {
                if (intent?.action == PowerManager.ACTION_POWER_SAVE_MODE_CHANGED) {
                    onChanged(isPowerSaveMode())
                }
            }
        }
        val filter = IntentFilter(PowerManager.ACTION_POWER_SAVE_MODE_CHANGED)
        runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                appContext.registerReceiver(
                    r, filter, Context.RECEIVER_NOT_EXPORTED,
                )
            } else {
                @Suppress("UnspecifiedRegisterReceiverFlag")
                appContext.registerReceiver(r, filter)
            }
        }
        receiver = r
    }

    /** 停止监听。 */
    fun stop() {
        val r = receiver ?: return
        receiver = null
        runCatching { appContext.unregisterReceiver(r) }
    }
}
