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
        // 留一句日志：返回键这条链路跨了原生和网页两条边界，
        // 出问题时两边都说不清「到底谁没接住」。
        android.util.Log.i("TCBack", "返回键 -> 转给网页");

        // **不管有没有监听器都先发出去**，而且**保留**（retainUntilConsumed）。
        //
        // 为什么：
        //     网页那边挂监听是在 App 挂载之后才做的事。
        //     万一返回键来得比挂监听早（或者网页刚崩了正在重载），
        //     「没有监听器 -> 直接退出」就会把用户直接踢出 App——
        //     明明只是想退回上一页。
        //
        //     保留的语义是：没有监听器时这一条先存着，
        //     等监听器挂上来再补发。
        instance.notifyListeners("back", new JSObject(), true);

        if (!instance.hasListeners("back")) {
            // 给了它一点时间（比如网页正在重载）。到点还没人接手，
            // 就按系统默认行为退出——不能让用户按返回没反应。
            final TCBackPlugin self = instance;
            instance.getActivity().getWindow().getDecorView()
                    .postDelayed(() -> {
                        if (self != null && !self.hasListeners("back")) {
                            android.util.Log.i("TCBack", "网页没接住返回键 -> 退出");
                            self.getActivity().finish();
                        }
                    }, 600);
        }
        return true;
    }

    /**
     * 网页说「退下吧」——回到桌面。
     *
     * ## 为什么是 moveTaskToBack，不是 finish()
     *
     *     finish() 是**关掉这个 Activity**：再点图标会重新走一遍
     *     启动流程（白屏一下、启动动画重播）——用起来像被杀了。
     *
     *     moveTaskToBack(true) 才是「退到后台」：任务栈留着，
     *     再点图标直接回到刚才那屏（**不重播启动动画**）。
     *     这也是别的 App 在根页面按返回的行为。
     */
    @PluginMethod
    public void exitApp(PluginCall call) {
        call.resolve();
        getActivity().runOnUiThread(() -> {
            if (!getActivity().moveTaskToBack(true)) {
                // 退不回去（比如已经是最后一个任务了）-> 关掉。
                getActivity().finish();
            }
        });
    }
}
