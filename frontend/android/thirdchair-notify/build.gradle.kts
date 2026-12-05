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
    namespace = "com.thirdchair.notify"
    compileSdk = tcCompileSdk

    defaultConfig {
        minSdk = tcMinSdk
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
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    // 用来判断「应用现在在不在前台」。
    implementation("androidx.lifecycle:lifecycle-process:2.8.4")
    testImplementation("junit:junit:4.13.2")
}
