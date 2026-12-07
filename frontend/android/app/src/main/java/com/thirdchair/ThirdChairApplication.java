package com.thirdchair;

import android.app.Application;
import android.util.Log;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.File;
import java.security.SecureRandom;
import java.util.Base64;

/**
 * App 入口。
 *
 * ## 为什么在 Application 里启动 Python
 *
 * 设备域（Python 引擎）是常驻的：对话、记忆、调用链都要它。
 * Activity 会被销毁重建，Application 整个进程只活一次——
 * 引擎的生命周期该跟进程走，不该跟界面走。
 *
 * ## 起来之后做什么
 *
 * 1. 起设备域的 HTTP 服务（127.0.0.1，随机端口）
 * 2. 把地址和令牌写进 SharedPreferences
 * 3. 前端通过 TCEngine 插件问出地址，就知道往哪发请求了
 *
 * ## 为什么不阻塞启动
 *
 * Chaquopy 第一次要解包 Python 运行时、起引擎、加载模型——
 * 这些加起来不是零毫秒。放后台线程，界面先出来。
 * 引擎没就绪时前端拿不到地址，会退到演示数据，
 * 那边有重试（见前端 src/engine/native.ts 的 engineConfig）。
 */
public class ThirdChairApplication extends Application {

    private static final String TAG = "TCEngine";

    /** 与 TCEnginePlugin 约定的那份 SharedPreferences。 */
    private static final String PREFS = "tc_engine";
    private static final String KEY_BASE_URL = "base_url";
    private static final String KEY_TOKEN = "token";

    private static final Object LOCK = new Object();
    private static boolean started = false;

    @Override
    public void onCreate() {
        super.onCreate();
        Thread t = new Thread(this::startDeviceDomain, "tc-engine-boot");
        t.setDaemon(true);
        t.start();
    }

    private void startDeviceDomain() {
        synchronized (LOCK) {
            if (started) {
                return;
            }
            started = true;
        }
        try {
            if (!Python.isStarted()) {
                Python.start(new AndroidPlatform(this));
            }

            // 数据根目录：App 的私有目录。记忆、日记、调用链都在这儿，
            // 不出设备（这也是隐私承诺的一部分）。
            File root = new File(getFilesDir(), "device");
            if (!root.isDirectory() && !root.mkdirs()) {
                Log.e(TAG, "数据目录建不出来: " + root);
                return;
            }

            // 令牌：每次启动重新生成，只在本机，不出设备。
            String token = newToken();

            PyObject mod = Python.getInstance().getModule("tc.plugin.http_api");
            PyObject res = mod.callAttr(
                    "serve_in_background", root.getAbsolutePath(), token);
            String baseUrl = res.get("base_url").toString();
            String issued = res.get("token").toString();

            getSharedPreferences(PREFS, MODE_PRIVATE)
                    .edit()
                    .putString(KEY_BASE_URL, baseUrl)
                    .putString(KEY_TOKEN, issued)
                    .apply();
            Log.i(TAG, "设备域就绪: " + baseUrl);
        } catch (Throwable t) {
            // 引擎起不来不该让 App 崩——界面还在，只是对话走不了。
            Log.e(TAG, "设备域没起来", t);
        }
    }

    /** 24 字节随机，令牌用 URL 安全的 base64（能直接放进 header）。 */
    private String newToken() {
        byte[] b = new byte[24];
        new SecureRandom().nextBytes(b);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(b);
    }
}
