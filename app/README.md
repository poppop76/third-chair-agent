# 第三把椅子 · Android App（React Native）—— **已废弃**

> **这个工程不再维护了。** 前端已经改成 Vue 3 + Vite + Capacitor，
> 见 [`../frontend/`](../frontend/README.md)。
>
> 原型是 HTML/CSS，而 RN 的渲染模型（Yoga）表达不了原型里那些东西——
> 四角不等圆角、clip-path、radial-gradient、68 处 CSS 动画。
> 换成 Web 技术栈后原型的 CSS 可以原样搬，保真度是天然的。
>
> 这个目录留着做**参考和退路**（RN 那套也能出 APK），
> 等 Vue 这边 7 屏迁完、Capacitor 链路验证通过之后删掉。

原生外壳 + 设备域（Chaquopy 里的 Python 引擎）。

**UI 照原型**（`docs/prototype/` 的 7 屏），**功能按项目改**——
原型是演示，代码是实现。

---

## 现在是什么状态

| 部分 | 状态 |
|---|---|
| 7 个界面的 UI（照原型） | ✅ 已实现 |
| 设计令牌（颜色 / 字体 / 阴影 / 动效） | ✅ `src/theme.ts` |
| 手写字体（Caveat + Ma Shan Zheng） | ✅ 已打包进 APK |
| 设备域客户端（HTTP 到 127.0.0.1） | ✅ `src/engine/client.ts`（拿不到原生配置时退到演示数据） |
| 定位 / 通知原生模块 | ⏳ 在 `android/thirdchair-location`、`android/thirdchair-notify`（**未编译过**） |
| Chaquopy（Python 引擎进 APK） | ⏳ 未接 |
| 登录 / 配对 / 地图真数据 | ⏳ 界面在，数据是演示的 |

---

## 编译

### ⚠️ 仓库路径有中文 —— Android 构建要绕一下

AGP 自己会拦（`Your project path contains non-ASCII characters`），
而且 **RN 的 autolinking 会把路径写成乱码**（Windows 的编码问题），
构建会卡在 `generateAutolinkingPackageList`。

`android.overridePathCheck=true` 只能解决前一个，后一个解决不了。

**解法：用一个纯 ASCII 路径的目录联接来构建**（文件还在仓库里）：

```powershell
cmd /c "mklink /J E:\tc-app E:\PersonalProgram\第三把椅子\app"
cd E:\tc-app\android
.\gradlew.bat assembleDebug
```

APK 在 `app\android\app\build\outputs\apk\debug\app-debug.apk`。

### 环境

| 需要 | 版本 | 本机位置 |
|---|---|---|
| JDK | 17 | `E:\JDK17` |
| Node | ≥ 20 | `E:\nvm\nvm\v24.21.0` |
| Android SDK | platform 36 + build-tools 36 | `E:\Android\Sdk` |
| Gradle | 8.14.3（wrapper 自动下） | — |

### 三个「这台机器上踩过的坑」

1. **JDK 17 不认 `services.gradle.org` 的证书**（它用的是 2025 年的新中间证书）。
   所以 `gradle-wrapper.properties` 指向了腾讯镜像。
   在证书正常的网络里可以改回官方地址。
2. **仓库路径有中文** → 用目录联接（见上）。
3. **Gradle 的 Maven 源换成了阿里云镜像**（`settings.gradle` / `build.gradle`），
   国内拉依赖快很多；换网络环境时可以删掉那几行。

---

## 字体为什么要放两份

RN 的字体是**直接从 `android/app/src/main/assets/fonts/` 读**的，
字体名 = 文件名去掉扩展名（`caveat.ttf` -> `caveat`）。

`react-native.config.js` 里的 `assets` 配置在新版 RN 已经不负责字体链接了，
所以字体需要**手动放进 assets/fonts**（两份相同的文件）。

## 目录

```
app/
  App.tsx                 导航（极简状态机）+ 四个 tab
  src/
    theme.ts              设计令牌（全部来自原型）
    ui/index.tsx          纸片 / 胶带 / 按钮 / 贴纸 / 打字指示器 / 底部导航
    engine/
      types.ts            设备域契约的 TS 形状（手写，与 schema 对齐）
      client.ts           HTTP 客户端
      mock.ts             演示数据（引擎没起来时用）
    screens/              7 个界面
  src/assets/fonts/       Caveat + Ma Shan Zheng（原始位）
  android/app/src/main/assets/fonts/   同两个字体（**这里才会进包**）
  android/                Gradle 工程
```

---

## 为什么要自己写导航

页面层级很浅（介绍 → 登录 → 配对 → 四个 tab），
而 react-navigation 是**原生依赖**（要 screens / safe-area-context），
每加一个原生依赖就多一份编译风险，也大几 MB。
浅层导航自己写更省事，APK 也小一截。
