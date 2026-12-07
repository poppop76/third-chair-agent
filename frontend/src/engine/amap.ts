import { wgs84ToGcj02 } from "./gcj02";

/**
 * 高德地图 JS API（浏览器端）。
 *
 * ## 为什么是「运行时加载」而不是把 JS 打进包
 *
 * 高德按 key 定制的那个 JS 文件里，**key 是硬编码在文件尾部的调用参数里**：
 *
 *     })(["<你的key>", [地图边界], "https://webapi.amap.com", 1, "2.3.5.6", ...])
 *
 * 打进包里就等于把 key 焊死，换 key 要重新下载整个文件。
 * 所以走官方推荐的动态 script 注入，key 从构建配置里读。
 *
 * ## key 从哪来
 *
 * `VITE_AMAP_JS_KEY`（`.env.local`，gitignore）。
 * 仓库里只留 `.env.example`（空占位）。
 *
 * ## 加载失败怎么办
 *
 * 上层（地图页）要能降级——没 key、没网络、key 失效的时候，
 * 退回纸片拼贴的示意地图，不能白屏。
 */

/** 构建时注入的 JS API key。 */
export function amapKey(): string {
  return (import.meta.env.VITE_AMAP_JS_KEY as string | undefined) ?? "";
}

/**
 * 安全密钥（securityJsCode）。
 *
 * ## 什么时候必须配
 *
 * 2021 年后申请的「Web服务(JS)」key **要配**，否则请求会被拒
 * （报 `INVALID_USER_SCODE` 之类）。
 *
 * ## 什么时候配了也没用
 *
 * **必须在加载 JS 之前设好。**
 * 高德在脚本执行的那一刻就把配置读走了——
 * 之后再设 `_AMapSecurityConfig` 没有任何效果，而且**不报错**，
 * 只是所有请求静默失败。这个坑很难查。
 */
export function amapSecurityCode(): string {
  return (import.meta.env.VITE_AMAP_SECURITY_CODE as string | undefined) ?? "";
}

type AMapNS = {
  version?: string;
  Map?: new (container: string | HTMLElement, opts: Record<string, unknown>) => AMapInstance;
  [k: string]: unknown;
};

/** 定位结果。坐标已经是 **GCJ02**（跟高德底图一套）。 */
export interface Located {
  lng: number;
  lat: number;
  /** 精度（米）。 */
  accuracy: number;
}

export interface AMapInstance {
  getContainer(): HTMLElement;
  /**
   * 经纬度 -> 容器内的像素坐标。贴纸要靠它落在地图上。
   *
   * 方法名是 **`lngLatToContainer`**——高德 2.0 里**没有**
   * `convertToContainerPixel`（那是老版/别的地图库的叫法）。
   * 同义别名还有 `lnglatToContainer` / `coordToContainer`。
   *
   * 参数可以是 `[lng, lat]` 数组，也可以是 `new AMap.LngLat(lng, lat)`。
   */
  lngLatToContainer(lnglat: [number, number]): { x: number; y: number };
  setFitView(overlays?: unknown[]): void;
  /** 把地图中心挪到某个点。 */
  setCenter?(center: [number, number]): void;
  /** 改缩放级别。 */
  setZoom?(zoom: number): void;
  destroy(): void;
  on?(event: string, cb: (e: unknown) => void): void;
  off?(event: string, cb: (e: unknown) => void): void;
}

let loading: Promise<AMapNS> | null = null;

/**
 * 加载高德 JS API。
 *
 * 同一个页面可能多处要用，所以**只加载一次**。
 */
export function loadAmap(): Promise<AMapNS> {
  if (loading) return loading;
  const key = amapKey();
  if (!key) {
    return Promise.reject(new Error("没配高德 JS API 的 key（VITE_AMAP_JS_KEY）"));
  }
  loading = new Promise<AMapNS>((resolve, reject) => {
    const w = window as unknown as {
      AMap?: AMapNS;
      _AMapSecurityConfig?: { securityJsCode: string };
    };
    if (w.AMap) {
      resolve(w.AMap);
      return;
    }

    // **先设安全密钥，再加载 JS。** 顺序反了不报错，只是全部请求静默失败。
    const code = amapSecurityCode();
    if (code) {
      w._AMapSecurityConfig = { securityJsCode: code };
    }

    const s = document.createElement("script");
    s.src = `https://webapi.amap.com/maps?v=2.0&key=${encodeURIComponent(key)}`;
    s.async = true;
    s.onload = () => {
      if (w.AMap) resolve(w.AMap);
      else reject(new Error("高德 JS 加载了，但没有 AMap 全局对象"));
    };
    s.onerror = () => reject(new Error("高德 JS 加载失败（没网或 key 无效）"));
    document.head.appendChild(s);
  });
  return loading;
}

/**
 * 问一次「我在哪」。
 *
 * 返回的坐标是 **GCJ02**（跟高德底图同一套坐标系），可以直接往地图上钉。
 *
 * ## 两步
 *
 * 1. `navigator.geolocation` 给的是 **WGS84**（GPS 原始坐标）。
 * 2. 本地转成 **GCJ02**（国测局加密坐标）——高德底图用的是这个。
 *
 * 不转的话会偏出去**几百米**（北京约 555m，宁波约 455m），
 * 而且**不报错**——用户只会觉得「这 App 定位不准」。
 */
export async function amapLocate(timeoutMs = 12000): Promise<Located> {
  const raw = await browserGeolocation(timeoutMs);
  const gcj = wgs84ToGcj02(raw.lng, raw.lat);
  return { lng: gcj.lng, lat: gcj.lat, accuracy: raw.accuracy };
}

/**
 * 浏览器定位。
 *
 * 失败时抛的错带原因：
 *   - 没权限（code 1）
 *   - 定位超时（code 3）
 *   - 定位服务关着（code 2）
 */
function browserGeolocation(timeoutMs: number): Promise<Located> {
  return new Promise((resolve, reject) => {
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      reject(new Error("这台设备不支持网页定位"));
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        resolve({
          lng: pos.coords.longitude,
          lat: pos.coords.latitude,
          accuracy: pos.coords.accuracy ?? 0,
        });
      },
      (err) => {
        const why =
          err.code === 1
            ? "定位权限被拒绝了"
            : err.code === 2
              ? "定位服务不可用（系统里把定位开关关了？）"
              : err.code === 3
                ? "定位超时（信号不好，或室内？）"
                : err.message || "定位失败";
        reject(new Error(why));
      },
      {
        // 足迹地图要的是「他在哪」，不是「附近」-> 高精度。
        enableHighAccuracy: true,
        timeout: timeoutMs,
        // 缓存位置会给出过时结果，定位就要最新的。
        maximumAge: 0,
      },
    );
  });
}
