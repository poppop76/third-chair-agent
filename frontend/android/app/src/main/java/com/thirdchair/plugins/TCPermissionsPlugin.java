package com.thirdchair.plugins;

import android.Manifest;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;

import androidx.activity.result.ActivityResult;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.ActivityCallback;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;

import java.util.Map;

/**
 * 权限申请（带弹窗）。
 *
 * ## 为什么自己写，不直接用通用插件
 *
 * 「后台定位」这个权限在 Android 11 以后**不能**跟前台定位一起申请：
 * 必须先拿到前台定位，再单独申请后台定位，而系统会跳到设置页让用户手动打开，
 * 不给弹窗。所以它需要一条单独的流程，而不是一句 requestPermissions。
 *
 * 其余的权限（相机、通知）用系统弹窗就行。
 */
@CapacitorPlugin(
    name = "TCPermissions",
    permissions = {
            @Permission(strings = { Manifest.permission.CAMERA }, alias = "camera"),
            @Permission(strings = { Manifest.permission.POST_NOTIFICATIONS }, alias = "notifications"),
            @Permission(
                    strings = {
                            Manifest.permission.ACCESS_FINE_LOCATION,
                            Manifest.permission.ACCESS_COARSE_LOCATION
                    },
                    alias = "location"
            ),
    }
)
public class TCPermissionsPlugin extends Plugin {

    /**
     * 查权限现状。
     *
     * 返回 { camera: "granted", notifications: "denied", location: "prompt" }
     */
    @PluginMethod
    public void check(PluginCall call) {
        call.resolve(states());
    }

    /**
     * 要权限。
     *
     * permission 取值：camera / notifications / location
     */
    @PluginMethod
    public void request(PluginCall call) {
        String alias = call.getString("permission", "");
        if (alias.isEmpty()) {
            call.reject("permission 不能为空");
            return;
        }
        if (!"camera".equals(alias) && !"notifications".equals(alias) && !"location".equals(alias)) {
            call.reject("不支持的权限：" + alias);
            return;
        }
        // 通知权限是 Android 13 才有的，低版本直接当作「不需要」
        if ("notifications".equals(alias) && Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
            JSObject ret = states();
            ret.put("granted", true);
            ret.put("skipped", "系统版本低于 13，不需要通知权限");
            call.resolve(ret);
            return;
        }
        requestPermissionForAlias(alias, call, "permissionCallback");
    }

    /**
     * 后台定位：Android 11 起不给弹窗，只能跳设置页让用户手动开。
     *
     * 前置条件是**已经拿到前台定位**——
     * 系统不允许在没有前台定位的情况下直接申请后台定位。
     */
    @PluginMethod
    public void requestBackgroundLocation(PluginCall call) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
            // Android 10 及以前，前台定位权限本身就包含后台能力
            call.resolve(states());
            return;
        }
        if (getPermissionState("location") != com.getcapacitor.PermissionState.GRANTED) {
            call.reject("要先拿到前台定位权限，才能申请后台定位");
            return;
        }
        Intent intent = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
        intent.setData(Uri.fromParts("package", getContext().getPackageName(), null));
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        startActivityForResult(call, intent, "backgroundLocationResult");
    }

    @ActivityCallback
    private void backgroundLocationResult(PluginCall call, ActivityResult result) {
        call.resolve(states());
    }

    @PermissionCallback
    private void permissionCallback(PluginCall call) {
        JSObject ret = states();
        ret.put("granted", isGranted(call.getString("permission", "")));
        call.resolve(ret);
    }

    private boolean isGranted(String alias) {
        return getPermissionState(alias) == com.getcapacitor.PermissionState.GRANTED;
    }

    private JSObject states() {
        JSObject ret = new JSObject();
        for (Map.Entry<String, com.getcapacitor.PermissionState> e : getPermissionStates().entrySet()) {
            ret.put(e.getKey(), e.getValue().toString());
        }
        return ret;
    }
}
