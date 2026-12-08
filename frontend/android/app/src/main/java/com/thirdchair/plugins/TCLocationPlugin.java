package com.thirdchair.plugins;

import android.Manifest;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;

import androidx.core.content.ContextCompat;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import androidx.work.Constraints;
import androidx.work.ExistingPeriodicWorkPolicy;
import androidx.work.NetworkType;
import androidx.work.PeriodicWorkRequest;
import androidx.work.WorkManager;

import com.thirdchair.location.KeepAliveWorker;
import com.thirdchair.location.LocationForegroundService;
import com.thirdchair.location.LocationPermissionManager;

import java.util.concurrent.TimeUnit;

/**
 * 后台定位采集的控制面。
 *
 * ## 用户说的「定位权限就一直开着，不会随软件的关闭而关闭」
 *
 * 这件事**有两半**，缺一不可：
 *
 *  1. **权限那一半**：Android 11 起，后台定位（ACCESS_BACKGROUND_LOCATION）
 *     不能跟前台定位一起申请，必须单独再走一次，而且系统**不给弹窗**，
 *     只能跳设置页让用户手动选「始终允许」。
 *  2. **服务那一半**：权限给了不代表会一直定位。Android 8 起，
 *     后台应用拿不到连续位置更新——**只有前台服务能一直拿**。
 *     所以要起一个常驻通知的前台服务，用户划掉 App 它也继续跑。
 *
 * 只做第 1 半：权限是「始终允许」了，但一退出 App 就不动了。
 * 只做第 2 半：服务在跑，但系统不给后台定位，等于白跑。
 *
 * ## 为什么「关掉 App」不等于「停服务」
 *
 * 服务是**故意**留在后台的——记录行程本来就需要后台采集。
 * 用户想停，通知栏上有一个「停止记录」的按钮；
 * 应用里也有开关。这比「一退出就停」符合产品预期。
 */
@CapacitorPlugin(name = "TCLocation")
public class TCLocationPlugin extends Plugin {

    /** 引擎的地址与令牌（由原生侧写，参见 TCEnginePlugin）。 */
    private static final String ENGINE_PREFS = "tc_engine";
    private static final String KEY_BASE_URL = "base_url";
    private static final String KEY_TOKEN = "token";

    /** 保活任务的唯一名字（WorkManager 靠它去重）。 */
    private static final String KEEP_ALIVE_WORK = "tc_location_keepalive";

    /** 采集用的地图供应商（用户选的那家）。 */
    private static final String LOC_PREFS = "tc_location_prefs";
    private static final String KEY_PROVIDER = "provider";

    @PluginMethod
    public void status(PluginCall call) {
        LocationPermissionManager pm =
                new LocationPermissionManager(getActivity());
        JSObject ret = new JSObject();
        ret.put("foreground", pm.hasForegroundLocation());
        ret.put("precise", pm.hasPreciseLocation());
        ret.put("background", pm.hasBackgroundLocation());
        ret.put("notification", pm.hasNotificationPermission());
        ret.put("can_collect", pm.canCollectInBackground());
        ret.put("service_running", serviceRunning());
        ret.put("provider", providerId());
        call.resolve(ret);
    }

    /**
     * 起后台采集。
     *
     * 权限不够就**不硬起**——前台服务在后台启动、又没有定位权限，
     * Android 14 直接抛 SecurityException，白白崩一次。
     */
    @PluginMethod
    public void start(PluginCall call) {
        LocationPermissionManager pm =
                new LocationPermissionManager(getActivity());
        if (!pm.hasForegroundLocation()) {
            call.reject("还没有定位权限");
            return;
        }
        SharedPreferences engine = getContext()
                .getSharedPreferences(ENGINE_PREFS, Context.MODE_PRIVATE);
        String baseUrl = engine.getString(KEY_BASE_URL, "");
        String token = engine.getString(KEY_TOKEN, "");
        if (baseUrl.isEmpty() || token.isEmpty()) {
            call.reject("设备域还没起来");
            return;
        }
        String provider = call.getString("provider", "");
        if (provider.isEmpty()) provider = providerId();
        if (provider.isEmpty()) provider = "system";
        saveProvider(provider);

        long interval = 20_000L;
        try {
            interval = Long.parseLong(
                    String.valueOf(call.getInt("intervalMs", 20000)));
        } catch (Exception ignored) {
            // 用默认值。
        }
        // Kotlin 的 companion object 里的方法，从 Java 要写成 Companion.xxx
        LocationForegroundService.Companion.start(
                getContext(), provider, baseUrl, token, interval, "");
        scheduleKeepAlive();
        call.resolve();
    }

    /** 停掉后台采集。 */
    @PluginMethod
    public void stop(PluginCall call) {
        LocationForegroundService.Companion.stop(getContext());
        cancelKeepAlive();
        call.resolve();
    }

    /**
     * 排上保活兜底：每 15 分钟查一次服务还在不在。
     *
     * ## 为什么需要它
     *
     * 前台服务在大多数情况下是稳的，但国产 ROM 的「一键清理」、
     * 系统的内存回收、厂商的省电策略都可能把它干掉。
     * 这时候**用户什么都察觉不到**——只是「行程记录好像没更新了」。
     *
     * 之前 KeepAliveWorker 写好了却**没人排它**，等于没有。
     */
    private void scheduleKeepAlive() {
        try {
            PeriodicWorkRequest req = new PeriodicWorkRequest.Builder(
                    KeepAliveWorker.class, 15, TimeUnit.MINUTES)
                    .setConstraints(new Constraints.Builder()
                            .setRequiredNetworkType(NetworkType.NOT_REQUIRED)
                            .build())
                    .build();
            WorkManager.getInstance(getContext()).enqueueUniquePeriodicWork(
                    KEEP_ALIVE_WORK,
                    ExistingPeriodicWorkPolicy.KEEP,
                    req);
        } catch (Exception e) {
            // 排不上就算了——前台服务本身还在跑，只是不保活。
            android.util.Log.w("TCLocation", "保活任务没排上: " + e.getMessage());
        }
    }

    /** 停采集就把保活任务也撤了（用户说别记了，就别再拉起来）。 */
    private void cancelKeepAlive() {
        try {
            WorkManager.getInstance(getContext())
                    .cancelUniqueWork(KEEP_ALIVE_WORK);
        } catch (Exception e) {
            android.util.Log.w("TCLocation", "保活任务没撤掉: " + e.getMessage());
        }
    }

    /**
     * 跳到「本应用的位置权限」设置页。
     *
     * Android 11+ 不给弹窗，只能让用户自己去设置里选「始终允许」。
     * 跳的是**应用详情页**——系统没有提供直接定位到
     * 「位置信息 -> 权限」的公开 Intent。
     */
    @PluginMethod
    public void openBackgroundSettings(PluginCall call) {
        try {
            Intent intent = new Intent(
                    Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.fromParts("package", getContext().getPackageName(), null));
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            getContext().startActivity(intent);
            call.resolve();
        } catch (Exception e) {
            call.reject("打不开系统设置：" + e.getMessage());
        }
    }

    /**
     * 让系统弹「电池优化」的豁免对话框。
     *
     * 不豁免的话，国产 ROM 会在几分钟内把采集服务杀掉。
     * 不豁免也不影响功能，只是费电一点——所以失败不报错。
     */
    @PluginMethod
    public void requestIgnoreBatteryOptimizations(PluginCall call) {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                Intent intent = new Intent(
                        Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                        Uri.parse("package:" + getContext().getPackageName()));
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                getContext().startActivity(intent);
            }
            call.resolve();
        } catch (Exception e) {
            call.resolve();
        }
    }

    // ---------- 内部 ----------

    /** 服务还在不在：看心跳。 */
    private boolean serviceRunning() {
        SharedPreferences prefs = getContext().getSharedPreferences(
                LocationForegroundService.HEARTBEAT_PREFS, Context.MODE_PRIVATE);
        long last = prefs.getLong(LocationForegroundService.HEARTBEAT_KEY, 0L);
        if (last <= 0L) return false;
        // 心跳每分钟一次。超过三分钟没跳 = 不在了。
        return System.currentTimeMillis() - last < 180_000L;
    }

    private String providerId() {
        SharedPreferences prefs = getContext()
                .getSharedPreferences(LOC_PREFS, Context.MODE_PRIVATE);
        return prefs.getString(KEY_PROVIDER, "system");
    }

    private void saveProvider(String provider) {
        getContext().getSharedPreferences(LOC_PREFS, Context.MODE_PRIVATE)
                .edit().putString(KEY_PROVIDER, provider).apply();
    }

    /** 通知权限（Android 13 起，前台服务要靠它显示常驻通知）。 */
    @PluginMethod
    public void hasNotificationPermission(PluginCall call) {
        boolean granted = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU
                || ContextCompat.checkSelfPermission(
                        getContext(), Manifest.permission.POST_NOTIFICATIONS)
                == PackageManager.PERMISSION_GRANTED;
        JSObject ret = new JSObject();
        ret.put("granted", granted);
        call.resolve(ret);
    }
}
