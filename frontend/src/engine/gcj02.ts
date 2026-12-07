/**
 * WGS84 -> GCJ02 坐标转换。
 *
 * ## 为什么需要
 *
 * 浏览器的 `navigator.geolocation` 给的是 **WGS84**（GPS 原始坐标）。
 * 高德底图用的是 **GCJ02**（国测局加密坐标）。
 *
 * 两者在中国境内差 **几百米**（北京约 555m，温州约 500m）。
 * 不转的话，「我在这儿」的标记会落在隔壁街上——
 * 而且这种偏差**不报错**，用户只会觉得「这 App 定位不准」。
 *
 * ## 为什么不用高德的插件
 *
 * 高德 JS API 2.0 有 `AMap.Plugins.Geolocation`（自带 convert:true），
 * 但在 Capacitor 的 WebView 里**用不了**：
 * 插件脚本从 `jsapi-service.amap.com` 下载，而那个 CDN
 * 只对 `https://webapi.amap.com` 的来源返回内容——
 * 我们的页面来源是 `https://localhost`，它**返回 0 字节的空脚本**，
 * 于是插件永远注册不上（真机上抓包确认过：200 + 空 body）。
 *
 * ## 为什么不用高德的 Web 服务转换
 *
 * `restapi.amap.com/v3/assistant/coordinate` 能转，但那样**原始坐标就出网了**——
 * 而这个产品的承诺是「原始坐标只留在这台设备上」。
 *
 * 所以：**在设备上算**。
 * 算法是公开发布的国测局 GCJ-02 加密算法（不是自己发明的），
 * 纯数学、无网络、无依赖。
 *
 * ## 参考
 *
 * 经典测试向量（WGS84 -> GCJ02）：
 *
 *     116.397428, 39.90923  ->  116.4036325538, 39.9101254757
 */

const PI = Math.PI;

/** 克拉索夫斯基椭球长半轴（米）。 */
const A = 6378245.0;

/** 偏心率平方。 */
const EE = 0.00669342162296594323;

/** 纬度偏移（粗算）。 */
function transformLat(x: number, y: number): number {
  let ret =
    -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * Math.sqrt(Math.abs(x));
  ret += ((20.0 * Math.sin(6.0 * x * PI) + 20.0 * Math.sin(2.0 * x * PI)) * 2.0) / 3.0;
  ret += ((20.0 * Math.sin(y * PI) + 40.0 * Math.sin((y / 3.0) * PI)) * 2.0) / 3.0;
  ret += ((160.0 * Math.sin((y / 12.0) * PI) + 320 * Math.sin((y * PI) / 30.0)) * 2.0) / 3.0;
  return ret;
}

/** 经度偏移（粗算）。 */
function transformLng(x: number, y: number): number {
  let ret =
    300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * Math.sqrt(Math.abs(x));
  ret += ((20.0 * Math.sin(6.0 * x * PI) + 20.0 * Math.sin(2.0 * x * PI)) * 2.0) / 3.0;
  ret += ((20.0 * Math.sin(x * PI) + 40.0 * Math.sin((x / 3.0) * PI)) * 2.0) / 3.0;
  ret += ((150.0 * Math.sin((x / 12.0) * PI) + 300.0 * Math.sin((x / 30.0) * PI)) * 2.0) / 3.0;
  return ret;
}

export interface LngLat {
  lng: number;
  lat: number;
}

/**
 * WGS84 -> GCJ02。
 *
 * 中国境外**不转换**（那套加密只在中国境内有意义）。
 */
export function wgs84ToGcj02(lng: number, lat: number): LngLat {
  // 国界框：境外原样返回。
  if (lng < 72.004 || lng > 137.8347) return { lng, lat };
  if (lat < 0.8293 || lat > 55.8271) return { lng, lat };

  let dLat = transformLat(lng - 105.0, lat - 35.0);
  let dLng = transformLng(lng - 105.0, lat - 35.0);

  const radLat = (lat / 180.0) * PI;
  let magic = Math.sin(radLat);
  magic = 1 - EE * magic * magic;
  const sqrtMagic = Math.sqrt(magic);

  dLat = (dLat * 180.0) / (((A * (1 - EE)) / (magic * sqrtMagic)) * PI);
  dLng = (dLng * 180.0) / ((A / sqrtMagic) * Math.cos(radLat) * PI);

  return { lng: lng + dLng, lat: lat + dLat };
}
