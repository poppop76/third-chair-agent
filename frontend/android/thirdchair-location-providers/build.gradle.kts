plugins {
    id("com.android.library")
    id("org.jetbrains.kotlin.android")
}

// 跟宿主工程对齐（Capacitor 的 variables.gradle 里定义）。
//
// 注意：不能用 `by rootProject.extra`——Gradle 的 extra 委托只读 String，
// 拿不到数字。直接取值再转。
val tcCompileSdk: Int = (rootProject.extra["compileSdkVersion"] as? Number)?.toInt() ?: 35
val tcMinSdk: Int = (rootProject.extra["minSdkVersion"] as? Number)?.toInt() ?: 26

/**
 * 三家地图的定位 / 路线实现。
 *
 * ## 为什么它是独立模块
 *
 * 高德 / 百度 / 腾讯的定位 SDK 是**闭源 AAR**，
 * 得从各家控制台手动下载（它们没提供可用的 Maven 坐标）。
 * 所以它们被拆到这个模块，**默认不参与编译**——
 * 核心模块（thirdchair-location）用反射去找这里的实现，
 * 没编进来时返回 null，App 照常装、照常跑，只是没有这一家的数据。
 *
 * ## 接进来要做的三步
 *
 * 1. 从三家控制台下载 SDK 的 AAR，放进本模块的 `libs/`：
 *    - 高德：定位 SDK（`amap-location`）
 *    - 百度：定位 SDK（`BaiduMapSDK_Location`）
 *    - 腾讯：定位 SDK（`tencent-location-sdk`）
 * 2. 取消 `frontend/android/settings.gradle` 里
 *    `include ':thirdchair-location-providers'` 那行的注释
 * 3. `frontend/android/app/build.gradle` 里加上
 *    `implementation project(':thirdchair-location-providers')`
 *
 * 细节见本目录的 README.md。
 */
android {
    namespace = "com.thirdchair.location.providers"
    compileSdk = tcCompileSdk

    defaultConfig {
        minSdk = tcMinSdk
        consumerProguardFiles("consumer-rules.pro")
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_21
        targetCompatibility = JavaVersion.VERSION_21
    }

    kotlinOptions {
        jvmTarget = "21"
    }
}

dependencies {
    // 核心抽象：ILocationProvider / IRoutePlanner / 坐标换算
    implementation(project(":thirdchair-location"))

    implementation("androidx.core:core-ktx:1.15.0")
    // 路线规划那边用协程发 HTTPS 请求
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")

    // 三家的定位 SDK（手动放的 AAR / jar）
    implementation(fileTree(dir = "libs", include = ["*.jar", "*.aar"]))
}
