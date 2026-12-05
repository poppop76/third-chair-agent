package com.thirdchair.location

import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import java.security.MessageDigest

/**
 * 运行时算自己签名的 SHA1。
 *
 * ## 为什么 App 要自己算
 *
 * 地图平台要的是「**包名 + 签名 SHA1**」这一对，
 * 而 SHA1 是跟**签名证书**绑死的——
 * 调试包和发布包的 SHA1 不一样（这正是最容易翻车的地方）。
 *
 * 让用户自己去命令行跑 `keytool` 是不现实的（安卓用户不会），
 * 所以 App 直接把这两个值算出来给用户看：
 * **用户拿着这两行去平台申请 key，回来填进 local.properties。**
 *
 * ## 跟 `tools/android_sha1.py` 的关系
 *
 * 那个脚本给**开发者**用（构建之前算），
 * 这个给**用户**用（装好 App 之后在设置页里看）。
 * 两边算的是同一个值。
 */
object AppSignature {

    /**
     * 当前安装包的签名 SHA1（冒号分隔的大写十六进制）。
     *
     * 拿不到就返回空串——**不猜、不报错**：
     * 拿不到只意味着「这一项没法显示」，不该挡住用户往下走。
     */
    fun sha1(context: Context): String {
        val pm = context.packageManager
        val signatures = try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                val info = pm.getPackageInfo(
                    context.packageName, PackageManager.GET_SIGNING_CERTIFICATES,
                )
                val si = info.signingInfo
                if (si != null && si.hasMultipleSigners()) {
                    si.apkContentsSigners
                } else {
                    si?.signingCertificateHistory
                }
            } else {
                @Suppress("DEPRECATION")
                pm.getPackageInfo(context.packageName, PackageManager.GET_SIGNATURES)
                    .signatures
            }
        } catch (e: Exception) {
            null
        }
        val cert = signatures?.firstOrNull() ?: return ""
        return try {
            val digest = MessageDigest.getInstance("SHA-1").digest(cert.toByteArray())
            digest.joinToString(":") { "%02X".format(it) }
        } catch (e: Exception) {
            ""
        }
    }

    /** 当前安装包的包名（申请 key 时要填的那个）。 */
    fun packageName(context: Context): String = context.packageName
}
