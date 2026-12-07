package com.thirdchair.plugins;

import android.content.Intent;

import com.getcapacitor.JSArray;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.thirdchair.notify.CardActionPayload;
import com.thirdchair.MainActivity;
import com.thirdchair.notify.CardNotificationManager;
import com.thirdchair.notify.CardPayload;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/**
 * 手机系统提示。
 *
 * 卡片生在对话里，但对话结束后应用可能已经退到后台——
 * 没有系统提示，那张卡就只能等下次打开 App 才看得见，
 * 而很多人不会再打开了。
 *
 * 所以待办要自己往前推一下：**应用不在前台时才发通知**。
 * 应用在前台时卡片就在界面上看得见，再发一条纯粹是噪音。
 *
 * 通知上的按钮直接回执卡片（走 CardConfirmReceiver，不过 JS 层）——
 * 应用可能已经被系统杀了，JS 运行时不在。
 */
@CapacitorPlugin(name = "TCNotify")
public class TCNotifyPlugin extends Plugin {

    /**
     * 发通知。
     *
     * 参数：
     *   cards     [{ id, type, title, summary, actions:[{id,label,primary,executes}] }]
     *   baseUrl   设备域地址（通知按钮回执时要用）
     *   token     设备域令牌（只在本机）
     */
    @PluginMethod
    public void show(PluginCall call) {
        String baseUrl = call.getString("baseUrl", "");
        String token = call.getString("token", "");

        List<CardPayload> cards = new ArrayList<>();
        JSArray arr = call.getArray("cards");
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o;
                try {
                    o = arr.getJSONObject(i);
                } catch (JSONException e) {
                    continue;
                }
                if (o == null) continue;

                List<CardActionPayload> actions = new ArrayList<>();
                JSONArray ja = o.optJSONArray("actions");
                if (ja != null) {
                    for (int j = 0; j < ja.length(); j++) {
                        JSONObject a;
                        try {
                            a = ja.getJSONObject(j);
                        } catch (JSONException e) {
                            continue;
                        }
                        if (a == null) continue;
                        actions.add(new CardActionPayload(
                                a.optString("id", ""),
                                a.optString("label", ""),
                                a.optBoolean("primary", false),
                                a.optBoolean("executes", false)));
                    }
                }

                cards.add(new CardPayload(
                        o.optString("id", ""),
                        o.optString("type", "hint"),
                        o.optString("title", ""),
                        o.optString("summary", ""),
                        actions));
            }
        }

        Intent open = getBridge().getActivity().getIntent();
        new CardNotificationManager(getContext(), baseUrl, token, open).notify(cards);
        call.resolve();
    }

    /**
     * 发一条普通通知。
     *
     * 用在哪：「有人来连你了」——需要用户看一眼、点进去处理的事。
     * 点通知会打开 App（到当前 Activity）。
     */
    @PluginMethod
    public void notify(PluginCall call) {
        String title = call.getString("title", "");
        String text = call.getString("text", "");
        if (text.isEmpty()) {
            call.reject("text 不能为空");
            return;
        }
        try {
            Intent open = new Intent(getBridge().getActivity(), MainActivity.class);
            CardNotificationManager mgr =
                    new CardNotificationManager(getContext(), "", "", open);
            mgr.notify(title, text);
            call.resolve();
        } catch (Exception e) {
            call.reject("发通知失败：" + e.getMessage());
        }
    }

    /** 取消一张卡的通知。 */
    @PluginMethod
    public void cancel(PluginCall call) {
        String cardId = call.getString("id", "");
        if (cardId.isEmpty()) {
            call.reject("id 不能为空");
            return;
        }
        new CardNotificationManager(getContext(), "", "", null).cancel(cardId);
        call.resolve();
    }

    /** 取消全部。 */
    @PluginMethod
    public void cancelAll(PluginCall call) {
        new CardNotificationManager(getContext(), "", "", null).cancelAll();
        call.resolve();
    }
}
