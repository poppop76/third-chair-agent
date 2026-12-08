import { wgs84ToGcj02 } from "./gcj02";
import { engineConfig } from "./native";
import { shortenPlace } from "./place";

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
 * 所以走官方推荐的动态 script 注入，key 从**运行时**读。
 *
 * ## key 从哪来（两个来源，先到先得）
 *
 * 1. **用户在 App 里填的**（`/v1/map-keys`，设备域的保管库）
 *    —— 这是开源项目该有的样子：每个用户用自己的 key。
 * 2. **构建时注入的**（`VITE_AMAP_JS_KEY`，只在开发机上有）
 *    —— 开发时图省事用的；正式发布不该指望它。
 *
 * 为什么运行时读得到：地图 key **本来就要**拼在脚本 URL 上
 * （JS API 的 key 是 URL 参数），所以回显给本机 App 不构成新的泄露——
 * 真正的边界是高德那套：key 绑包名 + 签名 SHA1，或者 IP 白名单。
 *
 * ## 加载失败怎么办
 *
 * 上层（地图页）要能降级——没 key、没网络、key 失效的时候，
 * 退回纸片拼贴的示意地图，不能白屏。
 */

/** 运行时拿到的地图 key（缓存，避免每次都问一遍引擎）。 */
let runtimeKeys: { js: string; js_security: string; web: string } | null = null;
let runtimeKeysPromise: Promise<{
  js: string;
  js_security: string;
  web: string;
}> | null = null;

/**
 * 问设备域要地图 key。
 *
 * 设备域没起来 / 没配 key / 不在原生里 —— 都返回空串，
 * 上层据此回落到构建时注入的那把。
 */
async function fetchRuntimeKeys(): Promise<{
  js: string;
  js_security: string;
  web: string;
}> {
  if (runtimeKeys) return runtimeKeys;
  if (runtimeKeysPromise) return runtimeKeysPromise;
  runtimeKeysPromise = (async () => {
    const empty = { js: "", js_security: "", web: "" };
    try {
      const cfg = await engineConfig();
      if (!cfg) return empty;
      const res = await fetch(`${cfg.baseUrl}/v1/map-keys`, {
        headers: { authorization: `Bearer ${cfg.token}` },
      });
      if (!res.ok) return empty;
      const data = (await res.json()) as Record<string, Record<string, string>>;
      const amap = data["amap"] ?? {};
      runtimeKeys = {
        js: amap["js"] ?? "",
        js_security: amap["js_security"] ?? "",
        web: amap["web"] ?? "",
      };
      return runtimeKeys;
    } catch {
      return empty;
    } finally {
      runtimeKeysPromise = null;
    }
  })();
  return runtimeKeysPromise;
}

/** 忘掉缓存的 key（用户在设置页改了 key 之后要调）。 */
export function resetAmapKeys(): void {
  runtimeKeys = null;
  runtimeKeysPromise = null;
}

/** Web 端(JS API) 的 key。 */
export async function amapKey(): Promise<string> {
  const rt = await fetchRuntimeKeys();
  if (rt.js) return rt.js;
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
export async function amapSecurityCode(): Promise<string> {
  const rt = await fetchRuntimeKeys();
  if (rt.js_security) return rt.js_security;
  return (import.meta.env.VITE_AMAP_SECURITY_CODE as string | undefined) ?? "";
}

/** Web 服务的 key（算路、逆地理编码、POI 搜索）。 */
export async function amapWebKey(): Promise<string> {
  const rt = await fetchRuntimeKeys();
  if (rt.web) return rt.web;
  return (import.meta.env.VITE_AMAP_ROUTE_KEY as string | undefined) ?? "";
}

/**
 * 高德 JS API 的**命名空间**（`window.AMap`）。
 *
 * ## 为什么必须单独拎出来
 *
 * `AMap.Polyline` / `AMap.CircleMarker` 这些**图形类挂在命名空间上**，
 * **不在** `AMap.Map` 的**实例**上。
 *
 * 之前把两者混为一谈，代码写成 `map.Polyline` / `map.CircleMarker`——
 * 运行时全是 `undefined`，后果是：
 *   - 画出来的折线**根本没挂到地图上**（高德 2.0 里不报错，静默失败）；
 *   - 原始采集点一个都画不出来。
 *
 * 教训：高德 2.0 里，**实例**只负责「操作」，
 * **类**要从命名空间拿。
 */
export type AMapNS = {
  version?: string;
  Map?: new (
    container: string | HTMLElement,
    opts: Record<string, unknown>,
  ) => AMapInstance;
  /** 折线。**核心类**，不受插件 CDN 的影响。 */
  Polyline?: new (opts: Record<string, unknown>) => AMapPolyline;
  /** 小圆点。**核心类**。用来画原始采集点 / 停留点。 */
  CircleMarker?: new (opts: Record<string, unknown>) => AMapPolyline;
  /** 大一点的点（可以带描边）。**核心类**。 */
  Marker?: new (opts: Record<string, unknown>) => AMapPolyline;
  [k: string]: unknown;
};

/** 定位结果。坐标已经是 **GCJ02**（跟高德底图一套）。 */
export interface Located {
  lng: number;
  lat: number;
  /** 精度（米）。 */
  accuracy: number;
}

/** 折线。核心类（不是插件），所以在 WebView 里也能用。 */
export interface AMapPolyline {
  setPath?(path: unknown[]): void;
  setOptions?(opts: Record<string, unknown>): void;
  /**
   * 挂到地图上。
   *
   * **必须有这一步**——高德 2.0 里 `new AMap.Polyline({...})`
   * 只是造了个对象，不调 `setMap(map)` 它不会出现在地图上。
   * （调 `map.add(overlay)` 也行，两者等价。）
   */
  setMap?(map: unknown): void;
  destroy?(): void;
  on?(event: string, cb: (e: unknown) => void): void;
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
  /**
   * 容器像素 -> 经纬度（`lngLatToContainer` 的反过来）。
   *
   * 要它是因为「点线」这件事得**自己**算：
   * 高德的覆盖物会吃掉鼠标事件，地图自己的 click 也不一定派发。
   */
  containerToLngLat?(pixel: [number, number]): { lng: number; lat: number };
  setFitView(overlays?: unknown[]): void;
  /** 把地图中心挪到某个点。 */
  setCenter?(center: [number, number]): void;
  /** 改缩放级别。 */
  setZoom?(zoom: number): void;
  destroy(): void;
  on?(event: string, cb: (e: unknown) => void): void;
  off?(event: string, cb: (e: unknown) => void): void;
  /**
   * **这里没有** `Polyline` / `CircleMarker`。
   *
   * 它们挂在**命名空间**上（`AMap.Polyline`），不在地图实例上。
   * 写在实例上会拿到 `undefined`，然后画什么都不出来——而且**不报错**。
   * 需要图形类请走 `loadAmap()` 返回的那个命名空间对象。
   */
}

let loading: Promise<AMapNS> | null = null;

/**
 * 加载高德 JS API。
 *
 * 同一个页面可能多处要用，所以**只加载一次**。
 */
export function loadAmap(): Promise<AMapNS> {
  if (loading) return loading;
  loading = (async () => {
    const key = await amapKey();
    if (!key) {
      throw new Error("没配高德 JS API 的 key（去「我的 → 地图与定位」填一下）");
    }
    const w = window as unknown as {
      AMap?: AMapNS;
      _AMapSecurityConfig?: { securityJsCode: string };
    };
    if (w.AMap) {
      return w.AMap;
    }

    // **先设安全密钥，再加载 JS。** 顺序反了不报错，只是全部请求静默失败。
    const code = await amapSecurityCode();
    if (code) {
      w._AMapSecurityConfig = { securityJsCode: code };
    }

    return new Promise<AMapNS>((resolve, reject) => {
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
  })();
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

// --------------------------------------------------------------------------
// Web 服务：算路、逆地理编码、POI 搜索
// --------------------------------------------------------------------------

/** 高德 Web 服务的统一入口。所有请求都带 key。 */
async function amapWeb(
  path: string,
  params: Record<string, string>,
): Promise<any | null> {
  const key = await amapWebKey();
  if (!key) return null;
  const q = new URLSearchParams({ ...params, key });
  try {
    const res = await fetch(`https://restapi.amap.com${path}?${q.toString()}`);
    const data = (await res.json()) as any;
    if (String(data?.status) !== "1") return null;
    return data;
  } catch {
    return null;
  }
}

/**
 * 逆地理编码：坐标 -> 门牌地址。
 *
 * 用途：把「我在哪」变成「我在 XX 路 XX 号」——
 * 用户看得懂，模型也读得懂（不用去猜坐标）。
 */
export async function amapRegeo(lng: number, lat: number): Promise<string> {
  const data = await amapWeb("/v3/geocode/regeo", {
    location: `${lng},${lat}`,
    extensions: "base",
  });
  const comp = data?.regeocode?.addressComponent;
  const poi = data?.regeocode?.formatted_address ?? "";
  const parts: string[] = [];
  if (poi) parts.push(String(poi));
  if (!poi && comp) {
    const seg = [comp.province, comp.city, comp.district, comp.township].filter(
      Boolean,
    );
    if (seg.length) parts.push(seg.join(""));
  }
  return shortenPlace(parts.join(" "));
}

/** 一个 POI。 */
export interface Poi {
  id: string;
  name: string;
  address: string;
  lng: number;
  lat: number;
  type: string;
}

/**
 * POI 搜索（周边）。
 *
 * 用途：约会的地点（「找个附近的咖啡馆」）、
 * 以及把「他说去 XX」变成地图上的一个点。
 */
export async function amapPoiSearch(
  keyword: string,
  near: { lng: number; lat: number },
  radius = 3000,
): Promise<Poi[]> {
  const data = await amapWeb("/v3/place/around", {
    keywords: keyword,
    location: `${near.lng},${near.lat}`,
    radius: String(radius),
    sortrule: "distance",
    extensions: "base",
  });
  const list = data?.pois;
  if (!Array.isArray(list)) return [];
  return list.slice(0, 20).map((p: any) => {
    // **location 是个字符串**「lng,lat」，不是对象。
    // 老版本接口给的是对象 {lng, lat}，两种都认——
    // 只认对象的话，坐标全是 0，算路必然失败（而且不报错）。
    const loc = p.location;
    let lng = 0;
    let lat = 0;
    if (typeof loc === "string") {
      const parts = loc.split(",").map(Number);
      lng = parts[0] ?? 0;
      lat = parts[1] ?? 0;
    } else if (loc && typeof loc === "object") {
      lng = Number(loc.lng ?? 0);
      lat = Number(loc.lat ?? 0);
    }
    return {
      id: String(p.id ?? ""),
      name: String(p.name ?? ""),
      address: String(p.address ?? ""),
      lng,
      lat,
      type: String(p.type ?? ""),
    };
  });
}
