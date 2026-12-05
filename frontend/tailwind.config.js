/**
 * Tailwind 配置。
 *
 * **色板和字体族是从原型原样搬过来的**，不是重新设计的。
 *
 * 原型用的是 Tailwind Play CDN v3（`cdn.tailwindcss.com`），
 * 这里装的是同版本的 tailwindcss@3 —— 目的是让所有 utility class
 * 的默认值（圆角、阴影、间距刻度）和原型完全一致，
 * 这样复制原型 HTML 过来就是 1:1，不用逐个调。
 */

/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{vue,ts}"],
  theme: {
    extend: {
      colors: {
        "kraft-paper": "#D9C9A8",
        "cream-card": "#F5EFE0",
        "ink-charcoal": "#3A3A3A",
        "pencil-gray": "#4A4A4A",
        "card-pink": "#F8C8DC",
        "card-blue": "#C8D8F0",
        "card-yellow": "#F8E8C0",
        "card-coral": "#FF9A6C",
        "card-rose": "#FF7EB6",
      },
      fontFamily: {
        hand: ['"Caveat"', '"Ma Shan Zheng"', "cursive"],
        clean: [
          '"Inter"',
          '"Noto Sans SC"',
          // Android 自带的是 Noto Sans CJK SC，iOS 是 PingFang SC
          '"Noto Sans CJK SC"',
          '"Source Han Sans SC"',
          '"PingFang SC"',
          '"Microsoft YaHei"',
          "system-ui",
          "sans-serif",
        ],
      },
    },
  },
  plugins: [],
};
