# 地图 key 怎么申请、怎么填

开源项目：**key 是使用者自己的**，不归项目所有。
本仓库只负责「把 key 填进正确的地方」。

---

## 〇、先看这里：现在有两种填法

| 填法 | 填哪 | 什么时候用 |
|---|---|---|
| **App 里填**（推荐） | 「我的 → 地图与定位」 | 装机就能用，不用重新打包 |
| **编译期填** | `frontend/android/local.properties` | 要跑**原生定位 SDK**（采集足迹）时 |

区别在**要多少把钥匙**：

| 用途 | 哪把 key | 能不能在 App 里填 |
|---|---|---|
| 地图底图（JS API） | Web端(JS) | ✅ 能 |
| JS 安全密钥 | 同上那张单子上的「安全密钥」 | ✅ 能 |
| 算路 / 逆地理编码 / POI | Web服务 | ✅ 能 |
| **原生定位采集** | Android 平台 | ❌ 不能（绑包名+SHA1，编译进 APK） |

所以普通用户**一把都不用编译期填**——在 App 里填好就能看地图、算路、搜地点。
只有要让 App **在后台采集足迹**（原生的那三家 SDK）时，才需要编译期那把。

---

## 一、每家要几把钥匙

| 用途 | 高德 | 百度 | 腾讯 |
|---|---|---|---|
| **定位 SDK** | Android 平台 key | Android 端 AK | SDK key |
| **地图底图** | Web端(JS) key + 安全密钥 | — | — |
| **路线规划 / 地理编码** | Web 服务 key | **服务端** AK | WebServiceAPI key |

同一个控制台里**分别创建**，「服务平台」类型不同。

拿定位的 key 去调 Web 服务接口，会被回 `INVALID_USER_KEY`——
这是最常见的踩坑。**只配定位的 key 也行**：采集正常，只是里程停在估算值上。
界面里 `ProviderAvailability.detect()` 会把两件事分开报
（`keyConfigured` / `routeKeyConfigured`），别当成故障。

**高德的 JS key 2021 年后还要配「安全密钥」**（securityJsCode），
在同一张 key 详情页上拿。不配的话请求会被静默拒绝——
不报错，只是所有请求都没结果。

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

## 三之二、在 App 里填（不用重新打包）

1. 打开 App →「我的」→「地图与定位」
2. 选一家（高德 / 百度 / 腾讯），按槽位把 key 填进去：
   - **Web 端(JS API)**：底图用
   - **JS 安全密钥**：高德 2021 年后的 key 必须配
   - **Web 服务**：算路、逆地理编码、POI 搜索用
3. 每把填完点「存」。存完点「试」验一下通不通。

Key 存进**本机保管库**（Android: App 私有目录；Windows: DPAPI），
**不落配置文件、不回显**。所以填过的槽位只显示「已配」，
要改就重新填一遍。

> 「在用」标记只给**配了 Key** 的那家——
> 没配 Key 的挑了也用不了，显示成「在用」是误导。

---

## 四、高德的具体步骤（编译期那把定位 key）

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
| 底图一片空白，但 App 里说 key 已配 | 多半是**安全密钥**没填（2021 年后的 JS key 必须配） |
| 算路说「没算出来」，但 POI 能搜到 | 填的是 JS 的 key，不是 **Web服务** 的 key |
| 底图能开，但算路一直失败 | 同一个原因：JS key 和 Web服务 key **不是同一把** |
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
| `frontend/src/components/settings/MapProviders.vue` | App 里填 key 的那一页 |
| `src/tc/plugin/registry.py` | 供应商清单 + 保管库里的 key（`map:<厂商>:<槽位>`） |
