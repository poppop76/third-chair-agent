package com.thirdchair.location

import android.content.Context
import android.content.pm.PackageManager
import android.os.Bundle

/**
 * 一家地图的可用状态。
 *
 * [keyConfigured] 只表示「**key 填上了**」——
 * 不表示 key 一定对（包名写错、签名 SHA1 不匹配、
 * 配额用完了，都会导致用不了）。
 * 真正「能不能用」要等真机跑一次才知道（见 [ProviderAvailability.probe]）。
 */
data class ProviderStatus(
    val id: String,
    val displayName: String,
    val keyConfigured: Boolean,
    val nativeCoordinateSystem: String,
    val keyHint: String,
)

/**
 * 探测「用户装了哪些地图的 key」。
 *
 * ## key 放在哪
 *
 * key 在 **AndroidManifest 的 meta-data** 里（这是三家的 SDK 唯一认的方式），
 * 值来自 `local.properties`，编译期注入：
 *
 * ```gradle
 * manifestPlaceholders = [
 *     AMAP_KEY:    project.findProperty("AMAP_KEY") ?: "",
 *     BAIDU_AK:    project.findProperty("BAIDU_AK") ?: "",
 *     TENCENT_KEY: project.findProperty("TENCENT_KEY") ?: "",
 * ]
 * ```
 *
 * ## 为什么这里读的是 meta-data 而不是 BuildConfig
 *
 * 因为三家 SDK **只认 manifest 的 meta-data**。
 * 既然 key 必须在 manifest 里，运行时自然也从那儿读——
 * 一处来源，不会出现「BuildConfig 有、manifest 没有」这种半配置状态。
 *
 * ## 会不会泄露 key
 *
 * key 编译进 APK 就等于**公开**了（谁都能反编译拿到）。
 * 这不是我们的问题，是这三家的规则：key 本来就要绑包名 + 签名，
 * 别人拿到也用不了（包名对不上、签名对不上）。
 * 所以 key 的安全边界是「**签名**」，不是「保密」。
 */
object ProviderAvailability {

    @Volatile
    private var cached: Map<String, String>? = null

    /** 三家的状态（每一项都有，不因为没配就消失）。 */
    fun detect(context: Context): List<ProviderStatus> {
        val meta = readMetaData(context)
        return MapProvider.values().map { p ->
            ProviderStatus(
                id = p.id,
                displayName = p.displayName,
                keyConfigured = !meta[p.manifestKeyName].isNullOrBlank(),
                nativeCoordinateSystem = p.nativeCoordinateSystem.id,
                keyHint = p.keyHint,
            )
        }
    }

    /** 配了 key 的那些家的 id。 */
    fun availableIds(context: Context): List<String> =
        detect(context).filter { it.keyConfigured }.map { it.id }

    /**
     * 清单缓存。
     *
     * PackageManager 的查询不便宜，而这个会被每次进设置页都调一次，
     * 所以缓存下来。进程重启自然失效——不影响正确性。
     */
    private fun readMetaData(context: Context): Map<String, String> {
        cached?.let { return it }
        val out = HashMap<String, String>()
        runCatching {
            val info = context.packageManager.getApplicationInfo(
                context.packageName, PackageManager.GET_META_DATA,
            )
            val bundle: Bundle = info.metaData ?: Bundle()
            for (p in MapProvider.values()) {
                val value = bundle.getString(p.manifestKeyName)
                    ?: runCatching {
                        val resId = bundle.getInt(p.manifestKeyName, 0)
                        if (resId != 0) context.getString(resId) else null
                    }.getOrNull()
                if (!value.isNullOrBlank()) out[p.manifestKeyName] = value
            }
        }
        cached = out
        return out
    }

    /**
     * 读某家的 key（manifest 里那份）。
     *
     * 路径规划要用它——但注意：Android SDK 的 key 和
     * Web 服务的 key 是**两套**，高德要在同一个控制台分别创建。
     */
    fun readKey(context: Context, provider: MapProvider): String =
        readMetaData(context)[provider.manifestKeyName] ?: ""

    /** 清缓存（改了 local.properties 重装 APK 后用不到，这里只是留个口子）。 */
    fun invalidateCache() {
        cached = null
    }
}
