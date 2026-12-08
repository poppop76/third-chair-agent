package com.thirdchair.plugins;

import android.content.Context;
import android.content.SharedPreferences;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * 设备域（127.0.0.1 上的 Python 引擎）的地址与令牌。
 *
 * ## 为什么地址不写死在代码里
 *
 * 引擎由 Chaquopy 拉起，监听的是**随机端口**——每次启动都不一样。
 * 令牌同理，每次启动重新生成（只在本机，不出设备）。
 *
 * 所以由原生侧在引擎就绪后把这两个值写进 SharedPreferences，
 * 这里只负责读出来给 JS 层。
 *
 * 引擎还没起来时返回 `{ ready: false }`，
 * 前端据此退回演示数据，界面照常能跑。
 */
@CapacitorPlugin(name = "TCEngine")
public class TCEnginePlugin extends Plugin {

    /** 与写入方约定的 SharedPreferences 名字。 */
    private static final String PREFS = "tc_engine";

    /**
     * 这个进程起来的时刻（毫秒）。
     *
     * 静态字段：**类加载时**就定下来了——
     * 进程活着多久，它就是那个值。
     */
    private static final long PROCESS_STARTED_AT = System.currentTimeMillis();

    private static final String KEY_BASE_URL = "base_url";
    private static final String KEY_TOKEN = "token";

    @PluginMethod
    public void config(PluginCall call) {
        SharedPreferences prefs =
                getContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String baseUrl = prefs.getString(KEY_BASE_URL, "");
        String token = prefs.getString(KEY_TOKEN, "");

        JSObject ret = new JSObject();
        if (baseUrl.isEmpty() || token.isEmpty()) {
            ret.put("ready", false);
            ret.put("reason", "设备域还没起来");
        } else {
            ret.put("ready", true);
            ret.put("baseUrl", baseUrl);
            ret.put("token", token);
        }
        call.resolve(ret);
    }

    /**
     * 这个**进程**是什么时候起来的。
     *
     * ## 为什么需要它
     *
     * 区分「冷启动」和「从后台回来」：
     *   - 冷启动（进程刚起来）-> 该播启动动画；
     *   - 从后台回来（进程还活着）-> 不该播。
     *
     * 光靠网页里的一个标志位分不出来——
     * 系统为了省内存会把 Activity 重建，网页整个重载，
     * 内存里的标志位就没了。
     *
     * 有了进程启动时间就能判：
     * 「切到后台的时刻」晚于「进程启动的时刻」-> 是回来的，不是新的。
     */
    @PluginMethod
    public void processInfo(PluginCall call) {
        JSObject ret = new JSObject();
        ret.put("startedAt", PROCESS_STARTED_AT);
        call.resolve(ret);
    }

    /**
     * 原生侧在引擎就绪后调用这个（或直接写 SharedPreferences）。
     *
     * 留着这个方法是为了让「谁负责写」这件事有个明确的地方，
     * 而不是散落在 Chaquopy 的初始化代码里。
     */
    @PluginMethod
    public void setConfig(PluginCall call) {
        String baseUrl = call.getString("baseUrl", "");
        String token = call.getString("token", "");
        if (baseUrl.isEmpty() || token.isEmpty()) {
            call.reject("baseUrl 和 token 都不能为空");
            return;
        }
        getContext()
                .getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit()
                .putString(KEY_BASE_URL, baseUrl)
                .putString(KEY_TOKEN, token)
                .apply();
        call.resolve();
    }
}
