package com.thirdchair;

import android.os.Bundle;

import com.getcapacitor.BridgeActivity;

import com.thirdchair.plugins.TCEnginePlugin;
import com.thirdchair.plugins.TCNotifyPlugin;
import com.thirdchair.plugins.TCPermissionsPlugin;

/**
 * 唯一的 Activity。
 *
 * 自己写的 Capacitor 插件在这里注册——
 * Capacitor 靠这个把 JS 侧的 `Capacitor.Plugins.TCNotify` 接到 Kotlin 实现上。
 */
public class MainActivity extends BridgeActivity {

    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(TCEnginePlugin.class);
        registerPlugin(TCNotifyPlugin.class);
        registerPlugin(TCPermissionsPlugin.class);
        super.onCreate(savedInstanceState);
    }
}
