package com.thirdchair.notify

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.lifecycle.ProcessLifecycleOwner

/**
 * \u628a\u300c\u5f85\u786e\u8ba4\u7684\u5361\u7247\u300d\u53d8\u6210**\u624b\u673a\u7cfb\u7edf\u63d0\u793a**\u3002
 *
 * ## \u4e3a\u4ec0\u4e48\u9700\u8981\u8fd9\u4e2a
 *
 * \u5361\u7247\u751f\u5728\u5bf9\u8bdd\u91cc\uff0c\u4f46\u5bf9\u8bdd\u7ed3\u675f\u540e\u5e94\u7528\u5f80\u540e\u53f0\u4e00\u8fb9\uff0c
 * \u7528\u6237\u53ef\u80fd\u5df2\u7ecf\u5c31\u53bb\u5e72\u522b\u7684\u4e8b\u4e86\u3002
 * \u6ca1\u6709\u7cfb\u7edf\u63d0\u793a\uff0c\u90a3\u5f20\u5361\u5c31\u53ea\u80fd\u7b49\u4e0b\u6b21\u6253\u5f00 App \u624d\u770b\u5f97\u5230\u2014\u2014
 * \u800c\u5f88\u591a\u4eba\u5c31\u4e0d\u4f1a\u518d\u6253\u5f00\u4e86\u3002
 *
 * \u6240\u4ee5\uff1a**\u5f85\u529e\u8981\u81ea\u5df1\u5f80\u524d\u4e00\u4e0b**\u3002
 *
 * ## \u4e0d\u5728\u524d\u53f0\u65f6\u4e0d\u53d1
 *
 * \u5e94\u7528\u5728\u524d\u53f0\u65f6\uff0c\u5361\u7247\u5c31\u5728\u754c\u9762\u4e0a\u770b\u5f97\u5230\u2014\u2014
 * \u518d\u53d1\u4e00\u6761\u901a\u77e5\uff0c\u5c31\u662f\u5728\u5f80\u4eba\u773c\u524d\u5806\u566a\u97f3\u3002
 * \u6240\u4ee5\u53ea\u5728**\u5e94\u7528\u4e0d\u5728\u524d\u53f0**\u65f6\u624d\u53d1\u3002
 */
class CardNotificationManager(
    private val context: Context,
    /** \u8bbe\u5907\u57df\u7684\u5730\u5740\uff08\u5982 http://127.0.0.1:8123\uff09\u3002 */
    private val engineBaseUrl: String,
    /** \u8bbe\u5907\u57df\u7684\u4ee4\u724c\u3002 */
    private val engineToken: String,
    /** \u70b9\u53d6\u901a\u77e5\u65f6\u6253\u5f00 App \u7684\u610f\u56fe\u3002\u7559\u7a7a\u5c31\u4e0d\u6253\u5f00\u3002 */
    private val openAppIntent: Intent? = null,
) {

    private val manager: NotificationManager =
        context.getSystemService(NotificationManager::class.java)

    init {
        ensureChannel()
    }

    /** \u901a\u77e5\u6e20\u9053\u3002 */
    private fun ensureChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val channel = NotificationChannel(
            CHANNEL_ID,
            "\u5f85\u786e\u8ba4",
            // \u9ed8\u8ba4\u4f18\u5148\u7ea7\uff1a\u4f1a\u5f39\u51fa\u6761\uff08heads-up\uff09\u3002
            // \u5b83\u5c31\u662f\u300c\u4f60\u8fd8\u6709\u4e00\u53e5\u6ca1\u9012\u300d\u8fd9\u4ef6\u4e8b\uff0c
            // \u7528\u6237\u5e94\u8be5\u770b\u5f97\u89c1\u3002
            NotificationManager.IMPORTANCE_DEFAULT,
        ).apply {
            description = "\u7b49\u4f60\u786e\u8ba4\u7684\u5361\u7247\uff08\u8bb0\u4e00\u4ef6\u4e8b\u3001\u9012\u4e00\u53e5\u8bdd\uff09"
            enableVibration(true)
        }
        manager?.createNotificationChannel(channel)
    }

    /** \u5e94\u7528\u73b0\u5728\u5728\u4e0d\u5728\u524d\u53f0\u3002 */
    private fun inForeground(): Boolean =
        ProcessLifecycleOwner.get().lifecycle.currentState
            .isAtLeast(androidx.lifecycle.Lifecycle.State.STARTED)

    /**
     * \u53d1\u901a\u77e5\u3002
     *
     * \u6bcf\u5f20\u5361\u4e00\u6761\u901a\u77e5\uff08\u4e00\u5f20\u5361\u4e00\u6761\u6e05\u695a\u7684\uff09\u3002
     */
    fun notify(cards: List<CardPayload>) {
        if (inForeground()) return
        for (card in cards) {
            show(card)
        }
    }

    private fun show(card: CardPayload) {
        val n = manager ?: return
        val builder = NotificationCompat.Builder(context, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_email)
            .setContentTitle(card.title.ifBlank { "\u6709\u4e00\u5f20\u5361\u7b49\u4f60\u786e\u8ba4" })
            .setContentText(card.summary)
            .setStyle(NotificationCompat.BigTextStyle().bigText(card.summary))
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
            .setCategory(NotificationCompat.CATEGORY_REMINDER)
            .setAutoCancel(true)
            .setContentIntent(openIntent(card))
        for (action in card.actions) {
            builder.addAction(
                NotificationCompat.Action(
                    0,
                    action.label,
                    confirmIntent(card, action.id),
                )
            )
        }
        runCatching { n.notify(notificationId(card.id), builder.build()) }
    }

    /** \u53d6\u6d88\u4e00\u5f20\u5361\u7684\u901a\u77e5\u3002 */
    fun cancel(cardId: String) {
        runCatching { manager?.cancel(notificationId(cardId)) }
    }

    /** \u53d6\u6d88\u5168\u90e8\u3002 */
    fun cancelAll() {
        runCatching { manager?.cancelAll() }
    }

    // ---- \u610f\u56fe ----

    private fun openIntent(card: CardPayload): PendingIntent? {
        val base = openAppIntent ?: return null
        val intent = Intent(base).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            putExtra(CardConfirmReceiver.EXTRA_CARD_ID, card.id)
        }
        return PendingIntent.getActivity(
            context, notificationId(card.id).hashCode(), intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    private fun confirmIntent(card: CardPayload, actionId: String): PendingIntent {
        val intent = Intent(context, CardConfirmReceiver::class.java).apply {
            action = "${context.packageName}.CONFIRM_CARD"
            putExtra(CardConfirmReceiver.EXTRA_CARD_ID, card.id)
            putExtra(CardConfirmReceiver.EXTRA_ACTION, actionId)
            putExtra(CardConfirmReceiver.EXTRA_BASE_URL, engineBaseUrl)
            putExtra(CardConfirmReceiver.EXTRA_TOKEN, engineToken)
            putExtra(CardConfirmReceiver.EXTRA_NOTIFICATION_ID, notificationId(card.id))
        }
        return PendingIntent.getBroadcast(
            context,
            (notificationId(card.id) * 31 + actionId.hashCode()),
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    companion object {
        const val CHANNEL_ID = "tc_cards"

        /** \u901a\u77e5\u7684 id\uff1a\u7531\u5361\u7247 id \u63a8\u51fa\uff0c\u6240\u4ee5\u53d6\u6d88\u65f6\u80fd\u5bf9\u4e0a\u3002 */
        fun notificationId(cardId: String): Int = cardId.hashCode() and 0x7fffffff
    }
}
