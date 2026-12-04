# Android 定位原生模块

高德 / 百度 / 腾讯三家的定位适配，外加省电感知、权限弹窗、后台保活。

**它不做判定**（停留 / 出行方式 / 里程）——那些是「口径」，
住在设备域（Python）里，才能被测、能被统一改。
它只负责：**把点采上来、采得省电、经纬度不乱**。

---

## 目录

| 文件 | 干什么 |
|---|---|
| `MapProvider` | 三家地图的枚举（id / 原生坐标系 / key 在 manifest 里的名字） |
| `Coordinates` | 坐标换算（WGS-84 / GCJ-02 / BD-09）与球面距离。**纯函数，有单测** |
| `ILocationProvider` | 定位抽象：start / stop / setListener / setInterval |
| `AmapLocationProvider` | 高德实现 |
| `BaiduLocationProvider` | 百度实现（向 SDK 要 GCJ-02，同时保留 BD-09 换算兜底） |
| `TencentLocationProvider` | 腾讯实现 |
| `LocationProviderFactory` | 按供应商造实现 |
| `ProviderAvailability` | **探测用户配了哪几家的 key** |
| `PowerSaveMonitor` | 省电模式感知（广播 + 主动查询） |
| `LocationForegroundService` | 前台服务：采集、攒批上报、心跳 |
| `LocationPermissionManager` | 运行时权限（前台一段、后台一段） |
| `IRoutePlanner` / 高德 / 百度 / 腾讯 / `RouteFallback` | 路线规划抽象 + 三家实现 + 直线距离兜底 |
| `BatteryOptimizationGuide` | 国产 ROM 的后台保活引导 |
| `KeepAliveWorker` | 15 分钟一次的服务存活兜底 |
| `LocationUploader` | 把点送到设备域（127.0.0.1 的 Python 引擎） |
| `CardNotificationManager` | **待确认的卡片 -> 手机系统提示**（`thirdchair-notify`） |
| `CardConfirmReceiver` | 通知上直接回执卡片（不经过 JS 层） |

---

## 1. 接进 App

### 1.1 依赖

```kotlin
// app/build.gradle.kts
dependencies {
    implementation(project(":thirdchair-location"))
}
```

### 1.2 key 放哪

**每家有两把钥匙：**

| 用途 | 高德 | 百度 | 腾讯 |
|---|---|---|---|
| **定位 SDK** | Android 平台 key | Android 端 AK | SDK key |
| **路线规划（Web 服务）** | Web 服务 key | **服务端** AK | WebServiceAPI key |

同一个控制台里分别创建，**key 的「服务平台」类型不同**。
拿定位的 key 去调 Web 服务接口，会被回 `INVALID_USER_KEY`。

**只配定位的 key 也行** —— 采集正常，只是里程停在估算值上。
`ProviderAvailability.detect()` 会把两件事分开说（`keyConfigured` / `routeKeyConfigured`）。

`local.properties`（**不进版本库**）：

```properties
AMAP_KEY=你的高德定位key
BAIDU_AK=你的百度定位ak
TENCENT_KEY=你的腾讯定位key

# 路线规划用的（可以不配，不配就走直线距离乘系数的估算）
AMAP_ROUTE_KEY=你的高德web服务key
BAIDU_ROUTE_AK=你的百度服务端ak
TENCENT_ROUTE_KEY=你的腾讯web服务key
```

`app/build.gradle.kts`：

```kotlin
android {
    defaultConfig {
        applicationId = "com.thirdchair.app"     // ← 申请 key 时填的就是它

        manifestPlaceholders += mapOf(
            "AMAP_KEY"    to (project.findProperty("AMAP_KEY") as String? ?: ""),
            "BAIDU_AK"    to (project.findProperty("BAIDU_AK") as String? ?: ""),
            "TENCENT_KEY" to (project.findProperty("TENCENT_KEY") as String? ?: ""),
            "AMAP_ROUTE_KEY"    to (project.findProperty("AMAP_ROUTE_KEY") as String? ?: ""),
            "BAIDU_ROUTE_AK"    to (project.findProperty("BAIDU_ROUTE_AK") as String? ?: ""),
            "TENCENT_ROUTE_KEY" to (project.findProperty("TENCENT_ROUTE_KEY") as String? ?: ""),
        )
    }
}
```

`app/src/main/AndroidManifest.xml`：

```xml
<application ...>
    <!-- 三家的 key 都放在 meta-data 里（这是三家的 SDK 唯一认的方式） -->
    <meta-data android:name="com.amap.api.v2.apikey"   android:value="${AMAP_KEY}" />
    <meta-data android:name="com.baidu.lbs.API_KEY"    android:value="${BAIDU_AK}" />
    <meta-data android:name="com.tencent.lbs.APPKEY"   android:value="${TENCENT_KEY}" />

    <!-- 路线规划的 key（另一把） -->
    <meta-data android:name="com.thirdchair.route.amap"    android:value="${AMAP_ROUTE_KEY}" />
    <meta-data android:name="com.thirdchair.route.baidu"   android:value="${BAIDU_ROUTE_AK}" />
    <meta-data android:name="com.thirdchair.route.tencent" android:value="${TENCENT_ROUTE_KEY}" />

    <service
        android:name="com.thirdchair.location.LocationForegroundService"
        android:foregroundServiceType="location"
        android:exported="false" />
</application>
```

> **为什么 key 在 manifest 而不是 BuildConfig**：
> 三家 SDK 只认 manifest 的 meta-data。既然 key 必须在 manifest 里，
> 运行时自然也从那儿读——**一处来源**，不会出现
> 「BuildConfig 有、manifest 没有」这种半配置状态。
>
> **安全性**：key 会进 APK，等于公开。这是三家的规则
> （key 本来就要绑包名 + 签名，别人拿到也用不了）。
> 真正的边界是**签名**，不是保密。

### 1.2b 开源项目的 key 流程

**仓库里没有任何 key，发行包里也没有。**

映射 API 的 key 属于**用户自己**（自己的账号、自己的额度、
自己的隐私边界）——这不是商业项目，不能由项目方统一持有。

所以流程是这样：

```
用户 clone 仓库
  -> 填自己的 key 到 local.properties
  -> 自己构建、自己安装
  -> 打开 App，自动识别出「你配了哪几家」，供他选择
```

**“识别出你配了哪几家”怎么做到的：**

- `ProviderAvailability.detect(context)` 读 AndroidManifest 的 meta-data，
  配了就是 `keyConfigured = true`。
- 三家的定位 key 和路线 key 是**分开的**，所以报两个字段
  （`keyConfigured` / `routeKeyConfigured`）——
  “能定位但里程是估算的”这个状态也得能说清楚。
- 用户的**选择**写回设备域（`PUT /v1/map-provider`），
  设备域不存 key、只存「选了哪家」这个结论。

**为什么不在 App 里让用户现场输入 key：**

三家的 SDK 都**只从 AndroidManifest 的 meta-data 读 key**，
没有官方的运行时设置接口。
所以 key 只能编译期进去——App 里能做的最价值的事，
就是**把「要填什么」摆到用户面前**：

| 组件 | 作用 |
|---|---|
| `AppSignature.sha1(context)` | 运行时算出**当前安装包的签名 SHA1** |
| `AppSignature.packageName(context)` | 当前包名 |
| `MapKeySetupGuide.steps(...)` | 三家的申请链接、要选的 key 类型、要填的字段 |

设置页把这些直接渲染成一张「申请清单」就行了——
用户不用去命令行算 SHA1，也不用去查文档。

**没配任何 key 时，App 是什么状态：**

- 能装、能用，只是**没有定位数据**（先前的功能一眼不亲）；
- 前台服务**不启动**（启动了也取不到位置，只会在日志里留「KEY 错」）；
- 通知栏里写着「还没配地图 key」；
- 界面上应该引导去配置页。

**这些都不是「崩溃」**——而是开源项目的**正常初始状态**。

### 1.3 SHA1

```bash
python tools/android_sha1.py                 # 调试版
python tools/android_sha1.py --release <keystore> <别名> <密码>   # 发布版
```

**调试版和发布版的 SHA1 不一样**，两家平台都要填两套。
包名也要跟 `applicationId` 完全一致。

---

## 2. 「用户装了哪些地图」怎么检测

```kotlin
val statuses = ProviderAvailability.detect(context)
// -> [{id:"amap", keyConfigured:true, ...}, {id:"baidu", keyConfigured:false, ...}]
```

读的是 manifest 的 meta-data，所以**填了就是 true，没填就是 false**。

注意：**填了 ≠ 能用**。key 配错、SHA1 对不上、配额用完，
都要真机跑一次才知道（`ILocationProvider.Listener.onError` 会报
`key_invalid` / `network` / `no_permission`）。

把探测结果报给设备域（引擎记住「哪几家能用」）：

```http
PUT /v1/map-provider
{"available": ["amap", "baidu"]}
```

用户的**选择**也写在这儿：

```http
PUT /v1/map-provider
{"selected": "baidu"}
```

> **为什么不放账号域**：key 是**按安装**绑的（包名 + 签名 SHA1），
> 换设备、换构建变体 key 就不成立。
> 「用哪家地图」是**这台设备**的事，不是「这个人」的事。

---

## 3. 权限

两段，**不能一次要完**：

| 阶段 | 权限 | 表现 |
|---|---|---|
| 前台 | `ACCESS_FINE_LOCATION` / `ACCESS_COARSE_LOCATION` / `POST_NOTIFICATIONS` | 弹窗 |
| 后台 | `ACCESS_BACKGROUND_LOCATION` | Android 11+ **跳设置页**，不是弹窗 |

```kotlin
val pm = LocationPermissionManager(activity)
pm.requestForeground(
    onRationale = { missing -> showWhyDialog(missing) },
    onResult = { ok -> if (ok) pm.requestBackground { bg -> ... } },
)
// 从设置页回来时，在 onResume 里重新确认一次
pm.refreshBackgroundState { granted -> ... }
```

**用户只给「大致位置」也能用**（精度差一截），
不要硬拦截——那会让 App 在用户收回权限后直接不可用。

---

## 4. 省电模式

`PowerManager.isPowerSaveMode()` + `ACTION_POWER_SAVE_MODE_CHANGED` 广播。

省电模式**开着**时：

- 停掉底层 SDK 的定位（**主动停**，不等系统来限制）；
- 通知文案改成「省电模式已开启，定位暂停」；
- 不持有任何 WakeLock；
- 关掉之后自动恢复。

另外，**每次定位回调里再查一次**——部分 ROM 不发标准广播，
这是二级保障。

### 关于 WakeLock

**这个模块不常驻持有 PARTIAL_WAKE_LOCK。**

常驻持有会让 CPU 永远不睡，那正是这个功能要避免的耗电。
定位 SDK 自己会调度唤醒（AlarmManager），拿到点就释放。
省电模式下更是一个都不持有。

---

## 5. 国产 ROM 保活

```kotlin
val steps = BatteryOptimizationGuide.stepsFor()   // 按 Build.MANUFACTURER 给步骤
BatteryOptimizationGuide.open(context, BatteryOptimizationGuide.Target.AUTO_START)
```

只能**引导**，不能替用户点（越权，而且很多 ROM 不允许）。
每家给一组候选 Intent，逐个试——这些页面路径 ROM 升级就改。

WorkManager 15 分钟兜底（`KeepAliveWorker`）：
靠服务每分钟写一次心跳判断服务还活着没有。

---

## 6. 采集 -> 设备域

```kotlin
LocationForegroundService.start(
    context,
    providerId = "amap",
    baseUrl = "http://127.0.0.1:$port",
    token = engineToken,
    intervalMillis = 20_000L,
)
```

服务自己攒批（20 个点或 2 分钟），
POST 到 `POST /v1/observation/points`（坐标已经是 GCJ-02）。

停止时用 `LocationForegroundService.stop(context)`。

---

## 6b. 手机系统提示（thirdchair-notify）

卡片生在对话里，但对话结束后应用往后台一边，
用户可能就去干别的事了。没有系统提示，
那张卡就只能等下次打开 App 才看得到——而很多人不会再打开了。

```kotlin
val notify = CardNotificationManager(
    context = this,
    engineBaseUrl = "http://127.0.0.1:$port",
    engineToken = token,
    openAppIntent = Intent(this, MainActivity::class.java),
)
// 一轮对话结束后，把这一轮的卡发出去
notify.notify(reply.cards.map { it.toPayload() })
```

**两个关键行为**：

- **应用在前台时不发**（`ProcessLifecycleOwner` 判断）——
  界面上就看得到的东西再发一条通知，就是往人眼前堆噪音。
- **通知上的按钮直接回执**（`CardConfirmReceiver`）——
  不经过 JS 层（应用可能已经被杀了），
  直接请求设备域的 `POST /v1/confirm`。

**它能成立的前提**：卡片必须落盘——
`state/pending_cards.json`（已做）。否则 App 被杀之后卡也没了，
通知就是一个指向空白的链接。

## 7. 已知缺口（**这一轮还没做**）

这一轮**没有 Android SDK / Gradle 环境**，所以下面这些**没有编译过、没有真机跑过**：

- [ ] 三家 SDK 的具体 API 调用（版本号要按官网核对，见 `build.gradle.kts` 的注释）
- [ ] 依赖冲突（三家都带 so，可能要 `excludes` 或 `abiFilters`）
- [ ] Android 11+ 后台定位「跳设置页」的完整回路
- [ ] 保活引导在各家 ROM 上的实际路径
- [ ] RN 侧的桥接（本模块是纯 Android，RN 调用要再包一层 `ReactPackage`）
- [ ] `thirdchair-notify` 同样没编译过（平台监控、通知点击、回执的实机路径）

**先按 `src/test/.../CoordinatesTest.kt` 跑 JVM 单测**——
坐标换算是纯函数，能在这一步就验掉。

```bash
cd android && ./gradlew :thirdchair-location:testDebugUnitTest
```

没有 Gradle 的环境也能跑一个轻量自检（括号平衡）：

```bash
python tools/kt_lint.py
```

它拣过一次真的错（修 ProviderAvailability 时少了一个大括号）——
没有编译器的时候，这类检查是最便宜的护栏。

---

## 8. 跟设备域的分工

| 谁 | 干什么 |
|---|---|
| **Android（本模块）** | 采点、省电、权限、路径规划、保活 |
| **设备域（Python）** | 停留 / 行程判定、出行方式、坐标归一、日聚合 |
| **账号域（服务器）** | 什么都不管——位置数据**不上云** |

坐标归一在**两边都做**（Android 出口换算一次，Python 入口再兜一次）：
猜错一次，后面全错，而且很难查。
