# 三家地图的定位实现

**这个模块默认不参与编译。**

## 为什么

高德 / 百度 / 腾讯的定位 SDK 是**闭源 AAR**，得从各家控制台手动下载——
它们没有可用的 Maven 坐标（写死版本号去拉，拉到的多半是 404）。

所以三家的实现被拆到这个独立模块，而核心模块（`:thirdchair-location`）
**不直接引用它们**：核心用反射按类名去找实现：

```
com.thirdchair.location.providers.AmapLocationProvider
com.thirdchair.location.providers.BaiduLocationProvider
com.thirdchair.location.providers.TencentLocationProvider
com.thirdchair.location.providers.AmapRoutePlanner
com.thirdchair.location.providers.BaiduRoutePlanner
com.thirdchair.location.providers.TencentRoutePlanner
```

模块没编进来时，`LocationProviderFactory.create()` 返回 null，
前台服务会把通知栏写成「高德地图 的定位模块还没接进来」——
用户看到的是一句可执行的话，不是静默失败。

好处：**没配 key 的人也能编译、能装、能跑**（只是没有这一家的数据）。

## 接进来要做的三步

### 1. 放 AAR

从三家控制台下载定位 SDK，放进本目录的 `libs/`：

| 厂家 | 拿什么 | 从哪拿 |
|---|---|---|
| 高德 | 定位 SDK（Android 平台） | 高德开放平台 → 我的应用 → 下载 SDK |
| 百度 | 定位 SDK（Android 端） | 百度地图开放平台 → 开发文档 → SDK 下载 |
| 腾讯 | 定位 SDK（Android 端） | 腾讯位置服务 → 开发文档 → SDK 下载 |

**key 要跟包名 + 签名 SHA1 绑定**，调试版和发布版的 SHA1 不一样，
两套 key 要分别申请。key 放在 AndroidManifest 的 meta-data 里：

```xml
<meta-data android:name="com.amap.api.v2.apikey" android:value="..." />
<meta-data android:name="com.baidu.lbs.API_KEY" android:value="..." />
<meta-data android:name="com.tencent.lbs.APPKEY" android:value="..." />
```

> 路线规划要的是**另一把 key**（Web 服务 / 服务端类型），
> 名字见 `MapProvider.routeManifestKeyName`。

### 2. 打开模块

`frontend/android/settings.gradle` 里取消这行的注释：

```gradle
include ':thirdchair-location-providers'
```

### 3. 依赖它

`frontend/android/app/build.gradle` 的 `dependencies` 里加：

```gradle
implementation project(':thirdchair-location-providers')
```

## 可能撞到的坑

- **重复的 so**：三家都带 `armeabi-v7a` / `arm64-v8a` / `x86_64`。
  打包报冲突时，在 app 模块统一 `abiFilters` 只留 `arm64-v8a` + `armeabi-v7a`。
- **类名被混淆**：实现类是按名字反射找的，
  `consumer-rules.pro` 已经 keep 住，别删。
- **SDK 版本和代码对不上**：三家都在改包结构（高德 6.x 之后拆过 artifact），
  表现是「编译不过」，不是「运行不对」——这点还算友好。
