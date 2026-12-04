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

android {
    namespace = "com.thirdchair.location"
    compileSdk = 34

    defaultConfig {
        // Android 8.0 起后台定位必须前台服务；8.0 以下不需要常驻通知。
        minSdk = 26
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        consumerProguardFiles("consumer-rules.pro")
    }

    buildFeatures {
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    testOptions {
        unitTests.isReturnDefaultValues = true
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.work:work-runtime-ktx:2.9.1")

    // ---- 三家定位 SDK ----
    //
    // 版本号要按各家官网**核对**过再定版：
    //     这三家都在改包结构（尤其是高德，6.x 之后拆过 artifact），
    //     写错版本号的表现是「编译不过」，不是「运行不对」——
    //     这一点还算友好。
    //
    // 依赖冲突：三家都带 so（armeabi-v7a / arm64-v8a / x86_64）。
    // 如果出现重复 so 的打包冲突，用 excludes 排掉，
    // 或者在 app 模块统一 abiFilters 只留 arm64-v8a + armeabi-v7a。
    implementation("com.amap.android:amap-location:6.4.9")
    implementation("com.baidu.lbsyun:BaiduMapSDK_Location:9.3.7")
    implementation("com.tencent.lbs:tencent-location-sdk:6.5.0")

    testImplementation("junit:junit:4.13.2")
    // org.json 的真实实现（JVM 单测用）。
    // Android 的 android.jar 里的 org.json 是空壳，不加这个依赖的话，
    // RouteResponseParserTest 会全部拒绝运行（报 "not mocked"）。
    testImplementation("org.json:json:20240303")
}
