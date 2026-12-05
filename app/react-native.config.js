/**
 * 资源与打包配置。
 *
 * **字体**：原型用手写体（Caveat + Ma Shan Zheng），
 * 这里把它们打进 APK（RN 的字体走 assets/fonts/，
 * 字体名 = 文件名去掉扩展名）。
 */
module.exports = {
  project: {
    android: {},
  },
  assets: ["./src/assets/fonts"],
};
