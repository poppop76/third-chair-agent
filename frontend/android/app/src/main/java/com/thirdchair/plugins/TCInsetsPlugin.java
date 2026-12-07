package com.thirdchair.plugins;

import android.view.View;
import android.webkit.WebView;

import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowInsetsCompat;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * 系统栏内边距（状态栏 / 导航条 / 挖孔）。
 *
 * ## 为什么不用 CSS 的 env(safe-area-inset-*)
 *
 * 那个是 iOS Safari 的写法。Android 的 WebView 上它**恒等于 0**——
 * 除非页面进全屏模式，否则拿不到状态栏高度。
 * 于是 Android 上就得另想办法：原生量出来，告诉 WebView。
 *
 * ## 为什么值是 CSS 像素
 *
 * 原生给的是物理像素（px），WebView 的 CSS px = dp。
 * 换算要用 density（= dpi / 160）。
 * 换错了，状态栏 padding 会在高密度屏上差出好几倍。
 *
 * ## 谁在什么时候调用
 *
 * - MainActivity 里打开「画到边到边」，让牛皮纸背景铺到状态栏底下；
 * - 本插件在 load() 里挂 insets 监听，把值推给 JS。
 */
@CapacitorPlugin(name = "TCInsets")
public class TCInsetsPlugin extends Plugin {

    /** 最近一次量到的值。JS 一上来就能问。 */
    private JSObject latest = new JSObject();

    /** 密度：CSS px = 物理 px / density。 */
    private float density = 1f;

    @Override
    public void load() {
        super.load();
        density = getContext().getResources().getDisplayMetrics().density;

        View view = getBridge().getWebView();
        if (view == null) {
            return;
        }
        // WebView 自己不要那套「下拉回弹」——那是浏览器的味道，
        // 原生 App 里没有，开了反而像网页。
        if (view instanceof WebView) {
            ((WebView) view).setOverScrollMode(View.OVER_SCROLL_NEVER);
        }
        ViewCompat.setOnApplyWindowInsetsListener(view, (v, windowInsets) -> {
            publish(windowInsets);
            // **不消费**：WebView 自己还要用（比如 fixed 定位的元素）。
            return windowInsets;
        });
        // 首次布局的 insets 可能在插件加载之前就派发过了，
        // 主动再要一次，保证 JS 拿到的是当前值而不是 0。
        ViewCompat.requestApplyInsets(view);
    }

    /** 取当前的内边距。 */
    @PluginMethod
    public void get(PluginCall call) {
        call.resolve(latest);
    }

    private void publish(WindowInsetsCompat windowInsets) {
        Insets bars = windowInsets.getInsets(
                WindowInsetsCompat.Type.systemBars() | WindowInsetsCompat.Type.displayCutout());
        JSObject o = new JSObject();
        o.put("top", bars.top / density);
        o.put("bottom", bars.bottom / density);
        o.put("left", bars.left / density);
        o.put("right", bars.right / density);
        latest = o;
        // 旋转屏幕、分屏、导航条变化都会重新派发，这里推一次。
        notifyListeners("insets", o);
    }
}
