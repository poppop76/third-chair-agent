package com.thirdchair.location

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat

/**
 * 定位权限的申请。
 *
 * ## Android 的权限分两段，这个必须说清楚
 *
 * **第一段：前台定位**（弹窗）
 *   - `ACCESS_FINE_LOCATION`（精确位置）
 *   - `ACCESS_COARSE_LOCATION`（大致位置）
 *   - `POST_NOTIFICATIONS`（Android 13 起，前台服务要能弹通知）
 *
 *   这三个可以一起弹一次窗。Android 12 起用户还能只给「大致位置」——
 *   那也能用，只是精度差一截（几十米到几百米）。
 *
 * **第二段：后台定位**（Android 11 起**不是弹窗**）
 *   - `ACCESS_BACKGROUND_LOCATION`
 *
 *   Android 11（API 30）开始，**不能**跟前台定位一起申请：
 *   必须先拿到前台定位，再单独申请后台定位，
 *   而且系统会跳到**设置页**让用户选「始终允许」。
 *
 *   Android 10（API 29）不一样：可以一起申请，
 *   系统弹窗里带一个「允许始终使用」的选项。
 *
 * 所以：**后台权限申请完，结果不是 onRequestPermissionsResult 回来的**
 * （那是设置页），得在 Activity 的 `onResume` 里重新查一遍。
 * 这就是 [refreshBackgroundState] 存在的理由。
 *
 * ## 为什么不给「拒绝就别用」的硬拦截
 *
 * 用户可能只给「大致位置」，也可能在设置里随时收回。
 * 硬拦截会让 App 在用户收回权限后直接不可用——那更糟。
 * 正确做法是：**降级运行**（大致位置也能用），
 * 并在界面上如实说「定位精度较低」。
 */
class LocationPermissionManager(private val activity: Activity) :
    ActivityCompat.OnRequestPermissionsResultCallback {

    private val pending = HashMap<Int, (Boolean) -> Unit>()

    /**
     * 权限弹窗的结果。
     *
     * **宿主要把 Activity.onRequestPermissionsResult 转过来**：
     * Android 不会「谁发起的申请谁自动收结果」——
     * requestCode 是我们自己定的，回调落在 Activity 上，
     * 所以由宿主转一次最直接，也不用管系统版本差异。
     *
     * 用法：
     * ```
     * override fun onRequestPermissionsResult(code: Int, perms: Array<out String>, res: IntArray) {
     *     super.onRequestPermissionsResult(code, perms, res)
     *     permissionManager?.dispatchPermissionResult(code, res)
     * }
     * ```
     *
     * （Capacitor 宿主不需要这一套——它有自己的权限分发，
     * 见 TCPermissionsPlugin。）
     */
    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray,
    ) {
        dispatchPermissionResult(requestCode, grantResults)
    }

    /** 供宿主 Activity 在 `onRequestPermissionsResult` 里转发。 */
    fun dispatchPermissionResult(requestCode: Int, grantResults: IntArray) {
        val cb = pending.remove(requestCode) ?: return
        val granted = grantResults.isNotEmpty() &&
            grantResults.all { it == PackageManager.PERMISSION_GRANTED }
        cb(granted)
    }

    /** 用完记得调（Activity 销毁时）。 */
    fun release() {
        pending.clear()
    }

    // ---------- 状态 ----------

    fun isGranted(permission: String): Boolean =
        ContextCompat.checkSelfPermission(activity, permission) ==
            PackageManager.PERMISSION_GRANTED

    /** 前台定位权限（精确或大致，有一个就行）。 */
    fun hasForegroundLocation(): Boolean =
        isGranted(Manifest.permission.ACCESS_FINE_LOCATION) ||
            isGranted(Manifest.permission.ACCESS_COARSE_LOCATION)

    /** 精确位置权限。 */
    fun hasPreciseLocation(): Boolean =
        isGranted(Manifest.permission.ACCESS_FINE_LOCATION)

    /** 后台定位权限。API 29 以下不需要（那时候前台服务就够）。 */
    fun hasBackgroundLocation(): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) return true
        return isGranted(Manifest.permission.ACCESS_BACKGROUND_LOCATION)
    }

    /** 通知权限（Android 13 起）。没有它前台服务的通知出不来。 */
    fun hasNotificationPermission(): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return true
        return isGranted(Manifest.permission.POST_NOTIFICATIONS)
    }

    /** 能不能做后台采集：前台定位 + 后台定位 + 通知。 */
    fun canCollectInBackground(): Boolean =
        hasForegroundLocation() && hasBackgroundLocation() &&
            hasNotificationPermission()

    /** 前台定位这一组权限（缺的才列）。 */
    fun missingForegroundPermissions(): List<String> {
        val list = mutableListOf(
            Manifest.permission.ACCESS_FINE_LOCATION,
            Manifest.permission.ACCESS_COARSE_LOCATION,
        )
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            list += Manifest.permission.POST_NOTIFICATIONS
        }
        return list.filter { !isGranted(it) }
    }

    // ---------- 申请 ----------

    /**
     * 申请前台定位（含通知）。
     *
     * [onRationale] 用来在**系统弹窗之前**先跟用户解释一句
     * （界面层自己决定要不要解释、要怎么解释）。
     */
    fun requestForeground(
        onRationale: (missing: List<String>) -> Unit = {},
        onResult: (granted: Boolean) -> Unit,
    ) {
        val missing = missingForegroundPermissions()
        if (missing.isEmpty()) {
            onResult(true)
            return
        }
        onRationale(missing)
        val code = REQUEST_FOREGROUND
        pending[code] = onResult
        ActivityCompat.requestPermissions(activity, missing.toTypedArray(), code)
    }

    /**
     * 申请后台定位。
     *
     * **前提**：前台定位已经拿到了。
     * Android 11+ 系统会跳设置页；Android 10 弹窗；
     * Android 9 及以下直接算成功（那时候没有后台权限这回事）。
     */
    fun requestBackground(onResult: (granted: Boolean) -> Unit) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
            onResult(true)
            return
        }
        if (!hasForegroundLocation()) {
            // 没有前台定位，系统根本不会受理后台定位的申请。
            onResult(false)
            return
        }
        if (hasBackgroundLocation()) {
            onResult(true)
            return
        }
        val code = REQUEST_BACKGROUND
        pending[code] = onResult
        ActivityCompat.requestPermissions(
            activity,
            arrayOf(Manifest.permission.ACCESS_BACKGROUND_LOCATION),
            code,
        )
    }

    /**
     * 在 `onResume` 里调一次，重新确认后台权限的状态。
     *
     * 因为 Android 11+ 的后台权限流程走的是设置页，
     * 结果不是 `onRequestPermissionsResult` 回来的。
     */
    fun refreshBackgroundState(onResult: (granted: Boolean) -> Unit) {
        onResult(hasBackgroundLocation())
    }

    companion object {
        private const val REQUEST_FOREGROUND = 7101
        private const val REQUEST_BACKGROUND = 7102
    }
}
