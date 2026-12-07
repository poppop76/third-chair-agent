package com.thirdchair.notify

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.System
import androidx.core.app.NotificationCompat
import androidx.lifecycle.ProcessLifecycleOwner

/**
 * 把「待确认的卡片」变成**手机系统提示**。
 *
 * ## 为什么需要这个
 *
 * 卡片生在对话里，但对话结束后应用往后台一边，
 * 用户可能已经就去干别的事了。
 * 没有系统提示，那张卡就只能等下次打开 App 才看得到——
 * 而很多人就不会再打开了。
 *
 * 所以：**待办要自己往前一下**。
 *
 * ## 不在前台时不发
 *
 * 应用在前台时，卡片就在界面上看得到——
 * 再发一条通知，就是在往人眼前堆噪音。
 * 所以只在**应用不在前台**时才发。
 */
class CardNotificationManager(
    private val context: Context,
    /** 设备域的地址（如 http://127.0.0.1:8123）。 */
    private val engineBaseUrl: String,
    /** 设备域的令牌。 */
    private val engineToken: String,
    /** 点取通知时打开 App 的意图。留空就不打开。 */
    private val openAppIntent: Intent? = null,
) {

    private val manager: NotificationManager =
        context.getSystemService(NotificationManager::class.java)

    init {
        ensureChannel()
    }

    /** 通知渠道。 */
    private fun ensureChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val channel = NotificationChannel(
            CHANNEL_ID,
            "待确认",
            // 默认优先级：会弹出条（heads-up）。
            // 它就是「你还有一句没递」这件事，
            // 用户应该看得见。
            NotificationManager.IMPORTANCE_DEFAULT,
        ).apply {
            description = "等你确认的卡片（记一件事、递一句话）"
            enableVibration(true)
        }
        manager?.createNotificationChannel(channel)
    }

    /** 应用现在在不在前台。 */
    private fun inForeground(): Boolean =
        ProcessLifecycleOwner.get().lifecycle.currentState
            .isAtLeast(androidx.lifecycle.Lifecycle.State.STARTED)

    /**
     * 发通知。
     *
     * 每张卡一条通知（一张卡一条清楚的）。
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
            .setContentTitle(card.title.ifBlank { "有一张卡等你确认" })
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

    /**
     * 发一条**普通**通知（不是卡片通知）。
     *
     * 用在哪：「有人来连你了」这种**需要你看一眼**的事。
     * 卡片通知是「等你确认某张卡」，这里是「有件事发生了」。
     *
     * 复用同一个通知渠道——它们都是「等你回应」的事，
     * 分两个渠道反而让用户要分别关。
     */
    fun notify(title: String, text: String) {
        val n = manager ?: return
        val builder = NotificationCompat.Builder(context, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_email)
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
            .setCategory(NotificationCompat.CATEGORY_REMINDER)
            .setAutoCancel(true)
        runCatching {
            n.notify((System.currentTimeMillis() and 0x7fffffff.toInt()), builder.build())
        }
    }

    /** 取消一张卡的通知。 */
    fun cancel(cardId: String) {
        runCatching { manager?.cancel(notificationId(cardId)) }
    }

    /** 取消全部。 */
    fun cancelAll() {
        runCatching { manager?.cancelAll() }
    }

    // ---- 意图 ----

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

        /** 通知的 id：由卡片 id 推出，所以取消时能对上。 */
        fun notificationId(cardId: String): Int = cardId.hashCode() and 0x7fffffff
    }
}
