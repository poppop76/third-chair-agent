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

## 目录

```
frontend/
  index.html
  vite.config.ts
  tailwind.config.js      # 原型的色板与字体族
  postcss.config.js
  tools/shot.mjs          # CDP 精确视口截图（见下）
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

## 下一步

1. 接 Capacitor：生成 Android 工程，把已有的 Kotlin 模块（定位前台服务、系统通知）
   包成 Capacitor Plugin
2. 接 Chaquopy：让设备域（Python 引擎）真跑起来，`/v1/chat` 通
3. 迁其余 6 屏：产品介绍 / 登录注册 / 双人配对 / 足迹地图 / 记忆手账 / 我的
4. 地图页接高德 / 百度 / 腾讯的 **Web JS API**（坐标本来就是 GCJ-02，和端侧采集对齐）
