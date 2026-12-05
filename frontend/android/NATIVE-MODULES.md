# Kotlin 原生模块

两个模块，跟 Vue 前端（Capacitor）一起编进 APK。

| 模块 | 干什么 |
|---|---|
| `thirdchair-notify` | 把「待确认的卡片」变成**手机系统提示**；通知上的按钮直接回执卡片（不过 JS 层——应用可能已经被系统杀了） |
| `thirdchair-location` | 定位的**核心**：坐标归一、省电感知、权限、前台服务、采集上报、可用性探测 |
| `thirdchair-location-providers` | 三家的**具体实现**（高德 / 百度 / 腾讯）。**默认不参与编译**——它们的 SDK 是闭源 AAR，见那个目录的 README |

---

## 为什么三家实现要单独拆一个模块

高德 / 百度 / 腾讯的定位 SDK 必须**手动下载 AAR**（没有可用的 Maven 坐标）。
把它们和核心放一个模块，等于「没配 key 的人连编译都过不去」。

所以核心模块不直接引用它们，改用**反射**按类名找：

```
com.thirdchair.location.providers.AmapLocationProvider
```

模块没编进来时 `LocationProviderFactory.create()` 返回 null，
前台服务把通知栏写成「高德地图 的定位模块还没接进来」——
用户看到一句可执行的话，而不是静默失败。

代价是一次 `Class.forName`（几十微秒，只在采集启动时发生）。

---

## 1. 权限

**Android 的定位权限分两段，必须说清楚。**

**第一段：前台定位**（弹窗）
- `ACCESS_FINE_LOCATION`（精确位置）
- `ACCESS_COARSE_LOCATION`（大致位置）
- `POST_NOTIFICATIONS`（Android 13 起，前台服务要能弹通知）

这三个可以一起弹一次窗。Android 12 起用户还能只给「大致位置」——
那也能用，只是精度差一截。

**第二段：后台定位**（Android 11 起**不是弹窗**）

`ACCESS_BACKGROUND_LOCATION` 在 Android 11（API 30）开始**不能**跟前台定位一起申请：
必须先拿到前台定位，再单独申请，而且系统会跳到**设置页**让用户选「始终允许」。
Android 10（API 29）不一样，可以一起申请。

所以后台权限的结果不是 `onRequestPermissionsResult` 回来的（那是设置页），
得在 `onResume` 里重新查一遍 —— 这就是 `refreshBackgroundState` 存在的理由。

**不给「拒绝就别用」的硬拦截。** 用户可能只给「大致位置」，也可能随时收回。
硬拦截会让 App 在用户收回权限后直接不可用 —— 那更糟。
正确做法是**降级运行**（大致位置也能用），并在界面上如实说「定位精度较低」。

---

## 2. key 放哪

**每家有两把钥匙：**

| 用途 | 高德 | 百度 | 腾讯 |
|---|---|---|---|
| **定位 SDK** | Android 平台 key | Android 端 AK | SDK key |
| **路线规划（Web 服务）** | Web 服务 key | **服务端** AK | WebServiceAPI key |

同一个控制台里分别创建，**key 的「服务平台」类型不同**。
拿定位的 key 去调 Web 服务接口，会被回 `INVALID_USER_KEY`。

**只配定位的 key 也行** —— 采集正常，只是里程停在估算值上。
`ProviderAvailability.detect()` 会把两件事分开说（`keyConfigured` / `routeKeyConfigured`）。

key 放 AndroidManifest 的 meta-data：

```xml
<meta-data android:name="com.amap.api.v2.apikey" android:value="${AMAP_KEY}" />
<meta-data android:name="com.baidu.lbs.API_KEY" android:value="${BAIDU_KEY}" />
<meta-data android:name="com.tencent.lbs.APPKEY" android:value="${TENCENT_KEY}" />

<!-- 路线规划是另一把 -->
<meta-data android:name="com.thirdchair.route.amap" android:value="${AMAP_ROUTE_KEY}" />
<meta-data android:name="com.thirdchair.route.baidu" android:value="${BAIDU_ROUTE_KEY}" />
<meta-data android:name="com.thirdchair.route.tencent" android:value="${TENCENT_ROUTE_KEY}" />
```

key 是**用户自己填的**（开源项目，不用发行方统一配），
所以走 `local.properties` 注入，`.gitignore` 排除。

---

## 3. 省电模式

`PowerManager.isPowerSaveMode()` 为 true 时**主动停采集**，而不是等系统来限制。

不同厂商 ROM 对省电模式下定位的限制行为不一致，被动等待可能出意外。
所以：

1. 监听 `PowerManager.ACTION_POWER_SAVE_MODE_CHANGED`
2. 每次定位回调里再查一次 `isPowerSaveMode()`（二级兜底，
   因为部分 ROM 不触发标准广播）
3. 省电开着时：停 SDK、留前台通知（文案改成「省电模式已开启，定位暂停」）、
   释放 `PARTIAL_WAKE_LOCK`、本地记一条暂停事件

省电关掉时，广播触发，重新 `start()` 恢复采集。

---

## 4. 前台服务

后台持续定位**必须**用前台服务。Android 8.0 起后台应用每小时只能收到几次位置更新。

`LocationForegroundService` 在 `onCreate()` 里立刻 `startForeground()`，
然后按用户选的供应商初始化对应的 `ILocationProvider`。

权限（`AndroidManifest.xml` 里已声明）：

```xml
<uses-permission android:name="android.permission.FOREGROUND_SERVICE" />
<!-- Android 14 起：没有这个，startForeground() 抛 SecurityException -->
<uses-permission android:name="android.permission.FOREGROUND_SERVICE_LOCATION" />
```

采样间隔统一 **15~30 秒**。更密不会更准，只会更费电，
而且在省电模式触发之前就会被厂商的后台管控盯上。

---

## 5. 国产 ROM 保活

各家后台管控不一样，App 内提供「后台运行设置」引导页，跳对应厂商的电池设置：

| 厂商 | 要开的 |
|---|---|
| 小米 | 自启动 + 无限制 |
| OPPO / 一加 | 自启动 + 允许完全后台行为 |
| vivo | 自启动 + 后台高耗电 |
| 华为 | 手动管理 + 允许后台活动 |

`WorkManager` 设 15 分钟周期检测服务存活，作为最后兜底。

---

## 6. 坐标

三家坐标系不同，混用会偏移几十米：

| 厂家 | 原生坐标系 | 处理 |
|---|---|---|
| 高德 | GCJ-02 | 直接用 |
| 腾讯 | GCJ-02 | 直接用 |
| 百度 | BD-09 | 出口统一转 GCJ-02 |

**采集层、路径规划、本地存储一律用 GCJ-02。**
