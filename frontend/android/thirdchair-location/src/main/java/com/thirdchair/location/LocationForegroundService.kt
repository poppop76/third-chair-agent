package com.thirdchair.location

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit

/**
 * 后台采集的前台服务。
 *
 * ## 为什么必须是前台服务
 *
 * Android 8.0 起，后台应用拿不到连续的位置更新
 * （只有几分钟一次的机会，且不可控）。
 * 唯一稳定的做法就是**前台服务 + 常驻通知**。
 * 这不是「可选的优化」——「持续记录行程」本来就是产品的核心功能。
 *
 * ## 服务里做什么
 *
 *   1. 起 [ILocationProvider]（按用户选的那家地图）
 *   2. 收到点 -> 攒批 -> 送到设备域（127.0.0.1 的 Python 引擎）
 *   3. 盯着省电模式：省电 -> 停采集 + 改通知文案；恢复 -> 继续
 *   4. 每分钟写一次心跳（给保活兜底 worker 判断服务还在不在）
 *
 * ## 关于 WakeLock
 *
 * **这里不常驻持有 PARTIAL_WAKE_LOCK。**
 *
 * 常驻持有会让 CPU 永远不睡——那正是这个功能要避免的耗电。
 * 定位 SDK 自己会调度唤醒（AlarmManager / JobScheduler），
 * 拿到点之后立刻释放，CPU 就能回到休眠。
 *
 * 省电模式下更是一个都不持有。
 */
class LocationForegroundService : Service() {

    companion object {
        const val ACTION_START = "com.thirdchair.location.action.START"
        const val ACTION_STOP = "com.thirdchair.location.action.STOP"
        const val ACTION_FLUSH = "com.thirdchair.location.action.FLUSH"

        const val EXTRA_PROVIDER = "extra_provider"
        const val EXTRA_INTERVAL_MILLIS = "extra_interval_millis"
        const val EXTRA_BASE_URL = "extra_base_url"
        const val EXTRA_TOKEN = "extra_token"
        const val EXTRA_ANCHOR = "extra_anchor"

        const val CHANNEL_ID = "tc_location"
        const val NOTIFICATION_ID = 4101

        /** 心跳：给保活 worker 判断服务还活着没有。 */
        const val HEARTBEAT_PREFS = "tc_location_heartbeat"
        const val HEARTBEAT_KEY = "last_beat"

        /**
         * 启动参数：给保活 worker 用。
         *
         * worker 被系统拉起来的时候，手上只有 Context，
         * 不知道该起哪个地图、用哪个地址和令牌——
         * 所以服务启动时把参数存一份在这儿。
         */
        const val CONFIG_PREFS = "tc_location_config"
        const val CONFIG_PROVIDER = "provider"
        const val CONFIG_BASE_URL = "base_url"
        const val CONFIG_TOKEN = "token"
        const val CONFIG_INTERVAL_MS = "interval_ms"
        const val CONFIG_ANCHOR = "anchor"
        const val HEARTBEAT_INTERVAL_MS = 60_000L

        /** 日志标签。 */
        const val TAG = "TCLocation"

        /** 攒多少个点就送一次。 */
        const val BATCH_SIZE = 20

        /**
         * 最多攒多久（毫秒）。攒着不送等于丢数据。
         *
         * 60 秒：用户在地图上看到的轨迹，最多落后一分钟。
         * 再长就变成「明明在动，界面却一动不动」。
         */
        const val BATCH_MAX_AGE_MS = 60_000L

        /** 多久检查一次「该送了没」。 */
        const val FLUSH_CHECK_INTERVAL_MS = 15_000L

        /**
         * 起服务。
         *
         * 用 `startForegroundService`（不是 `startService`）：
         * Android 8+ 后台启动的服务必须**在 5 秒内**调 `startForeground`，
         * 否则系统会判它「Anr」并杀掉，还弹一个「应用已在后台运行」的提示。
         */
        fun start(
            context: Context,
            providerId: String,
            baseUrl: String,
            token: String,
            intervalMillis: Long = 20_000L,
            anchor: String = "",
        ) {
            val intent = Intent(context, LocationForegroundService::class.java).apply {
                action = ACTION_START
                putExtra(EXTRA_PROVIDER, providerId)
                putExtra(EXTRA_BASE_URL, baseUrl)
                putExtra(EXTRA_TOKEN, token)
                putExtra(EXTRA_INTERVAL_MILLIS, intervalMillis)
                putExtra(EXTRA_ANCHOR, anchor)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }

        fun stop(context: Context) {
            val intent = Intent(context, LocationForegroundService::class.java).apply {
                action = ACTION_STOP
            }
            context.startService(intent)
        }
    }

    private var provider: ILocationProvider? = null
    private var powerSaveMonitor: PowerSaveMonitor? = null
    private var uploader: LocationUploader? = null
    private var scheduler: ScheduledExecutorService? = null

    private val pending = ArrayList<PointPayload>()
    private var lastPointAt = 0L
    /**
     * 缓冲里**最早**那个点的时间。
     *
     * 为什么不能只用 lastPointAt：
     *     「攒够多久就送」看的是**最早那个点等了多久**，
     *     不是最新的等了多久。
     *     只看 lastPointAt 的话，只要点一直在来，
     *     `now - lastPointAt` 永远是几秒 -> 永远不满足条件 ->
     *     攒到 20 个点才送。用户一直在动的时候，
     *     数据会**一直躺在内存里**，引擎那边看到的轨迹是断的。
     */
    private var firstPointAt = 0L
    private var pausedByPowerSave = false
    private var currentProviderId: String = ""
    /** 设备域的地址（记一份，日志用）。 */
    private var engineBaseUrl: String = ""
    private var intervalMillis: Long = 20_000L
    private var anchor: String = ""

    private val listener = object : ILocationProvider.Listener {
        override fun onLocation(fix: LocationFix) {
            onFix(fix)
        }

        override fun onError(code: String, message: String) {
            // 出错不静默：通知栏上体现出来，
            // 否则用户只会觉得「有时候没位置」却不知道为什么。
            updateNotification(extra = "定位出错：$code")
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        powerSaveMonitor = PowerSaveMonitor(this)
        scheduler = Executors.newSingleThreadScheduledExecutor()
        scheduler?.scheduleWithFixedDelay(
            { heartbeat() }, HEARTBEAT_INTERVAL_MS, HEARTBEAT_INTERVAL_MS,
            TimeUnit.MILLISECONDS,
        )
        // **定期检查该不该送**。
        //
        // 之前只有「攒够 20 个点」才会送——
        // 用户站着不动（或者系统给点很慢）的时候，
        // 这批点会**一直躺在内存里**，引擎那边看到的轨迹是断的。
        // 「攒够多久就送」这个条件之前是死代码：没人调用它。
        scheduler?.scheduleWithFixedDelay(
            { flush(force = false) }, FLUSH_CHECK_INTERVAL_MS,
            FLUSH_CHECK_INTERVAL_MS, TimeUnit.MILLISECONDS,
        )
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopEverything()
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_FLUSH -> {
                flush(force = true)
                return START_STICKY
            }
            else -> {
                // 必须在 5 秒内前台化，否则被系统当成 ANR 杀掉。
                startForegroundCompat()
                intent?.let { configure(it) }
            }
        }
        return START_STICKY
    }

    private fun configure(intent: Intent) {
        val providerId = intent.getStringExtra(EXTRA_PROVIDER) ?: currentProviderId
        val baseUrl = intent.getStringExtra(EXTRA_BASE_URL)
        val token = intent.getStringExtra(EXTRA_TOKEN)
        val interval = intent.getLongExtra(EXTRA_INTERVAL_MILLIS, intervalMillis)
        anchor = intent.getStringExtra(EXTRA_ANCHOR) ?: anchor

        if (baseUrl != null && token != null) {
            engineBaseUrl = baseUrl
            uploader = LocationUploader(baseUrl, token)
            persistConfig(providerId, baseUrl, token, intervalMillis, anchor)
        }
        intervalMillis = interval.coerceAtLeast(15_000L)

        if (providerId.isNotEmpty() && providerId != currentProviderId) {
            stopProvider()
            currentProviderId = providerId
        }
        val mp = MapProvider.fromId(currentProviderId)
        if (mp != null) {
            // 没配 key 就**不启动**——
            // 启动了也取不到位置，只会在日志里留一堆
            // 「KEY 错」。而且用户看到的必须是一句可执行的话：
            // 「你还没配地图 key」。
            if (mp.needsKey && ProviderAvailability.readKey(this, mp).isBlank()) {
                stopProvider()
                provider = null
                updateNotification(extra = "还没配地图 key（"
                    + "在「我的」里按提示配置）")
                return
            }
            val p = provider ?: LocationProviderFactory.create(mp, this)?.also {
                it.setListener(listener)
                provider = it
            }
            if (p == null) {
                // 这家的实现模块没接进来（SDK 没就位）。
                stopProvider()
                provider = null
                updateNotification(extra = mp.displayName + " 的定位模块还没接进来")
                return
            }
            p.setIntervalMillis(intervalMillis)
            if (!pausedByPowerSave) {
                p.start()
            }
        }
        startPowerSaveWatch()
        updateNotification()
    }

    // ---------- 省电模式 ----------

    private fun startPowerSaveWatch() {
        val monitor = powerSaveMonitor ?: return
        monitor.start { enabled ->
            onPowerSaveChanged(enabled)
        }
        // 初始状态也要看一眼：
        // 用户可能早就开着省电模式，我们启动时就不该开始采集。
        onPowerSaveChanged(monitor.isPowerSaveMode())
    }

    private fun onPowerSaveChanged(enabled: Boolean) {
        if (enabled == pausedByPowerSave) return
        pausedByPowerSave = enabled
        if (enabled) {
            // 主动停：不等系统来限制。
            stopProvider()
            updateNotification(extra = "省电模式已开启，定位暂停")
        } else {
            provider?.start()
            updateNotification()
        }
    }

    // ---------- 采点 ----------

    private fun onFix(fix: LocationFix) {
        // 二级保障：有些 ROM 不发省电广播，
        // 这里再查一次，命中就立刻停。
        if (!pausedByPowerSave && powerSaveMonitor?.isPowerSaveMode() == true) {
            onPowerSaveChanged(true)
            return
        }
        val payload = PointPayload(
            timestampMillis = fix.timestampMillis,
            longitude = fix.gcj02Longitude,
            latitude = fix.gcj02Latitude,
            accuracyMeters = fix.accuracyMeters,
            speedMps = fix.speedMps,
            bearingDegrees = fix.bearingDegrees,
            providerId = fix.providerId,
            anchor = anchor,
        )
        synchronized(pending) {
            if (pending.isEmpty()) {
                firstPointAt = System.currentTimeMillis()
            }
            pending.add(payload)
            lastPointAt = System.currentTimeMillis()
        }
        android.util.Log.i(
            TAG,
            "fix ${payload.providerId} acc=${payload.accuracyMeters} pending=${pending.size}",
        )
        if (pending.size >= BATCH_SIZE) {
            flush(force = false)
        }
    }

    /**
     * 把攒着的点送出去。
     *
     * force=true 表示「采集结束了，剩下的也要送」（带 flush=true，
     * 引擎那边会把还开着的段落结算掉）。
     */
    private fun flush(force: Boolean) {
        val batch: List<PointPayload>
        synchronized(pending) {
            if (pending.isEmpty()) return
            // **最早那个点**等了多久——不是最新的。
            val tooOld = firstPointAt > 0 &&
                (System.currentTimeMillis() - firstPointAt) > BATCH_MAX_AGE_MS
            if (!force && !tooOld && pending.size < BATCH_SIZE) return
            batch = ArrayList(pending)
            pending.clear()
            firstPointAt = 0L
        }
        android.util.Log.i(TAG, "flush ${batch.size} 个点 -> $engineBaseUrl")
        val up = uploader ?: return
        Thread {
            // 失败不重试：点已经不在本地了也不会丢——
            // 引擎那边按时间戳去重，重发没有副作用。
            // 这里丢的是「这一批」，下一批会带上新的点继续。
            up.upload(batch, flush = force)
        }.start()
    }

    // ---------- 生命周期 ----------

    private fun stopProvider() {
        provider?.stop()
    }

    private fun stopEverything() {
        flush(force = true)
        stopProvider()
        powerSaveMonitor?.stop()
        scheduler?.shutdownNow()
        scheduler = null
        clearHeartbeat()
    }

    override fun onDestroy() {
        stopEverything()
        super.onDestroy()
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        // 用户从最近任务里划掉 App：服务默认也会被停，
        // 这里明确停干净，别留一个僵尸服务在后台采集。
        stopEverything()
        super.onTaskRemoved(rootIntent)
    }

    // ---------- 心跳（给保活 worker 用） ----------

    private fun heartbeat() {
        runCatching {
            getSharedPreferences(HEARTBEAT_PREFS, Context.MODE_PRIVATE)
                .edit()
                .putLong(HEARTBEAT_KEY, System.currentTimeMillis())
                .apply()
        }
    }

    /** 把启动参数存下来（保活 worker 要靠它重新拉起服务）。 */
    private fun persistConfig(
        providerId: String,
        baseUrl: String,
        token: String,
        interval: Long,
        anchor: String,
    ) {
        runCatching {
            getSharedPreferences(CONFIG_PREFS, Context.MODE_PRIVATE)
                .edit()
                .putString(CONFIG_PROVIDER, providerId)
                .putString(CONFIG_BASE_URL, baseUrl)
                .putString(CONFIG_TOKEN, token)
                .putLong(CONFIG_INTERVAL_MS, interval)
                .putString(CONFIG_ANCHOR, anchor)
                .apply()
        }
    }

    private fun clearHeartbeat() {
        runCatching {
            getSharedPreferences(HEARTBEAT_PREFS, Context.MODE_PRIVATE)
                .edit()
                .remove(HEARTBEAT_KEY)
                .apply()
        }
    }

    // ---------- 通知 ----------

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val channel = NotificationChannel(
            CHANNEL_ID,
            "行程记录",
            // LOW：不要声音、不要横幅。它是「常驻状态」，不是「打扰」。
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            description = "后台记录行程时显示"
            setShowBadge(false)
        }
        val nm = getSystemService(NotificationManager::class.java)
        nm?.createNotificationChannel(channel)
    }

    private fun startForegroundCompat() {
        val notification = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            ServiceCompat.startForeground(
                this, NOTIFICATION_ID, notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION,
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    private fun buildNotification(extra: String = ""): Notification {
        val builder = NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle(if (pausedByPowerSave) "行程记录（已暂停）" else "正在记录行程")
            .setContentText(extra.ifEmpty { "保持后台定位，用于整理你的行程" })
            .setSmallIcon(android.R.drawable.ic_menu_mylocation)
            .setOngoing(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
        val stopIntent = PendingIntent.getService(
            this, 1,
            Intent(this, LocationForegroundService::class.java).apply {
                action = ACTION_STOP
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        builder.addAction(0, "停止记录", stopIntent)
        return builder.build()
    }

    private fun updateNotification(extra: String = "") {
        val nm = getSystemService(NotificationManager::class.java) ?: return
        runCatching { nm.notify(NOTIFICATION_ID, buildNotification(extra)) }
    }
}
