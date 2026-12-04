package com.thirdchair.location

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings

/**
 * 国产 ROM 的后台保活引导。
 *
 * ## 为什么要单独做
 *
 * 前台服务是「合法」的后台常驻，但国产 ROM 会在上面再叠一层：
 * 小米、OPPO、vivo、华为都会在**自启动管理**里把 App 关掉，
 * 用户一个误触（或者清理后台）就没了。
 *
 * 现象是：「明明有前台服务，还是收不到位置」——
 * 用户和开发者都查不出原因。
 *
 * ## 只能**引导**，不能替用户点
 *
 * 这些设置项都在系统里，而且各家页面路径不一样、经常改。
 * 能做的只有：
 *   1. 知道自己是哪一家（Build.MANUFACTURER）；
 *   2. 跳到对应的设置页（如果这个页面存在）；
 *   3. 页面不存在就退回系统的「电池优化」白名单页。
 *
 * 替用户自动打开这些开关是**越权**，
 * 而且很多 ROM 压根不允许别的应用改。
 *
 * ## 路径经常变
 *
 * 每家 ROM 升级都可能改页面路径。所以每个厂商给**一组候选** Intent，
 * 逐个试，第一个能打开的就算成功。都不是就退回通用页。
 */
object BatteryOptimizationGuide {

    /** 引导的目标页面。 */
    enum class Target(val displayName: String) {
        AUTO_START("自启动管理"),
        BATTERY_OPTIMIZATION("电池优化白名单"),
        BACKGROUND_RESTRICTION("后台管理"),
    }

    data class Step(
        val target: Target,
        val title: String,
        val description: String,
    )

    /** 根据当前 ROM 给出引导步骤。 */
    fun stepsFor(manufacturer: String = Build.MANUFACTURER.lowercase()): List<Step> {
        val vendorSteps = when {
            manufacturer.contains("xiaomi") || manufacturer.contains("redmi") ->
                listOf(
                    Step(Target.AUTO_START, "允许自启动",
                        "设置 -> 应用设置 -> 第三方应用管理 -> 找到本应用 -> 允许自启动"),
                    Step(Target.BATTERY_OPTIMIZATION, "关闭省电策略",
                        "设置 -> 应用设置 -> 应用管理 -> 找到本应用 -> 省电策略 -> 无限制"),
                )
            manufacturer.contains("oppo") || manufacturer.contains("oneplus") ||
                manufacturer.contains("realme") ->
                listOf(
                    Step(Target.AUTO_START, "允许自启动",
                        "设置 -> 电池 -> 应用耗电管理 -> 允许后台运行 / 允许自启动"),
                    Step(Target.BATTERY_OPTIMIZATION, "关闭省电策略",
                        "设置 -> 电池 -> 应用耗电管理 -> 本应用 -> 允许后台运行"),
                )
            manufacturer.contains("vivo") || manufacturer.contains("iqoo") ->
                listOf(
                    Step(Target.AUTO_START, "允许自启动",
                        "i 管家 -> 应用管理 -> 权限管理 -> 自启动 -> 打开本应用"),
                    Step(Target.BATTERY_OPTIMIZATION, "后台高耗电",
                        "设置 -> 电池 -> 后台高耗电 -> 关闭本应用"),
                )
            manufacturer.contains("huawei") || manufacturer.contains("honor") ->
                listOf(
                    Step(Target.AUTO_START, "手动管理",
                        "设置 -> 应用 -> 应用启动管理 -> 本应用 -> 手动管理（三个开关都打开）"),
                    Step(Target.BATTERY_OPTIMIZATION, "忽略电池优化",
                        "设置 -> 电池 -> 应用启动管理 -> 本应用 -> 关闭「自动管理」"),
                )
            manufacturer.contains("samsung") ->
                listOf(
                    Step(Target.BACKGROUND_RESTRICTION, "关闭「使应用进入休眠」",
                        "设置 -> 应用 -> 本应用 -> 电池 -> 关闭「使应用进入休眠」"),
                    Step(Target.BATTERY_OPTIMIZATION, "关闭省电",
                        "设置 -> 电池 -> 后台使用限制 -> 排除本应用"),
                )
            else -> emptyList()
        }
        if (vendorSteps.isNotEmpty()) return vendorSteps
        return listOf(
            Step(Target.BATTERY_OPTIMIZATION, "关闭电池优化",
                "设置 -> 应用 -> 本应用 -> 电池 -> 不受限制"),
        )
    }

    /**
     * 跳到对应的设置页。
     *
     * 返回 true = 成功打开了某个页面；
     * false = 这个 ROM 上没有可用页面（别硬跳，会闪退）。
     */
    fun open(context: Context, target: Target): Boolean {
        val candidates = candidateIntents(context, target)
        for (intent in candidates) {
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            val ok = runCatching {
                context.startActivity(intent)
                true
            }.getOrDefault(false)
            if (ok) return true
        }
        return false
    }

    /** 系统层面的省电优化白名单。 */
    fun isIgnoringBatteryOptimizations(context: Context): Boolean {
        val pm = context.getSystemService(PowerManager::class.java) ?: return false
        return runCatching { pm.isIgnoringBatteryOptimizations(context.packageName) }
            .getOrDefault(false)
    }

    /** 请求「忽略电池优化」。弹的是系统弹窗，用户自己决定。 */
    fun requestIgnoreBatteryOptimizations(context: Context): Boolean {
        val pm = context.getSystemService(PowerManager::class.java) ?: return false
        if (pm.isIgnoringBatteryOptimizations(context.packageName)) return true
        val intent = Intent(
            Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
            Uri.parse("package:${context.packageName}"),
        ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return runCatching {
            context.startActivity(intent)
            true
        }.getOrDefault(false)
    }

    private fun candidateIntents(context: Context, target: Target): List<Intent> {
        val list = mutableListOf<Intent>()
        when (target) {
            Target.AUTO_START -> {
                list += component("com.miui.securitycenter",
                    "com.miui.permcenter.autostart.AutoStartManagementActivity")
                list += component("com.huawei.systemmanager",
                    "com.huawei.systemmanager.startupmgr.ui.StartupNormalAppListActivity")
                list += component("com.huawei.systemmanager",
                    "com.huawei.systemmanager.optimize.process.ProtectActivity")
                list += component("com.coloros.safecenter",
                    "com.coloros.safecenter.permission.startup.StartupAppListActivity")
                list += component("com.coloros.safecenter",
                    "com.coloros.safecenter.startupapp.StartupAppListActivity")
                list += component("com.oppo.safe",
                    "com.oppo.safe.permission.startup.StartupAppListActivity")
                list += component("com.vivo.permissionmanager",
                    "com.vivo.permissionmanager.activity.BgStartUpManagerActivity")
                list += component("com.iqoo.secure",
                    "com.iqoo.secure.ui.phoneoptimize.AddWhiteListActivity")
                list += component("com.oneplus.security",
                    "com.oneplus.security.chainlaunch.view.ChainLaunchAppListActivity")
            }
            Target.BATTERY_OPTIMIZATION -> {
                list += Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)
                list += appDetails(context)
            }
            Target.BACKGROUND_RESTRICTION -> {
                list += component("com.samsung.android.lool",
                    "com.samsung.android.sm.ui.battery.BatteryActivity")
                list += component("com.coloros.safecenter",
                    "com.coloros.safecenter.startupapp.StartupAppListActivity")
                list += appDetails(context)
            }
        }
        return list
    }

    /** 「应用详情」页——哪一步都能落到这里，最通用。 */
    private fun appDetails(context: Context): Intent =
        Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS)
            .setData(Uri.parse("package:${context.packageName}"))

    private fun component(pkg: String, cls: String): Intent =
        Intent().setComponent(ComponentName(pkg, cls))

}
