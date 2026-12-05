package com.thirdchair.notify

import android.app.NotificationManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import android.util.Log
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/**
 * 通知上的动作：直接回执卡片。
 *
 * 没有这个接收器的话，用户得打开 App 才能确认——
 * 而很多人不会再打开。
 *
 * ## 为什么不走 RN
 *
 * 应用可能已经被系统杀了（JS 运行时不在）。
 * 所以这里直接请求设备域的 HTTP 接口，
 * 不经过 JS 层。
 *
 * ## 安全
 *
 * - 只能回执**这张卡**（卡的 id 由引擎签发）；
 * - 带令牌只在本机；
 * - 只能做 confirm / decline（契约里只有这两个 action）；
 * - 不会自己拼出文案（文案一律由引擎中的审稿决定）。
 */
class CardConfirmReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        val cardId = intent.getStringExtra(EXTRA_CARD_ID).orEmpty()
        val action = intent.getStringExtra(EXTRA_ACTION).orEmpty()
        val baseUrl = intent.getStringExtra(EXTRA_BASE_URL).orEmpty()
        val token = intent.getStringExtra(EXTRA_TOKEN).orEmpty()
        val notificationId = intent.getIntExtra(EXTRA_NOTIFICATION_ID, 0)
        if (cardId.isBlank() || action.isBlank() || baseUrl.isBlank()) return
        if (action != ACTION_CONFIRM && action != ACTION_DECLINE) return

        // 通知消掉（回执完就不用再看它了）
        runCatching {
            context.getSystemService(NotificationManager::class.java)
                ?.cancel(notificationId)
        }

        // 不能在主线程做网络请求（系统会报 ANR）。
        Thread({
            val ok = confirm(baseUrl, token, cardId, action)
            Log.i(TAG, "card $cardId $action -> ${if (ok) "ok" else "failed"}")
        }, "tc-card-confirm").start()
    }

    /** 调设备域的 /v1/confirm。 */
    private fun confirm(baseUrl: String, token: String,
                        cardId: String, action: String): Boolean {
        var conn: HttpURLConnection? = null
        return try {
            val url = URL(baseUrl.trimEnd('/') + "/v1/confirm")
            conn = (url.openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = 5_000
                readTimeout = 10_000
                doOutput = true
                setRequestProperty("content-type", "application/json")
                setRequestProperty("authorization", "Bearer $token")
            }
            val body = JSONObject()
                .put("id", cardId)
                .put("action", action)
                .toString()
            conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
            val code = conn.responseCode
            if (code !in 200..299) {
                runCatching { conn.errorStream?.use { it.readBytes() } }
                false
            } else {
                conn.inputStream.use { it.readBytes() }
                true
            }
        } catch (e: Exception) {
            Log.w(TAG, "confirm failed: ${e.message}")
            false
        } finally {
            runCatching { conn?.disconnect() }
        }
    }

    companion object {
        private const val TAG = "tc-card-confirm"
        const val EXTRA_CARD_ID = "card_id"
        const val EXTRA_ACTION = "action"
        const val EXTRA_BASE_URL = "base_url"
        const val EXTRA_TOKEN = "token"
        const val EXTRA_NOTIFICATION_ID = "notification_id"
        const val ACTION_CONFIRM = "confirm"
        const val ACTION_DECLINE = "decline"
    }
}
