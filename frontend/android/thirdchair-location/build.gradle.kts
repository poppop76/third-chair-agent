// 第三把椅子 · 定位原生模块
//
// 这个模块做四件事：
//   1. 抽象层：统一封装高德 / 百度 / 腾讯的定位 SDK（ILocationProvider）
//   2. 坐标归一：三家坐标系不同，出口一律换成 GCJ-02
//   3. 省电感知：省电模式开着就主动停采集（不是等系统来限制）
//   4. 权限与保活：运行时权限弹窗 + 国产 ROM 的后台保活引导
//
// **它不做判定**（停留 / 出行方式 / 里程）——
// 那些是「口径」，住在设备域（Python）里，才能被测、能被统一改。
// 它只负责「把点采上来、采得省电、经纬度不乱」。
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

android {
    namespace = "com.thirdchair.location"
    compileSdk = tcCompileSdk

    defaultConfig {
        // Android 8.0 起后台定位必须前台服务；8.0 以下不需要常驻通知。
        minSdk = tcMinSdk
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        consumerProguardFiles("consumer-rules.pro")
    }

    buildFeatures {
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_21
        targetCompatibility = JavaVersion.VERSION_21
    }

    kotlinOptions {
        jvmTarget = "21"
    }

    testOptions {
        unitTests.isReturnDefaultValues = true
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.work:work-runtime-ktx:2.9.1")

    // 三家的定位 SDK **不在这个模块**——
    // 它们是闭源 AAR，拆在 :thirdchair-location-providers 里，
    // 那边默认不参与编译。核心只留抽象（ILocationProvider / IRoutePlanner）。
    // 核心通过反射去找实现（见 LocationProviderFactory）。

    testImplementation("junit:junit:4.13.2")
    // org.json 的真实实现（JVM 单测用）。
    // Android 的 android.jar 里的 org.json 是空壳，不加这个依赖的话，
    // RouteResponseParserTest 会全部拒绝运行（报 "not mocked"）。
    testImplementation("org.json:json:20240303")
}
