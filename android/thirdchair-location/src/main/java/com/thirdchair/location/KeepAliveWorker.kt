package com.thirdchair.location

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters

/**
 * 保活兜底：每 15 分钟查一次服务还在不在。
 *
 * ## 为什么还需要它
 *
 * 前台服务在大多数情况下是稳的，但国产 ROM 的「一键清理」、
 * 系统的内存回收、厂商的省电策略都可能把它干掉。
 * 这时候**用户什么都不会察觉**——
 * 只是「行程记录好像没更新了」，而且很难归因。
 *
 * 所以加一道兜底：发现服务没了，就把它拉起来。
 *
 * ## 怎么判断「服务还在不在」
 *
 * 看**心跳**：服务每分钟写一次时间戳到 SharedPreferences。
 * 心跳超过 3 分钟没更新 = 服务不在了。
 *
 * 不用「进程还在不在」判断——那不准：
 * 进程活着不代表服务活着（服务可以被单独停掉），
 * 而且 Android 会随手回收进程，回收不等于服务死了。
 */
class KeepAliveWorker(
    context: Context,
    params: WorkerParameters,
) : CoroutineWorker(context, params) {

    override suspend fun doWork(): Result {
        val ctx = applicationContext
        val prefs = ctx.getSharedPreferences(
            LocationForegroundService.HEARTBEAT_PREFS, Context.MODE_PRIVATE,
        )
        val last = prefs.getLong(LocationForegroundService.HEARTBEAT_KEY, 0L)
        val age = if (last <= 0) Long.MAX_VALUE else System.currentTimeMillis() - last
        if (age < STALE_AFTER_MS) {
            return Result.success()      // 还活着，不用管
        }
        val config = ctx.getSharedPreferences(
            LocationForegroundService.CONFIG_PREFS, Context.MODE_PRIVATE,
        )
        val providerId = config.getString(
            LocationForegroundService.CONFIG_PROVIDER, "",
        ) ?: ""
        val baseUrl = config.getString(
            LocationForegroundService.CONFIG_BASE_URL, "",
        ) ?: ""
        val token = config.getString(
            LocationForegroundService.CONFIG_TOKEN, "",
        ) ?: ""
        if (providerId.isBlank() || baseUrl.isBlank() || token.isBlank()) {
            // 用户从没开过采集 —— 不该擅自拉起来。
            return Result.success()
        }
        val interval = config.getLong(
            LocationForegroundService.CONFIG_INTERVAL_MS, 20_000L,
        )
        val anchor = config.getString(
            LocationForegroundService.CONFIG_ANCHOR, "",
        ) ?: ""
        runCatching {
            LocationForegroundService.start(
                ctx, providerId, baseUrl, token, interval, anchor,
            )
        }
        return Result.success()
    }

    companion object {
        /** 心跳超过这么久没更新，就认为服务死了。 */
        const val STALE_AFTER_MS = 3 * 60_000L
    }
}
