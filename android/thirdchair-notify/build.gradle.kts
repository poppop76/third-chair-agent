plugins {
    id("com.android.library")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.thirdchair.notify"
    compileSdk = 34

    defaultConfig {
        minSdk = 26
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
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    // \u7528\u6765\u5224\u65ad\u300c\u5e94\u7528\u73b0\u5728\u5728\u4e0d\u5728\u524d\u53f0\u300d\u3002
    implementation("androidx.lifecycle:lifecycle-process:2.8.4")
    testImplementation("junit:junit:4.13.2")
}
