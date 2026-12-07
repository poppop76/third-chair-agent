# 第三把椅子 · 前端（Vue 3 + Vite + Capacitor）

这是 App 的界面层。打包后进 APK（Capacitor），最终装在手机上。

## 为什么从 React Native 换成 Vue

不是因为 Vue 比 React 好，是因为**原型是 HTML/CSS**。

原型的视觉识别度全在几个 React Native 表达不了的东西上（统计见 `docs/` 里的原型分析）：

| 原型用的技法 | 次数 | RN 能不能做 |
| --- | --- | --- |
| 四角不等圆角 `3px 10px 4px 8px` | 24 处 | 不能（Yoga 只支持统一圆角） |
| `clip-path: polygon(...)` | 3 处 | 不能 |
| `radial-gradient` | 7 处 | 不能（只有 linear-gradient） |
| CSS 动画 / 过渡 | 68 处 | 要用 Animated 逐条重写 |
| `transform: rotate / skew` | 98 处 | 能做，但每个元素得包一层 View |

改成 Web 技术栈之后，原型的 CSS 可以**原样搬**，保真度是天然的。

## 技术栈

- **Vue 3 + TypeScript + Vite 6**
- **Tailwind CSS v3** —— 原型用的是 Tailwind Play CDN v3，装同版本 v3 是为了让
  所有 utility class 的默认值（圆角、阴影、间距刻度）和原型完全一致，复制过来就是 1:1
- **Capacitor** —— 打包成 Android/iOS 原生壳（下一阶段接）
- 零 UI 组件库：所有纸片、胶带、撕纸边都是手写 CSS（`src/styles/main.css`）

## 跑起来

```bash
cd frontend
npm install
npm run dev          # http://127.0.0.1:5180
npm run typecheck    # vue-tsc
npm run build        # 产出 dist/（纯静态）
```

Node 要 20+（本机用 `E:\nvm\nvm\v24.21.0\node.exe`）。

## 打包成 APK（Capacitor）

```bash
cd frontend
npm run build                 # 产出 dist/
npx cap sync android          # 把 dist/ 拷进原生工程
cd android
./gradlew assembleDebug       # 产物：android/app/build/outputs/apk/debug/app-debug.apk
```

### 本机环境（不写进仓库的）

| 东西 | 位置 | 为什么 |
|---|---|---|
| JDK 21 | `E:\JDK21\jdk-21.0.2` | Capacitor 7 要 Java 21；本机原来只有 JDK 17 |
| Android SDK | `E:\Android\Sdk` | 写在 `android/local.properties`（已 gitignore） |
| 构建用 Python | `C:/Users/36056/AppData/Local/Programs/Python/Python312/python.exe` | Chaquopy 要**同版本**的 Python 跑 pip；写在 `android/local.properties` |
| 构建产物目录 | `E:/tc-build` | **ASCII 路径**。Chaquopy 的 pip 阶段要在 build/python 下搬大量小文件，而 Python 解析路径用的是**真实路径**（含中文），搬移会偶发 WinError 5 |
| Gradle 发行版 | 8.14.3 | 腾讯云镜像；本机 JDK 不认 services.gradle.org 的证书 |
| **ASCII 目录联接** | `E:\tc-repo` → **仓库根** | **AGP 拒绝非 ASCII 路径** |

### ASCII 联接：为什么指向「仓库根」而不是本目录

AGP 硬性拒绝非 ASCII 的工程路径，所以构建得走 ASCII 路径。
但 Python 源码在仓库根的 `src/tc`，不在 `frontend/` 里——
如果联接指向 `frontend`，`<工程目录>/../../` 就不是仓库根了，
Python 源码找不到。

所以联接指向**仓库根**：

```powershell
cmd /c 'mklink /J E:\tc-repo "E:\PersonalProgram\第三把椅子"'
```

联接建一次就够（仓库路径变了再重建）。

构建时：

```powershell
$env:JAVA_HOME = "E:\JDK21\jdk-21.0.2"
$env:ANDROID_HOME = "E:\Android\Sdk"
cd E:\tc-repo\frontend\android
.\gradlew.bat assembleDebug
```

### 设备域（Python 引擎）怎么进 APK

**Chaquopy 17.2**——把 CPython 3.12 和引擎一起塞进 APK：

| | |
|---|---|
| Python 源码 | 仓库根的 `src/tc`（`chaquopy.sourceSets` 指过去，不复制） |
| 第三方依赖 | 只有 numpy（`chaquopy.defaultConfig.pip`） |
| ABI | `arm64-v8a` + `x86_64`。Python 3.12+ 只支持 64 位 |
| 启动 | `ThirdChairApplication.onCreate()` 里起后台线程 → `Python.start()` → 起设备域 HTTP 服务 → 把地址写进 SharedPreferences |

原生侧起服务 → 前端通过 `TCEngine` 插件问出地址 → 直连 `127.0.0.1`。

产物大小：debug **67MB** / release **66MB**
（含 Python 运行时、numpy、两个 ABI、未混淆）。

产物在 `E:\tc-build\app\outputs\apk\`，不在工程目录里——
见上面「构建产物目录」那一条。

### 上架前要瘦身的

| | 现在 | 上架前 | 省 |
|---|---|---|---|
| ABI | arm64-v8a + x86_64 | 只留 arm64-v8a | ~30MB |
| 字体 | mashanzheng.ttf 5.8MB | 转 woff2 | ~3MB |
| 混淆 | 关 | 开 | 一点 |

### 开发通道：浏览器里直连设备域

真机上的设备域地址是原生侧给的（`TCEngine` 插件）。
但在电脑上开发时没有原生层——这时可以从 URL 参数指定：

```
http://127.0.0.1:5180/?engine=http://127.0.0.1:52200&token=devtoken
```

设备域在电脑上这样起：

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m tc.plugin.http_api --root . --token devtoken --mock
```

这样不用手机就能把「前端 -> HTTP -> Python 引擎 -> 卡片 -> 确认」
整条链路验一遍——接真机之前就该发现契约上的问题，
而不是等到装机之后才发现。

### 原生模块

两个 Kotlin 模块在 `android/` 下，跟 App 一起编：

- `thirdchair-notify` —— 手机系统提示（卡片落盘成通知，通知上直接回执）
- `thirdchair-location` —— 定位核心（坐标归一、省电感知、权限、前台服务）

三家的具体实现在 `thirdchair-location-providers`，**默认不参与编译**
（它们的 SDK 是闭源 AAR，必须手动下载）。详见
[`android/thirdchair-location-providers/README.md`](android/thirdchair-location-providers/README.md)。

原生能力怎么暴露给 Vue：三个 Capacitor 插件
（`android/app/src/main/java/com/thirdchair/plugins/`）：

| 插件 | 干什么 |
|---|---|
| `TCEngine` | 设备域（Python 引擎）的地址与令牌。引擎由 Chaquopy 拉起，端口随机、令牌每次重生成，所以只能问原生要 |
| `TCNotify` | 把待确认的卡片变成手机系统提示。**只在应用不在前台时发**——在前台时卡片就在界面上看得见，再发一条纯粹是噪音 |
| `TCPermissions` | 权限弹窗：相机 / 通知 / 定位。后台定位在 Android 11+ 不给弹窗，只能跳设置页，所以是独立的一条流程 |

前端封装在 [`src/engine/native.ts`](src/engine/native.ts)。

## 目录

```
frontend/
  index.html
  vite.config.ts
  tailwind.config.js      # 原型的色板与字体族
  postcss.config.js
  capacitor.config.ts     # appId / webDir / 权限别名
  tools/shot.mjs          # CDP 精确视口截图（见下）
  android/                # Capacitor 的 Android 工程
    app/                  # App 模块 + 三个 Capacitor 插件（Java）
    thirdchair-notify/    # Kotlin：手机系统提示
    thirdchair-location/  # Kotlin：定位核心
    thirdchair-location-providers/  # Kotlin：三家的实现（默认不编译）
  src/
    main.ts
    App.vue               # 外壳：手机上全屏，桌面浏览器里居中
    styles/main.css       # Tailwind + 原型自定义类（纸片、胶带、撕纸边…）
    engine/
      types.ts            # 设备域契约（手写，对齐 docs/contract/）
      client.ts           # HTTP 客户端
      mock.ts             # 演示数据
    components/
      ScissorAvatar.vue   # 剪纸圆头像
      RelayCard.vue       # 「给 TA 捎一句话」卡片（可改文案）
      TracePanel.vue      # 完整调用链（含推理思维链）
      BottomNav.vue
      ToastHost.vue
    screens/
      ChatScreen.vue      # 对话页
```

## 截图工具

`tools/shot.mjs` 用 Chrome DevTools Protocol 设定**精确视口**再截图：

```bash
node tools/shot.mjs http://127.0.0.1:5180/ out.png 430 932 2
node tools/shot.mjs http://127.0.0.1:5180/ out.png 430 932 2 "document.querySelectorAll('button')[3].click()"
```

为什么不用 `chrome --headless --screenshot --window-size=430,900`：
Chrome 的**窗口**有最小宽度（Windows 上约 500px），`--window-size` 会被夹住，
页面拿到的是 512 而不是 430；而 App 是 `max-w-[430px] mx-auto` 居中的，
截图就会左右各露出一截，看起来像布局溢出。CDP 的 `Emulation.setDeviceMetricsOverride`
绕开窗口直接改视口，还能顺便把 deviceScaleFactor 调到 2 拿高清图。

## 与原型的关系

**视觉**：DOM 结构和 class 基本照抄原型 `04-chat.html`，包括歪斜角度、撕纸形状、胶带位置。

**功能**：按产品语义改了三处

1. 原型的「帮你递一句」是固定演示 → 这里接设备域返回的**真卡片**（`/v1/chat` 的 `cards`）
2. 卡片文案**可以改**，改完点「温柔递出」才执行
3. 每条 AI 回复下面加了三个操作：复制 / 重新生成 / 查看完整调用链

调用链面板展示每一轮的推理思维链、工具、token、耗时，外加上下文 token 与费用
（没配价格时显示「未配置价格」，不显示假的 $0.00）。

## 字体

| 字体 | 用途 | 来源 |
| --- | --- | --- |
| Caveat | 拉丁手写（数字、时间戳） | `src/assets/fonts/caveat.ttf` |
| Ma Shan Zheng | 中文手写 | `src/assets/fonts/mashanzheng.ttf` |
| Inter | 正文的拉丁部分 | `src/assets/fonts/inter.woff2` |
| 系统字体 | 正文的中文 | Android 自带 Noto Sans CJK |

原型的正文字体是 Google Fonts 的 Noto Sans SC（10MB），打进 APK 不划算，
Android 自带 Noto Sans CJK SC，视觉几乎一样。

**待办**：Ma Shan Zheng 的 ttf 有 5.8MB，转成 woff2 大约能压到 2.5MB。

## 界面（7 屏全迁完）

| 屏 | 文件 | 接了什么真数据 |
|---|---|---|
| 产品介绍 | `screens/IntroScreen.vue` | — |
| 登录注册 | `screens/LoginScreen.vue` | 账号域（云端） |
| 双人配对 | `screens/PairScreen.vue` | `/v1/relation/invite`（真出配对码） |
| 对话 | `screens/ChatScreen.vue` | `/v1/chat` + `/v1/confirm` + `/v1/trace` |
| 足迹地图 | `screens/MapScreen.vue` | `/v1/observation` |
| 记忆手账 | `screens/MemoryScreen.vue` | `/v1/cards` + `/v1/memory/list` + `DELETE /v1/memory/{hash}` |
| 我的手账 | `screens/MeScreen.vue` | `/v1/persona` + `/v1/map-provider` |

**导航**是自写的状态机（`App.vue`）：3 个流程屏（介绍 → 登录 → 配对）+ 4 个 Tab 屏。
不引 vue-router —— 7 个屏一个 ref 就够，少一个依赖。

**开发时**可以从 URL 参数直接进某一屏：
`?screen=map` / `?flow=login`。

## 下一步

1. 登录配对接真账号：账号域服务写好了（142 个测试），需要连 MySQL + 前端接 refresh 轮换
2. 地图页接高德 / 百度 / 腾讯的 **Web JS API**（坐标本来就是 GCJ-02，和端侧采集对齐）
3. 定位：用户把三家的 AAR 放进 `android/thirdchair-location-providers/libs/`，
   打开 `settings.gradle` 里那行 `include`，采集就能用
4. 扫码：装 `@capacitor/barcode-scanner`（相机权限已经接好了）
5. 上架前：换正式签名、只留 arm64（-30MB）、字体转 woff2（-3MB）、`minifyEnabled`、限流与监控
