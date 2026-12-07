package com.thirdchair.plugins;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * 系统返回键。
 *
 * ## 为什么自己写
 *
 * Capacitor 自带的那个 App 插件能做这件事，但我们没装它——
 * 而这个 App 的返回键行为是**有讲究**的：
 *
 *   登录页 -> 退回介绍页（介绍页只在首次/升级后出现）
 *   配对页 -> 退回主界面（Tab 区）
 *   主界面 -> 退出 App
 *
 * 这些规则写在网页里更合适（它知道现在在哪个屏）。
 * 所以原生只做一件事：**把按键转给网页**。
 *
 * ## 网页没处理怎么办
 *
 * 网页那边注册了监听器 -> 网页处理（返回上一屏，或者叫原生退出）。
 * 没注册 -> 原生自己 finish()，App 退出。
 */
@CapacitorPlugin(name = "TCBack")
public class TCBackPlugin extends Plugin {

    /** 当前实例。Bridge 创建时就 new 好了，这里留一份静态引用给 Activity 用。 */
    private static TCBackPlugin instance;

    @Override
    public void load() {
        instance = this;
        super.load();
    }

    /**
     * 把返回键转给网页。
     *
     * @return true = 网页接管了，原生别动；false = 网页不管，原生自己退。
     */
    public static boolean fire() {
        if (instance == null) {
            return false;
        }
        // 没有监听器就说明网页没打算管——让原生按默认行为退出。
        if (!instance.hasListeners("back")) {
            return false;
        }
        // 留一句日志：返回键这条链路跨了原生和网页两条边界，
        // 出问题时两边都说不清「到底谁没接住」。
        android.util.Log.i("TCBack", "返回键转给网页");
        instance.notifyListeners("back", new JSObject());
        return true;
    }

    /**
     * 网页说「退下吧」——真的退出 App。
     *
     * 原生那边一旦把按键转给网页，就不会再自己 finish()，
     * 所以「在主界面按返回 = 退出 App」这条规则得由网页来喊。
     */
    @PluginMethod
    public void exitApp(PluginCall call) {
        call.resolve();
        getActivity().runOnUiThread(() -> getActivity().finish());
    }
}
