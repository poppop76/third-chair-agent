package com.thirdchair.notify

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import android.util.Log
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/**
 * \u901a\u77e5\u4e0a\u7684\u52a8\u4f5c\uff1a\u76f4\u63a5\u56de\u6267\u5361\u7247\u3002
 *
 * \u6ca1\u6709\u8fd9\u4e2a\u63a5\u6536\u5668\u7684\u8bdd\uff0c\u7528\u6237\u5f97\u6253\u5f00 App \u624d\u80fd\u786e\u8ba4\u2014\u2014
 * \u800c\u5f88\u591a\u4eba\u4e0d\u4f1a\u518d\u6253\u5f00\u3002
 *
 * ## \u4e3a\u4ec0\u4e48\u4e0d\u8d70 RN
 *
 * \u5e94\u7528\u53ef\u80fd\u5df2\u7ecf\u88ab\u7cfb\u7edf\u6740\u4e86\uff08JS \u8fd0\u884c\u65f6\u4e0d\u5728\uff09\u3002
 * \u6240\u4ee5\u8fd9\u91cc\u76f4\u63a5\u8bf7\u6c42\u8bbe\u5907\u57df\u7684 HTTP \u63a5\u53e3\uff0c
 * \u4e0d\u7ecf\u8fc7 JS \u5c42\u3002
 *
 * ## \u5b89\u5168
 *
 * - \u53ea\u80fd\u56de\u6267**\u8fd9\u5f20\u5361**\uff08\u5361\u7684 id \u7531\u5f15\u64ce\u7b7e\u53d1\uff09\uff1b
 * - \u5e26\u4ee4\u724c\u53ea\u5728\u672c\u673a\uff1b
 * - \u53ea\u80fd\u505a confirm / decline\uff08\u5951\u7ea6\u91cc\u53ea\u6709\u8fd9\u4e24\u4e2a action\uff09\uff1b
 * - \u4e0d\u4f1a\u81ea\u5df1\u62fc\u51fa\u6587\u6848\uff08\u6587\u6848\u4e00\u5f8b\u7531\u5f15\u64ce\u4e2d\u7684\u5ba1\u7a3f\u51b3\u5b9a\uff09\u3002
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

        // \u901a\u77e5\u6d88\u6389\uff08\u56de\u6267\u5b8c\u5c31\u4e0d\u7528\u518d\u770b\u5b83\u4e86\uff09
        runCatching {
            context.getSystemService(NotificationManager::class.java)
                ?.cancel(notificationId)
        }

        // \u4e0d\u80fd\u5728\u4e3b\u7ebf\u7a0b\u505a\u7f51\u7edc\u8bf7\u6c42\uff08\u7cfb\u7edf\u4f1a\u62a5 ANR\uff09\u3002
        Thread({
            val ok = confirm(baseUrl, token, cardId, action)
            Log.i(TAG, "card $cardId $action -> ${if (ok) "ok" else "failed"}")
        }, "tc-card-confirm").start()
    }

    /** \u8c03\u8bbe\u5907\u57df\u7684 /v1/confirm\u3002 */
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
