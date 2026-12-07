import type { CapacitorConfig } from "@capacitor/cli";

/**
 * Capacitor 配置：把 Web 产物塞进原生壳。
 *
 * appId 沿用 RN 时期的 `com.thirdchair`——地图 Key 是跟包名+SHA1 绑定的，
 * 换包名的话高德/百度/腾讯那边都要重新申请。
 */
const config: CapacitorConfig = {
  appId: "com.thirdchair",
  appName: "第三把椅子",
  webDir: "dist",
  android: {
    // 允许 WebView 访问本机的设备域（Chaquopy 起的 Python 引擎在 127.0.0.1 上）
    allowMixedContent: true,
    captureInput: true,
    webContentsDebuggingEnabled: true,
    // 声明要用到的权限别名，和 TCPermissionsPlugin 里的 @Permission 对应。
    // Capacitor 的 checkPermissions 靠这个清单。
    permissions: ["camera", "notifications", "location"],
    /**
     * **关掉** Capacitor 的自动边距。
     *
     * 它做的事是给 WebView 加 margin——内容是让开了，
     * 但背景不铺满，状态栏那块会露出窗口底色。
     * 这个 App 的视觉是**一整张牛皮纸**，不能被切成两截。
     *
     * 我们反过来：内容铺满，JS 按内边距让开（见 TCInsetsPlugin）。
     */
    adjustMarginsForEdgeToEdge: "disable",
  },
  plugins: {
    SplashScreen: {
      launchShowDuration: 1200,
      backgroundColor: "#D9C9A8",
      showSpinner: false,
    },
  },
};

export default config;
