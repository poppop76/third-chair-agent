# 地图 key 怎么申请、怎么填

开源项目：**key 是使用者自己的**，不归项目所有。
本仓库只负责「把 key 填进正确的地方」。

---

## 一、每家要两把钥匙

| 用途 | 高德 | 百度 | 腾讯 |
|---|---|---|---|
| **定位 SDK** | Android 平台 key | Android 端 AK | SDK key |
| **路线规划** | Web 服务 key | **服务端** AK | WebServiceAPI key |

同一个控制台里**分别创建**，「服务平台」类型不同。

拿定位的 key 去调 Web 服务接口，会被回 `INVALID_USER_KEY`——
这是最常见的踩坑。**只配定位的 key 也行**：采集正常，只是里程停在估算值上。
界面里 `ProviderAvailability.detect()` 会把两件事分开报
（`keyConfigured` / `routeKeyConfigured`），别当成故障。

---

## 二、包名

```
com.thirdchair
```

三家的 key 都跟 **包名 + 签名 SHA1** 绑定，包名写错 key 直接不生效。

---

## 三、SHA1 怎么算

key 绑的是**签名证书**的 SHA1，不是 keystore 文件的路径。

### 调试版

用 Android 默认的 debug keystore：

```powershell
keytool -list -v -keystore "$env:USERPROFILE\.android\debug.keystore" -alias androiddebugkey -storepass android -keypass android
```

输出里找 `SHA1:` 那一行。

> **注意**：`debug.keystore` 是**每台机器各自生成**的，
> 所以你的 SHA1 跟别人的不一样。
> 换机器开发就要重新申请一个 key，或者把自己的 debug.keystore 一起带走。

### 发布版

先用 `keytool` 生成一个 keystore（**密码要自己定，`.jks` 不进版本库**）：

```powershell
keytool -genkeypair -v -keystore thirdchair-release.jks -alias thirdchair -keyalg RSA -keysize 2048 -validity 10000
```

然后算 SHA1：

```powershell
keytool -list -v -keystore thirdchair-release.jks -alias thirdchair
```

> keystore 和密码**不能进版本库**（`.gitignore` 已经挡了 `*.jks` / `*.keystore`）。

### 所以一共要申请几个？

- 调试版：每家 2 把 → **6 把**
- 发布版：每家 2 把 → **6 把**

（也可以先只申请调试版，跑通再说。）

---

## 四、高德的具体步骤

1. 打开 [高德开放平台控制台](https://console.amap.com/dev/key/app)，注册并完成**开发者认证**
   （个人认证就能创建 Android 平台的 key；企业认证的额度和调用频率更高）
2. 「应用管理 → 我的应用 → 创建新应用」
   - 应用名称：`第三把椅子`
   - 应用类型：`Android 平台`
   - 填写包名 `com.thirdchair` 和上面算出来的 **SHA1**
3. 在这个应用下「添加 Key」，**添加两次**：
   - 第一次服务平台选 **Android 平台** → 这是**定位 SDK** 的 key
   - 第二次服务平台选 **Web服务** → 这是**路线规划** 的 key
4. 把两个 key 填进 `frontend/android/local.properties`：

```properties
AMAP_KEY=你的定位SDK_key
AMAP_ROUTE_KEY=你的Web服务_key
```

5. 重新构建 APK（key 是编译进 manifest 的，改了要重编）：

```powershell
cd E:\tc-repo\frontend\android
.\gradlew.bat assembleDebug
```

---

## 五、填进去之后

| 位置 | 名字 |
|---|---|
| 定位 key | `com.amap.api.v2.apikey` |
| 路线 key | `com.thirdchair.route.amap` |

（百度 `com.baidu.lbs.API_KEY` / `com.thirdchair.route.baidu`，
腾讯 `com.tencent.lbs.APPKEY` / `com.thirdchair.route.tencent`。）

这两个名字由 `MapProvider.manifestKeyName` / `routeManifestKeyName` 定义，
值由 `app/build.gradle` 的 `manifestPlaceholders` 从 `local.properties` 注入。

**没填也能编译**（空串进 manifest），界面会明说「这家没配 key」，
不会静默失败。

---

## 五之二、实测过的高德 v5 返回结构

2026-12-07 用真实的 Web 服务 key 打了一次高德 v5 路线规划，
返回长这样（**这是解析器要面对的真东西**）：

```json
{"status":"1","info":"OK","infocode":"10000","count":"1","route":{
  "origin":"116.397428,39.90923","destination":"116.398,39.912","paths":[
    {"distance":"607",
     "cost":{"duration":"486"},
     "steps":[{"instruction":"向北步行391米右转","orientation":"北",
               "road_name":"","step_distance":"391"}]}]}}
```

两个容易踩的点：

1. **时长在 `paths[].cost.duration`**，不在 `paths[].duration`。
   顶层那个 `duration` 是 v3 的老写法。
2. `distance` 和 `duration` 都是**字符串**，不是数字。

（这两点都写进 `RouteResponseParserTest` 的测试数据了——
测试数据必须来自真实响应，手编的会给假信心。）

顺带确认：**不需要 IP 白名单，也不需要数字签名**，只传 `key` 就能调通。

## 六、常见问题

| 现象 | 多半是 |
|---|---|
| 定位一直报 key 错 | 包名或 SHA1 不对；或者用了 Web 服务的 key 去调定位 SDK |
| 定位正常，里程一直是「估算」 | 只配了定位 key，**没配路线 key** |
| 换电脑后 key 失效 | debug.keystore 变了 → SHA1 变了 |
| 高德控制台看不到这个 key | 加在错的应用下了，或者认证没过 |
| 百度报「服务端 AK 无效」 | 拿了「浏览器端 AK」——要的是**服务端** AK |

---

## 七、仓库里相关的东西

| 文件 | 干什么 |
|---|---|
| `frontend/android/local.properties` | key 填在这（机器相关，不进版本库） |
| `frontend/android/app/build.gradle` | `manifestPlaceholders` 注入 |
| `frontend/android/app/src/main/AndroidManifest.xml` | 6 个 `meta-data` |
| `frontend/android/thirdchair-location/.../MapProvider.kt` | key 的名字和提示文案 |
| `frontend/android/thirdchair-location/.../ProviderAvailability.kt` | 探测「配了哪几家」 |
| `frontend/android/thirdchair-location/.../MapKeySetupGuide.kt` | 界面上给用户看的申请指引 |
