package com.thirdchair;

import android.os.Bundle;
import android.util.Log;
import android.view.Window;

import androidx.activity.OnBackPressedCallback;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsControllerCompat;

import com.getcapacitor.BridgeActivity;

import com.thirdchair.plugins.TCBackPlugin;
import com.thirdchair.plugins.TCEnginePlugin;
import com.thirdchair.plugins.TCInsetsPlugin;
import com.thirdchair.plugins.TCLocationPlugin;
import com.thirdchair.plugins.TCNotifyPlugin;
import com.thirdchair.plugins.TCPermissionsPlugin;

/**
 * 唯一的 Activity。
 *
 * 自己写的 Capacitor 插件在这里注册——
 * Capacitor 靠这个把 JS 侧的 `Capacitor.Plugins.TCNotify` 接到 Java 实现上。
 */
public class MainActivity extends BridgeActivity {

    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(TCEnginePlugin.class);
        registerPlugin(TCNotifyPlugin.class);
        registerPlugin(TCPermissionsPlugin.class);
        registerPlugin(TCInsetsPlugin.class);
        registerPlugin(TCBackPlugin.class);
        registerPlugin(TCLocationPlugin.class);
        super.onCreate(savedInstanceState);

        setupEdgeToEdge();
        setupBackButton();
        setupWebGeolocation();
    }

    /**
     * WebView 的地理定位。
     *
     * ## 两件事
     *
     * 1. **地理定位数据目录**（Android 7+ 必需）：
     *    不设的话，网页一调 navigator.geolocation 就抛
     *    「Geolocation data directory is not set」。
     *    Capacitor 没设这一步，所以网页定位在这台机器上必然失败。
     *
     * 2. **开定位开关**：Capacitor 已经开了，这里只是确认一下。
     *
     * ## 定位权限是谁管的
     *
     * Capacitor 的 BridgeWebChromeClient 已经在管了：
     * 网页请求定位时，它会检查 App 有没有定位权限，
     * 没有就替 App 申请，申请完再把授权结果回给网页。
     */
    private void setupWebGeolocation() {
        android.webkit.WebSettings settings =
                getBridge().getWebView().getSettings();
        settings.setGeolocationEnabled(true);
        if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.N) {
            java.io.File dir = new java.io.File(getFilesDir(), "geolocation");
            if (!dir.isDirectory() && !dir.mkdirs()) {
                Log.e("TCGeo", "地理定位数据目录建不出来: " + dir);
                return;
            }
            // 方法名是 setGeolocationDatabasePath（不是 ...DataDirectory）。
            // 不设的话，Android 7+ 的网页定位会抛
            // 「Geolocation database path is not set」。
            settings.setGeolocationDatabasePath(dir.getAbsolutePath());
        }
    }

    /**
     * 画到边到边（edge-to-edge）。
     *
     * ## 为什么
     *
     * Android 15 起，targetSdk 35 的应用**强制**边到边：
     * 系统栏会盖在应用内容上。不处理的话，顶部第一个控件会被状态栏压住。
     *
     * ## 为什么不是「让系统自动加边距」
     *
     * Capacitor 有个 `adjustMarginsForEdgeToEdge` 选项，
     * 开了它 Capacitor 会给 WebView 加 margin——内容是让开了，
     * 但**背景不铺满**：状态栏那块会露出窗口底色，
     * 牛皮纸工作台会被切成两截。这个 App 的视觉是一整张纸，不能切。
     *
     * 所以这里反过来：内容铺满，**由 JS 自己按内边距让开**，
     * 背景保持整张纸。内边距由 TCInsetsPlugin 量出来给 JS。
     */
    private void setupEdgeToEdge() {
        Window window = getWindow();

        // 关键：不要让系统帮我们裁，内容铺到屏幕物理边缘。
        WindowCompat.setDecorFitsSystemWindows(window, false);

        // 牛皮纸是浅色的 -> 状态栏图标要用深色，否则看不清。
        WindowInsetsControllerCompat controller =
                WindowCompat.getInsetsController(window, window.getDecorView());
        controller.setAppearanceLightStatusBars(true);
        controller.setAppearanceLightNavigationBars(true);
    }

    /**
     * 系统返回键。
     *
     * 用 OnBackPressedDispatcher（不是过时的 onBackPressed）——
     * Android 13+ 的预测性返回走的就是它。
     *
     * 规则在网页里（它知道当前在哪个屏）：
     * 配对页退回主界面、登录页退回介绍页、主界面退出 App。
     * 网页没接管的时候，这里 finish()，App 正常退出。
     */
    private void setupBackButton() {
        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() {
                if (TCBackPlugin.fire()) {
                    return;
                }
                // 网页不处理 -> 退出 App。
                finish();
            }
        });
    }
}
