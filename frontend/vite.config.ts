import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import path from "node:path";

/**
 * 前端构建配置。
 *
 * 目标：
 *   - 开发：vite dev server（浏览器里看，改代码热更新）
 *   - 生产：产出纯静态资源，交给 Capacitor 塞进 APK
 *
 * 相对路径（base: "./"）是必须的——
 * Capacitor 的 WebView 从 file:// 或者本地 http server 加载资源，
 * 绝对路径会找不到 bundle。
 */
export default defineConfig({
  base: "./",
  plugins: [vue()],
  resolve: {
    alias: { "@": path.resolve(__dirname, "src") },
  },
  server: {
    port: 5180,
    host: "127.0.0.1",
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    target: "es2020",
    sourcemap: false,
  },
});
