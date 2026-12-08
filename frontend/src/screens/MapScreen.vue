<script setup lang="ts">
/**
 * 足迹地图页。
 *
 * ## 这一页现在显示什么
 *
 * 三样，全是**真实数据**：
 *
 *  1. **我在这儿** —— 一次性定位（网页定位 + 本地转 GCJ-02）。
 *  2. **今天走过的路** —— 设备域算出来的行程段，**点一段能看这段多长、多久**。
 *  3. **停留点** —— 150 米内待够 8 分钟才算一个。
 *
 * ## 为什么地图上的东西这么少
 *
 * 因为真的就这么少。写死的假地点会让用户以为「App 知道我没去过的地方」，
 * 那比空地图糟得多。
 *
 * ## 底图：真地图，失败就退回纸片拼贴
 *
 * 有高德 JS API 的 key 时，相框里是**真地图**；
 * 没 key / 没网 / key 失效时，退回纸片示意——**不能白屏**。
 *
 * ## 高德插件为什么用不了
 *
 * 高德 JS 的 `Driving` / `Walking` / `Transit` / `Geolocation` 都是**插件**，
 * 插件脚本从 `jsapi-service.amap.com` 下载。那个 CDN 只对
 * `https://webapi.amap.com` 的来源返回内容；Capacitor 的 WebView 来源是
 * `https://localhost` —— 它**返回 0 字节的空脚本**，插件永远注册不上
 * （真机抓包确认过）。
 *
 * 所以：算路 / 地理编码 / POI 搜索走**高德 Web 服务**（用户自己的 key），
 * 画线用 JS API 的 **Polyline**（核心类，不是插件，一直都在）。
 */
import { computed, onMounted, onUnmounted, ref } from "vue";
import { showToast } from "@/engine/toast";

import BottomNav from "@/components/BottomNav.vue";
import {
  amapLocate,
  amapPoiSearch,
  amapRegeo,
  amapWebKey,
  loadAmap,
  type AMapInstance,
  type AMapNS,
  type AMapPolyline,
  type Located,
  type Poi,
} from "@/engine/amap";
import { currentBinding } from "@/engine/binding";
import { fetchPeerPosition, uploadMyPosition } from "@/engine/live";
import { EngineClient } from "@/engine/client";
import {
  checkPermissions,
  engineConfig,
  locationStatus,
  openBackgroundLocationSettings,
  requestBackgroundLocation,
  requestIgnoreBatteryOptimizations,
  requestPermission,
  startBackgroundLocation,
  stopBackgroundLocation,
} from "@/engine/native";
import type { TrackStay, TrackTrip, TrackView } from "@/engine/types";
import { buildTrace, distanceM, toTuples, type LatLng } from "@/engine/trace";
import { canSnap, planViaRoute } from "@/engine/route";

const emit = defineEmits<{
  (e: "change", tab: "chat" | "map" | "memory" | "me"): void;
}>();

/** 地图上的一枚贴纸（这里只放停留点）。 */
type Pin = {
  key: string;
  /** 图钉上的小标签（「42 分钟」）。 */
  title: string;
  /** 详情卡的标题（不给就用 title）。 */
  detail?: string;
  note: string;
  lng: number;
  lat: number;
};

const FILTERS = ["全部", "停留", "行程"];

const filter = ref("全部");
const dateMode = ref(false);
const selected = ref<Pin | null>(null);

/** 有没有绑定对象。约会模式**必须**有对象才能开。 */
const hasPartner = ref(false);
/** 对方（TA）的当前位置。约会模式才有。 */
const peerPos = ref<{ lng: number; lat: number; stale?: boolean } | null>(null);
/** 对方在不在（过期了也算在，只是位置是旧的）。 */
const peerName = ref("");

// ---- 定位 ----

/**
 * 定位权限的现状。
 *
 * - unknown  还没查
 * - granted  有
 * - denied   用户拒绝过
 * - prompt   可以弹窗申请
 */
const locPerm = ref<"unknown" | "granted" | "denied" | "prompt">("unknown");
/** 后台定位（Android 11+ 要单独开「始终允许」）。 */
const backgroundLocation = ref(false);
/** 通知权限（Android 13+ 前台服务的常驻通知靠它）。 */
const notificationAllowed = ref(false);
/** 采集服务是不是在跑。 */
const serviceRunning = ref(false);
/** 我现在在哪。坐标是 GCJ02（跟底图一套）。 */
const myPos = ref<Located | null>(null);
/** 正在定位。 */
const locating = ref(false);
/** 我在哪儿（逆地理编码出来的地址）。 */
const myAddress = ref("");

// ---- 轨迹（真实数据） ----

const track = ref<TrackView | null>(null);
const stays = computed<TrackStay[]>(() => track.value?.stays ?? []);
const trips = computed<TrackTrip[]>(() => track.value?.trips ?? []);
/** 正在看第几段行程（-1 = 没选）。 */
const activeTrip = ref(-1);
/** 正在看第几段路线。 */
const activeLeg = ref(-1);

// ---- 算路 ----

/**
 * 算路用哪种方式。
 *
 * ## 为什么不让用户自己选
 *
 * 之前在地图上浮着「步行 / 驾车 / 公交」三个按钮，
 * 但用户看到它会以为是「我现在是什么方式」——
 * 而那件事**本来就是自动识别的**，不该让用户管。
 *
 * 所以：**去掉那三个按钮**，方式改成自动选，
 * 算完之后在结果里写清楚「按步行规划」。
 *
 * ## 怎么自动选
 *
 *   - 目的地是地铁站/公交站 -> 坐公交
 *   - 3 公里以内 -> 走路
 *   - 更远 -> 坐车
 *
 * 走路 3 公里是常事（30 分钟），3 公里外多半就是车了。
 */
type RouteMode = "walk" | "drive" | "transit";
const ROUTE_MODE_NAME: Record<RouteMode, string> = {
  walk: "步行",
  drive: "驾车",
  transit: "公交/地铁",
};
/** 算路用的方式（自动选的，不是用户选的）。 */
const routeMode = ref<RouteMode>("walk");

/** 路线的一段。 */
type RouteLeg = {
  /** 这一段多长（米）。 */
  distance: number;
  /** 这一段多久（分钟）。 */
  minutes: number;
  /** 这一段的说明。 */
  instruction: string;
  /** 坐的是哪条线（公交/地铁才有）。 */
  transit: string;
  /** 这一段里有没有地铁。 */
  isMetro?: boolean;
  /** 这一段的坐标。 */
  path: [number, number][];
};

/** 画出来的路线（经纬度序列，GCJ02）。 */
const routePts = ref<[number, number][]>([]);
const routeLegs = ref<RouteLeg[]>([]);
const routeInfo = ref("");
const routing = ref(false);

/** 「算一条路」这一块展开没有（默认收起来）。 */
const routePanelOpen = ref(false);

/** 刚才算路的目的地（换方式时要重算）。 */
const routeTarget = ref<Located | null>(null);
const routeTargetName = ref("");

/** 搜地点。 */
const placeKeyword = ref("");
const places = ref<Poi[]>([]);
const searching = ref(false);
const searchedOnce = ref(false);
/** 搜了但一个都没找到（选完地方之后不算）。 */
const noResult = ref(false);

// ---- 约会模式 ----

type DateSession = { id: string; start: string; minutes: number };
const dateModeSession = ref<DateSession | null>(null);

// ---- 真地图 ----

const mapEl = ref<HTMLElement | null>(null);
const amap = ref<AMapInstance | null>(null);
/**
 * 高德的**命名空间**（`window.AMap`）。
 *
 * ## 为什么单独存一份
 *
 * `Polyline` / `CircleMarker` 这些图形类挂在**命名空间**上，
 * **不在**地图实例上。
 * 之前写成 `map.Polyline` —— 运行时是 `undefined`，
 * 于是折线**一根都没画出来**，而且**不报错**（最难查的那类 bug）。
 */
const amapNs = ref<AMapNS | null>(null);
const mapReady = ref(false);
const mapFallbackText = ref("底图还没加载出来");
/** 地图动过的次数（贴纸位置要跟着重算）。 */
const mapTick = ref(0);
/** 画出来的折线（画新的之前先把旧的清掉）。 */
const polylines = ref<AMapPolyline[]>([]);
/**
 * 每条线点一下要干什么（跟 `polylines` **一一对应**）。
 *
 * 为什么要自己记：
 *     高德 2.0 的 **Polyline 根本不派发 click 事件**——
 *     实测同一张图上，CircleMarker 的 click 正常，
 *     Polyline 的 click 根本不进来。
 *     （折线画在 canvas 上，命中测试没给线条做。）
 *
 * 所以改成：**地图的 click + 自己算离哪条线最近**。
 */
const polylineHits: {
  handler: (ll: { lng: number; lat: number }) => void;
  path: [number, number][];
}[] = [];
/** 画出来的临时停留小圈。 */
const temporaryMarks = ref<AMapPolyline[]>([]);
/**
 * 已经「贴合到路网」的行程段。
 *
 * key = 这一段的开始时间（同一段不会重复算）。
 * value = 高德算出来的**真实路网折线**。
 */
const snappedRoutes = ref<Record<string, LatLng[]>>({});
/** 正在贴合哪一段（转圈用）。 */
const snappingTrip = ref(-1);
/**
 * 点了轨迹线上某一个「还没成段」的点。
 *
 * 它既不是停留也不是行程——就是「记了一个点，还没走成一段路」。
 */
const pickedPoint = ref<{ ts: string; lng: number; lat: number } | null>(null);
/** 停留点的「地砖圈」（贴纸是 HTML，圈是地图上的图形，两层配合）。 */
const stayMarks = ref<AMapPolyline[]>([]);

// --------------------------------------------------------------------------

/**
 * 一次停留是「到过的地方」还是「临时停了一下」。
 *
 * 口径在引擎那边（`geo.STAY_PLACE_MIN_MINUTES`），
 * 这里只认引擎给的 `kind`，**不自己再写一个阈值**——
 * 两处各写一个阈值，迟早会漂移。
 */
function stayKind(s: { kind?: string }): "place" | "temporary" {
  return s.kind === "temporary" ? "temporary" : "place";
}

/** 今天到过几个地方。 */
const placeCount = computed(
  () => stays.value.filter((s) => stayKind(s) === "place").length,
);

/** 今天有几次「临时停了一下」。 */
const temporaryCount = computed(
  () => stays.value.filter((s) => stayKind(s) === "temporary").length,
);

const visiblePins = computed(() => {
  if (filter.value === "行程") return [];
  // **只有「到过的地方」才给大头针。**
  //
  // 临时停留（路边等个人、等个红灯）在地图上给个小圈就够了。
  // 给它一个带标签的大头针，地图上会多出一堆「去过的地方」——
  // 其实他哪也没去，只是临时有事耽搁了一下。
  return stays.value
    .map((s, i) => ({ s, i }))
    .filter(({ s }) => stayKind(s) === "place")
    .map(({ s, i }) => ({
      key: `stay-${i}`,
      title: formatDuration(s.minutes),
      detail: `停留 ${formatDuration(s.minutes)}`,
      note: `${s.anchor || placeName(s.lng, s.lat)} · ${formatClock(s.start)}`,
      lng: s.lng,
      lat: s.lat,
    }));
});

/** 今天记了多少原始点。 */
const pointCount = computed(() => track.value?.points.length ?? 0);

/**
 * 一段行程**实际能说出口**的出行方式。
 *
 * ## 为什么要过一道置信度门槛
 *
 * 引擎那边有一条规矩（`MODE_CONFIDENCE_FLOOR = 0.7`）：
 * 置信度不够就不许说「开车」——
 * 「今天开车 128 公里」如果是走路，那是一句事实性谎言。
 *
 * 界面跟引擎用**同一个口径**，不然会出现
 * 「AI 说不知道，地图上写着开车」。
 */
function effectiveMode(t: { mode?: string; mode_confidence?: number }): string {
  // **估算出来的也照实说。**
  //
  // 引擎给估算结果的置信度是 0.5（故意压在门槛以下，
  // 是为了不让 AI 把「可能开车」说成「开车」）。
  // 但**界面**只要写清楚「估算」，用户就能自己判断。
  // 一律打成「出行方式不明」的话，短途行程永远看不出方式，
  // 用户会以为功能没做。
  const conf = t.mode_confidence ?? 1;
  const m = t.mode || "unknown";
  if (m === "unknown") return "unknown";
  if (conf >= 0.7) return m;
  // 置信度不到 0.7 但引擎确实给了一个方式 -> 当作估算。
  return m;
}

/**
 * 今天各种出行方式各花了多久。
 *
 * 顺序按时间从多到少——多的先说。
 */
const modeSummary = computed(() => {
  const acc: Record<string, number> = {};
  for (const t of trips.value) {
    const m = effectiveMode(t);
    acc[m] = (acc[m] ?? 0) + (t.minutes ?? 0);
  }
  return Object.entries(acc)
    .map(([m, min]) => ({ mode: m, minutes: Math.round(min) }))
    .sort((a, b) => b.minutes - a.minutes);
});

/**
 * 今天在**几个地方**待过、各待了多久。
 *
 * 用户问的「停留和出行方式怎么显示」——
 * 停留按**地点**归总（同一个地方待两回算一处），
 * 出行方式按**方式**归总（见上面的 modeSummary）。
 */
const staySummary = computed(() => {
  const acc = new Map<string, { label: string; minutes: number }>();
  for (const s of stays.value) {
    const label = s.anchor || placeName(s.lng, s.lat);
    const key = label;
    const cur = acc.get(key);
    acc.set(key, {
      label,
      minutes: (cur?.minutes ?? 0) + (s.minutes ?? 0),
    });
  }
  return [...acc.entries()]
    .map(([, v]) => ({ place: v.label, minutes: Math.round(v.minutes) }))
    .sort((a, b) => b.minutes - a.minutes);
});

/** 最后一条记录是几点。 */
const lastPointAt = computed(() => {
  const pts = track.value?.points ?? [];
  const last = pts[pts.length - 1];
  return last ? formatClock(last.ts) : "";
});

/**
 * 当前展开的那一条详情。
 *
 * 点地图上的**停留点**或者**行程段**，这里就摆出来——
 * 用户要能**看见**「这一段多长、多久、什么时候」，
 * 光靠地图上的一根线是不够的。
 */
const detail = computed<{
  title: string;
  lines: string[];
  /** 这一段能不能贴合到真实路网（只有坐车能）。 */
  snap: boolean;
  /** 这一段是不是已经贴过了。 */
  snapped: boolean;
} | null>(() => {
  if (pickedPoint.value) {
    return {
      title: `这里记了一个点 · ${formatClock(pickedPoint.value.ts)}`,
      lines: ["这一段还没走成一段路（还没攒够 200 米 / 1 分钟）"],
      snap: false,
      snapped: false,
    };
  }
  if (selected.value) {
    return {
      title: selected.value.detail ?? selected.value.title,
      lines: [selected.value.note],
      snap: false,
      snapped: false,
    };
  }
  const i = activeTrip.value;
  if (i >= 0) {
    const t = trips.value[i];
    if (!t) return null;
    const mode = effectiveMode(t);
    return {
      title: tripTitle(t),
      lines: [
        `${MODE_NAME[mode] ?? "出行方式不明"} · ${t.minutes} 分钟 · ${formatDistance(
          t.distance_m,
        )}${t.estimated ? "（估算）" : ""}`,
        `${formatClock(t.start)} → ${formatClock(t.end)}`,
        // 已经贴过路网的，说明现在画的是真实路网，不是两点之间的直线。
        ...(snappedRoutes.value[t.start]
          ? ["这一段已经按真实路网画了"]
          : []),
      ],
      snap: canSnap(mode as "walk" | "bike" | "car"),
      snapped: !!snappedRoutes.value[t.start],
    };
  }
  return null;
});

/** 今天概览。 */
const todaySummary = computed(() => {
  if (!trips.value.length && !stays.value.length) {
    // 有点但还没凑成停留/行程——那是「正在记」，不是「没有」。
    const n = track.value?.points.length ?? 0;
    return n ? `已记 ${n} 个点` : "今天还没有记录";
  }
  const km = trips.value.reduce((a, t) => a + (t.distance_m || 0), 0) / 1000;
  // 「几处」说的是**去过的地方**，临时停留不算。
  //
  // （注意这里是 computed 内部，ref 要手动 .value）
  return `今天 ${km.toFixed(1)}km · ${placeCount.value} 处`;
});

// --------------------------------------------------------------------------
// 小工具
// --------------------------------------------------------------------------

/**
 * 出行方式的图标。
 *
 * 「坐车」不细分开车/公交——**速度分不出来**，
 * 分不出来就不猜（见 observation.py 的 MODE_LABELS）。
 */
const MODE_ICON: Record<string, string> = {
  walk: "🚶",
  bike: "🚲",
  car: "🚌",
  transit: "🚇",
  unknown: "•",
};

/** 出行方式的中文（跟引擎那边一个口径）。 */
const MODE_NAME: Record<string, string> = {
  walk: "步行",
  bike: "骑车",
  car: "坐车",
  transit: "坐公交",
  unknown: "出行方式不明",
};

function formatDuration(minutes: number): string {
  const m = Math.round(minutes);
  if (m < 60) return `${m} 分钟`;
  const h = Math.floor(m / 60);
  const rest = m % 60;
  return rest ? `${h} 小时 ${rest} 分` : `${h} 小时`;
}

function formatDistance(meters: number): string {
  if (!meters) return "0 米";
  if (meters < 1000) return `${Math.round(meters)} 米`;
  return `${(meters / 1000).toFixed(1)} 公里`;
}

function formatClock(iso: string): string {
  try {
    const d = new Date(iso);
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  } catch {
    return "";
  }
}

/**
 * 坐标 -> 地名。
 *
 * ## 为什么界面要自己逆地理编码
 *
 * 引擎那边算出来的 `anchor` 大多是空的——
 * 它不做地理编码（那要花钱、要 key，而且引擎不知道用户的地图 key）。
 * 结果界面只能写「当前位置附近」，两个不同的地方长得一模一样，
 * 用户根本分不清谁是谁。
 *
 * 高德的逆地理编码走 **Web 服务**，用用户自己的 key，
 * 一次请求一个坐标，一天最多几十个，完全扛得住。
 */
const placeNames = ref<Record<string, string>>({});

/** 坐标的归一化 key（同一地点要能命中同一条缓存）。 */
function placeKey(lng: number, lat: number): string {
  return `${lng.toFixed(5)},${lat.toFixed(5)}`;
}

/** 一个停留点/行程端点叫什么。 */
function placeName(lng: number, lat: number, fallback = "位置附近"): string {
  return placeNames.value[placeKey(lng, lat)] || fallback;
}

/**
 * 给今天的关键地点取名。
 *
 * 只取**停留点**和**行程的两个端点**——
 * 原始点几百个，一个一个逆地理编码太浪费配额，
 * 而且原始点的地名用户也不会一个一个看。
 */
async function loadPlaceNames(): Promise<void> {
  const wanted = new Map<string, { lng: number; lat: number }>();
  for (const s of stays.value) {
    const k = placeKey(s.lng, s.lat);
    if (!placeNames.value[k]) wanted.set(k, { lng: s.lng, lat: s.lat });
  }
  for (const t of trips.value) {
    for (const p of [t.path[0], t.path[t.path.length - 1]]) {
      if (!p) continue;
      const k = placeKey(p[0], p[1]);
      if (!placeNames.value[k]) wanted.set(k, { lng: p[0], lat: p[1] });
    }
  }
  if (!wanted.size) return;
  for (const [k, pos] of wanted) {
    try {
      const name = await amapRegeo(pos.lng, pos.lat);
      if (name) placeNames.value = { ...placeNames.value, [k]: name };
    } catch {
      /* 取不到名就算了，界面上退回「位置附近」。 */
    }
  }
}

/** 名字太长就截断（列表里一行放不下两个长地址）。 */
function cut(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

/** 一段行程的标题：从哪到哪。 */
function tripTitle(t: TrackTrip): string {
  const first = t.path[0];
  const last = t.path[t.path.length - 1];
  const from = cut(
    t.from_anchor || (first ? placeName(first[0], first[1], "出发地") : "某处"),
    10,
  );
  const to = cut(
    t.to_anchor || (last ? placeName(last[0], last[1], "目的地") : "某处"),
    10,
  );
  if (from === to) return `${from}附近转了转`;
  return `${from} → ${to}`;
}

// --------------------------------------------------------------------------
// 贴纸位置
// --------------------------------------------------------------------------

/**
 * 贴纸的位置。
 *
 * 真地图上要用**经纬度转屏幕像素**——贴纸要钉在地点上，
 * 不能按百分比摆（那会随缩放漂移）。
 */
/**
 * 把像素坐标**夹在地图框内**。
 *
 * ## 为什么
 *
 * 地图只显示视野里的一小块。视野外的地点算出来的像素坐标是
 * **负数或者超出宽高**——不夹的话，图钉会飞到地图外面，
 * 悬在页面上（用户会以为地图坏了）。
 *
 * 夹到边上就是常见的做法：表示「那个方向有东西，但不在眼前」。
 */
function clampToMap(pt: { x: number; y: number }): { x: number; y: number } {
  const el = mapEl.value;
  const w = el?.clientWidth ?? 0;
  const h = el?.clientHeight ?? 0;
  if (!w || !h) return pt;
  const m = 14;
  return {
    x: Math.min(Math.max(pt.x, m), w - m),
    y: Math.min(Math.max(pt.y, m), h - m),
  };
}

function pinStyle(p: Pin) {
  void mapTick.value;
  if (amap.value) {
    try {
      const pt = clampToMap(amap.value.lngLatToContainer([p.lng, p.lat]));
      return { left: `${pt.x}px`, top: `${pt.y}px` };
    } catch {
      /* 地图还没就绪。 */
    }
  }
  return { left: "50%", top: "50%" };
}

/**
 * 镜头该对着哪儿。
 *
 * ## 规则
 *
 *   - **一个人**（只有我）-> 对准我
 *   - **两个人**（我和 TA）-> 对准**两个人中间**，两个人都在画面里
 *
 * 「对准两个人」用的是地图的 `setFitView`（把给定的覆盖物都框进视野）——
 * 手动算中心点 + 缩放很脆（两个人离得远时缩放级别算不准）。
 *
 * @returns 有没有真的挪了镜头
 */
function fitViewToPeople(): boolean {
  const map = amap.value;
  if (!map) return false;
  const mine = myPos.value;
  const peer = peerPos.value;
  try {
    if (mine && peer) {
      // 两个人：把两个点都框进视野。
      return fitBoundsToPoints([
        { lng: mine.lng, lat: mine.lat },
        { lng: peer.lng, lat: peer.lat },
      ]);
    }
    if (mine) {
      map.setCenter?.([mine.lng, mine.lat]);
      map.setZoom?.(15);
      return true;
    }
  } catch {
    /* 挪不动就算了。 */
  }
  return false;
}

/** 「我在这儿」贴纸的位置。 */
function myPosStyle() {
  void mapTick.value;
  if (amap.value && myPos.value) {
    try {
      const pt = clampToMap(
        amap.value.lngLatToContainer([myPos.value.lng, myPos.value.lat]),
      );
      return { left: `${pt.x}px`, top: `${pt.y}px` };
    } catch {
      /* 地图还没就绪。 */
    }
  }
  return { left: "50%", top: "50%" };
}

/** 对方贴纸的位置。 */
function peerStyle() {
  void mapTick.value;
  const peer = peerPos.value;
  if (amap.value && peer) {
    try {
      const pt = clampToMap(amap.value.lngLatToContainer([peer.lng, peer.lat]));
      return { left: `${pt.x}px`, top: `${pt.y}px` };
    } catch {
      /* 地图还没就绪。 */
    }
  }
  return { left: "50%", top: "50%" };
}

function pick(p: Pin) {
  selected.value = p;
  // 停留点和行程段不同时高亮——免得地图上两种颜色一起闪。
  activeTrip.value = -1;
  pickedPoint.value = null;
}

/**
 * 点停留列表里的某一条。
 *
 * 为什么不能直接用 visiblePins：
 *     visiblePins 在「行程」筛选下是空的（那个筛选不显示停留点），
 *     拿它当下标会取到 undefined。
 */
function pickStay(i: number) {
  const s = stays.value[i];
  if (!s) return;
  const temporary = stayKind(s) === "temporary";
  pick({
    key: `stay-${i}`,
    // 临时停留**不叫「停留」**——
    // 它不是「到了一个地方」，是「在这儿停了一下」。
    title: temporary ? `临时停了 ${s.minutes} 分钟` : formatDuration(s.minutes),
    detail: temporary
      ? `临时停了 ${s.minutes} 分钟`
      : `停留 ${formatDuration(s.minutes)}`,
    note: `${s.anchor || placeName(s.lng, s.lat)} · ${formatClock(s.start)} → ${formatClock(s.end)}`,
    lng: s.lng,
    lat: s.lat,
  });
}

// --------------------------------------------------------------------------
// 地图
// --------------------------------------------------------------------------

/** 加载真地图。失败就留在纸片示意上。 */
async function initMap() {
  try {
    const A = await loadAmap();
    if (!A.Map || !mapEl.value) return;
    const map = new A.Map(mapEl.value, {
      zoom: 14,
      center: [116.4, 39.911],
      viewMode: "2D",
    });
    amap.value = map;
    amapNs.value = A;
    mapReady.value = true;

    // **地图就绪时，已经定位到了就把镜头挪过去。**
    //
    // 为什么必须这一句：定位和加载底图是**两条并行的异步链**。
    // 定位快的话，locate() 会先跑完，那时地图还没建好 ——
    // setCenter 调了个寂寞，地图就停在写死的北京坐标上，
    // 而「我在这儿」的贴纸（靠 lngLatToContainer 算位置）却画在宁波。
    // 结果：贴纸在屏幕外，用户看到的地图完全不对。
    fitViewToPeople();

    // 地图一动，贴纸就跟着挪。
    const onMove = () => {
      mapTick.value++;
    };
    map.on?.("mapmove", onMove);
    map.on?.("zoomchange", onMove);
    // **点线**：高德的 click 不可靠（覆盖物会吃掉事件），
    // 所以在**容器 DOM 上**自己判定（见 onMapPointerUp）。
    const el = mapEl.value;
    el?.addEventListener("mousedown", onMapPointerDown);
    el?.addEventListener("mouseup", onMapPointerUp);
    el?.addEventListener("touchstart", onMapPointerDown);
    el?.addEventListener("touchend", onMapPointerUp);

    // **底图好了才画足迹。**
    //
    // 之前是先拉轨迹、后画线，而两条链是并行的——
    // 轨迹先回来的时候地图还没建好，画了个寂寞，
    // 底图随后就绪也没人重画一次。结果：地图上永远空的。
    drawTrack();
  } catch (err) {
    mapFallbackText.value = (err as Error).message;
    showToast((err as Error).message, "warn");
  }
}

/** 清掉画过的折线。 */
function clearPolylines() {
  for (const p of polylines.value) {
    try {
      p.destroy?.();
    } catch {
      /* 忽略。 */
    }
  }
  polylines.value = [];
  polylineHits.length = 0;
}

/**
 * 画一条折线。
 *
 * Polyline 是**核心类**，不是插件 —— 在 WebView 里一直都在。
 */
function drawLine(
  path: [number, number][],
  color: string,
  weight = 6,
  showDir = false,
  onClick?: (ll: { lng: number; lat: number }) => void,
  zIndex = 40,
): AMapPolyline | null {
  const A = amapNs.value;
  const map = amap.value;
  if (!A?.Polyline || !map || !path.length) return null;
  try {
    const line = new A.Polyline({
      path,
      strokeColor: color,
      strokeWeight: weight,
      strokeOpacity: 0.92,
      lineJoin: "round",
      lineCap: "round",
      showDir: showDir,
      zIndex: zIndex,
    });
    // **必须 setMap** —— 高德 2.0 里 new Polyline 只是造对象，
    // 不挂到地图上它是不显示的（而且不报错）。
    line.setMap?.(map);
    polylines.value.push(line);
    // 点线 -> 干什么。**自己记**，靠地图的 click 派发（见 hitTestPolylines）。
    if (onClick) polylineHits.push({ handler: onClick, path });
    return line;
  } catch {
    return null;
  }
}

/** 把地图挪到某一段上，并把它单独画亮。 */
function focusPath(path: [number, number][], color = "#1D4ED8") {
  clearPolylines();
  if (!path.length) return;
  drawLine(path, color, 8);
  try {
    amap.value?.setFitView?.();
  } catch {
    /* 忽略。 */
  }
}

// --------------------------------------------------------------------------
// 定位
// --------------------------------------------------------------------------

/**
 * 真的问一次「我在哪」。
 *
 * 定位完把地图挪过去，钉一个「我在这儿」。
 */
async function locate() {
  if (locating.value) return;
  locating.value = true;
  try {
    const pos = await amapLocate();
    myPos.value = pos;
    fitViewToPeople();
    // 逆地理编码：把坐标变成「XX 路 XX 号」，用户看得懂。
    try {
      myAddress.value = await amapRegeo(pos.lng, pos.lat);
    } catch {
      myAddress.value = "";
    }
    showToast(
      myAddress.value
        ? `定位到了 · ${myAddress.value}`
        : `定位到了 · 精度 ${Math.round(pos.accuracy)} 米`,
      "success",
    );
  } catch (err) {
    showToast(`定位没成功：${(err as Error).message}`, "error");
  } finally {
    locating.value = false;
  }
}

/**
 * 查定位权限的现状。
 *
 * **只查，不弹。** 一进 App 就弹系统对话框是骚扰——
 * 用户还不知道这 App 要定位干嘛。
 */
async function refreshPermission() {
  const st = await checkPermissions();
  const v = st["location"];
  if (v === "granted") locPerm.value = "granted";
  else if (v === "denied") locPerm.value = "denied";
  else locPerm.value = "prompt";

  const ls = await locationStatus();
  if (ls) {
    backgroundLocation.value = !!ls.background;
    notificationAllowed.value = !!ls.notification;
    serviceRunning.value = !!ls.service_running;
  }

  // **有权限就直接定位一次。**
  // 之前是「权限开了也不定位」——地图停在写死的北京坐标上。
  if (locPerm.value === "granted") {
    void locate();
    // 权限齐了就把后台采集起起来——「定位就一直开着」是用户明说的。
    // 通知权限也要——前台服务的常驻通知靠它，
    // 没通知的话服务起来了用户也不知道（Android 13+ 还会拦）。
    if (backgroundLocation.value && notificationAllowed.value) {
      void startCollecting(true);
    }
  }
}

/**
 * 申请定位权限 —— **系统的那个弹窗**。
 *
 * 什么时候弹：用户在这页上点了「打开定位权限」，
 * 说明他已经知道为什么要定位了。这时候弹系统对话框才不突兀。
 */
async function askLocation() {
  const r = await requestPermission("location");
  if (r.granted) {
    locPerm.value = "granted";
    // 权限拿到了就**马上定位一次**——不然用户点了授权却什么都没发生。
    void locate();
    showToast("定位开了，接着让它关着 App 也记", "success");
    // 前台定位拿到了，接着去要后台定位（Android 11+ 会跳设置页）。
    void askBackgroundLocation();
  } else {
    locPerm.value = "denied";
    showToast("没拿到定位权限，足迹就记不了", "error");
  }
}

/**
 * 要后台定位。
 *
 * Android 11 起系统**不给弹窗**——只能跳到设置页让用户选「始终允许」。
 * 跳转之前先把该说的说清楚，不然用户不知道为什么要跳。
 */
async function askBackgroundLocation() {
  // **通知权限也要**——前台服务的常驻通知靠它。
  // 没有它，Android 13+ 上服务起来了但通知出不来，用户会以为没在记。
  if (!notificationAllowed.value) {
    const r = await requestPermission("notifications");
    notificationAllowed.value = !!r.granted;
  }
  showToast("去系统设置：权限管理 → 位置信息 → 始终允许", "info");
  await requestBackgroundLocation();
  await openBackgroundLocationSettings();
  // 国产 ROM 还会把后台服务杀掉——顺带问一句电池优化。
  void requestIgnoreBatteryOptimizations();
}

/** 要通知权限——前台服务的常驻通知靠它。 */
async function askNotification() {
  const r = await requestPermission("notifications");
  notificationAllowed.value = !!r.granted;
  if (r.granted) {
    showToast("通知开了，后台记录能显示出来了", "success");
    if (backgroundLocation.value) void startCollecting(true);
  } else {
    showToast("没有通知，后台记录会看不见", "warn");
  }
}

/** 起后台采集。 */
async function startCollecting(silent = false) {
  const ok = await startBackgroundLocation("system", 20_000);
  serviceRunning.value = ok;
  if (ok && !silent) showToast("后台记录开着呢", "success");
  else if (!ok && !silent) showToast("后台记录没开起来（权限可能还差一步）", "warn");
}

/** 停后台采集。 */
async function stopCollecting() {
  await stopBackgroundLocation();
  serviceRunning.value = false;
  showToast("不记了", "info");
}

/** 去系统应用设置页。 */
function openAppSettings() {
  void openBackgroundLocationSettings();
  showToast("在系统设置里找到「位置信息 → 权限」打开", "info");
}

// --------------------------------------------------------------------------
// 算路 / 搜地点
// --------------------------------------------------------------------------

/** 搜附近的地点。 */
async function searchPlaces() {
  const kw = placeKeyword.value.trim();
  if (!kw) return;
  if (!myPos.value) {
    showToast("先定位一下，找周边会准一些", "warn");
    return;
  }
  searching.value = true;
  searchedOnce.value = true;
  try {
    const list = await amapPoiSearch(kw, {
      lng: myPos.value.lng,
      lat: myPos.value.lat,
    });
    places.value = list;
    // 「没搜到」这件事**只在搜完还没结果时说**——
    // 选了一个地方之后列表是空的，那不是「没找到」。
    noResult.value = list.length === 0;
    if (!list.length) showToast("附近没找到这个地方", "warn");
  } finally {
    searching.value = false;
  }
}

/** 选了一个地方 -> 算路。 */
function choosePlace(poi: Poi) {
  places.value = [];
  noResult.value = false;
  placeKeyword.value = poi.name;
  const target = { lng: poi.lng, lat: poi.lat, accuracy: 0 };
  // **方式自动选**——不让用户为这个费神。
  routeMode.value = pickRouteMode(target, poi.type);
  void routeTo(target, poi.name);
}

/**
 * 高德 Web 服务算路。
 *
 * ## 为什么走高德 Web 服务，而不是 JS API 的插件
 *
 * 见文件头的说明：插件在 WebView 里加载不到（CDN 只对 webapi.amap.com
 * 的来源返回内容），真机抓包确认过。
 *
 * ## 地铁怎么认
 *
 * 公交/地铁接口每一段会带 `buslines`，里面每条线有 `type` 字段
 * （1 = 地铁）和线路名。两个都判——不同版本接口的 type 含义不完全一样，
 * **名字最稳**（带「地铁 / 号线 / Metro / Subway」）。
 */
async function fetchRoute(
  from: Located,
  to: Located,
  mode: RouteMode,
): Promise<{ points: [number, number][]; legs: RouteLeg[]; info: string } | null> {
  const key = await amapWebKey();
  if (!key) return null;
  const o = `${from.lng},${from.lat}`;
  const d = `${to.lng},${to.lat}`;
  let url: string;
  if (mode === "transit") {
    // 公交/地铁：起点城市要一起给，不然接口不知道按哪套线路规划。
    url =
      "https://restapi.amap.com/v3/direction/transit/integrated" +
      `?origin=${o}&destination=${d}&key=${key}&city=全国`;
  } else {
    const path = mode === "drive" ? "driving" : "walking";
    url =
      `https://restapi.amap.com/v3/direction/${path}` +
      `?origin=${o}&destination=${d}&key=${key}&extensions=base`;
  }
  try {
    const res = await fetch(url);
    const data = (await res.json()) as any;
    if (String(data.status) !== "1") return null;

    if (mode === "transit") {
      const transits = data.route?.transits ?? [];
      const legs: RouteLeg[] = [];
      const points: [number, number][] = [];
      let metro = 0;
      let bus = 0;
      // 高德的公交接口：**一段 = 走到站 + 坐一条线**。
      //   seg.walking        走路那一段（steps 里有折线）
      //   seg.bus.buslines[] 坐的那条线（name / type / polyline）
      for (const seg of transits[0]?.segments ?? []) {
        const walk = seg.walking ?? {};
        const lines: any[] = seg.bus?.buslines ?? [];
        const path: [number, number][] = [];
        for (const st of walk.steps ?? []) {
          path.push(...parsePolyline(String(st.polyline ?? "")));
        }
        let segDistance = Number(walk.distance ?? 0);
        let segDuration = Number(walk.duration ?? 0);
        let legIsMetro = false;
        for (const l of lines) {
          if (l.polyline) path.push(...parsePolyline(String(l.polyline)));
          segDistance += Number(l.distance ?? 0);
          segDuration += Number(l.duration ?? 0);
          // 地铁怎么认：**先看 type**（高德给的是「地铁线路」/「公交线路」）。
          //
          // 名字这一层**只当兜底**——因为公交线路的名字里也会带「地铁站」！
          // （实测：「快速直达专线38路(大西洋新城南门--地铁望京东站)」，
          //   按名字判就把它当成了地铁。）
          // 所以 type 说了算，type 认不出才看名字。
          const type = String(l.type ?? "");
          const name = String(l.name ?? "");
          let isMetro = false;
          if (type.includes("地铁")) {
            isMetro = true;
          } else if (type.includes("公交")) {
            isMetro = false;
          } else {
            isMetro = /地铁|号线|Metro|Subway/i.test(name);
          }
          if (isMetro) {
            metro += 1;
            legIsMetro = true;
          } else {
            bus += 1;
          }
        }
        legs.push({
          distance: Math.round(segDistance),
          minutes: Math.max(1, Math.round(segDuration / 60)),
          instruction: String(walk.steps?.[0]?.instruction ?? ""),
          transit: lines
            .map((l) => String(l.name ?? ""))
            .filter(Boolean)
            .join(" / "),
          isMetro: legIsMetro,
          path,
        });
        points.push(...path);
      }
      const info =
        `公交/地铁 · ${Math.round(Number(transits[0]?.distance ?? 0))} 米 · ` +
        `${Math.round(Number(transits[0]?.duration ?? 0) / 60)} 分钟` +
        (metro ? ` · 地铁 ${metro} 段` : "") +
        (bus ? ` · 公交 ${bus} 段` : "");
      return { points, legs, info };
    }

    const path = data.route?.paths?.[0];
    const legs: RouteLeg[] = (path?.steps ?? []).map((st: any) => ({
      distance: Math.round(Number(st.distance ?? 0)),
      minutes: Math.max(1, Math.round(Number(st.duration ?? 0) / 60)),
      instruction: String(st.instruction ?? ""),
      transit: "",
      path: parsePolyline(String(st.path ?? st.polyline ?? "")),
    }));
    const points: [number, number][] = (path?.steps ?? []).flatMap((st: any) =>
      parsePolyline(String(st.path ?? st.polyline ?? "")),
    );
    const info =
      `${mode === "drive" ? "驾车" : "步行"} · ${Math.round(Number(path?.distance ?? 0))} 米 · ` +
      `${Math.round(Number(path?.duration ?? 0) / 60)} 分钟`;
    return { points, legs, info };
  } catch {
    return null;
  }
}

/** 高德的 polyline 是 "lng,lat;lng,lat" 这种串。 */
function parsePolyline(text: string): [number, number][] {
  if (!text) return [];
  return text
    .split(";")
    .map((pair) => pair.split(",").map(Number))
    .filter(
      (xy) =>
        xy.length === 2 && Number.isFinite(xy[0]) && Number.isFinite(xy[1]),
    )
    .map((xy) => [xy[0]!, xy[1]!] as [number, number]);
}

/** 两点之间的距离（米）。 */
function distanceMeters(a: { lng: number; lat: number }, b: { lng: number; lat: number }): number {
  const R = 6371000;
  const toRad = (d: number) => (d * Math.PI) / 180;
  const dLat = toRad(b.lat - a.lat);
  const dLng = toRad(b.lng - a.lng);
  const s =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(a.lat)) * Math.cos(toRad(b.lat)) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(s)));
}

/**
 * 自动挑一个算路方式。
 *
 * @param poiType 地点类型（高德给的，比如「地铁站」「餐饮服务」）
 */
function pickRouteMode(target: { lng: number; lat: number }, poiType = ""): RouteMode {
  if (/地铁|公交|轻轨|有轨|车站|站台/.test(poiType)) return "transit";
  const from = myPos.value;
  if (!from) return "walk";
  return distanceMeters(from, target) <= 3000 ? "walk" : "drive";
}

/** 从当前位置到某个点画一条路线。 */
async function routeTo(to: Located, title = "目的地") {
  if (!myPos.value) {
    showToast("先定位一下，才知道从哪儿出发", "warn");
    return;
  }
  routeTarget.value = to;
  routeTargetName.value = title;
  routing.value = true;
  try {
    const r = await fetchRoute(myPos.value, to, routeMode.value);
    if (!r || !r.points.length) {
      // **说清楚是哪一种**：
      //   公交地铁：太近了它不给你规划（1 公里以内本来就该走路）；
      //   别的：key 或者网络的问题。
      showToast(
        routeMode.value === "transit"
          ? "这段太近了，公交地铁不划算 —— 换个远点的地方，或者切回步行"
          : "这条路没算出来（可能没配路线规划的 key，或者网络不通）",
        "warn",
      );
      return;
    }
    routePts.value = r.points;
    routeLegs.value = r.legs;
    routeInfo.value = `${title} · ${r.info}`;
    activeLeg.value = -1;
    showToast(r.info, "success");
    clearPolylines();
    drawLine(r.points, "#E2572B", 6, true);
    try {
      amap.value?.setFitView?.();
    } catch {
      /* 忽略。 */
    }
  } finally {
    routing.value = false;
  }
}

/** 点某一段路线 -> 只高亮那一段。 */
function focusLeg(i: number) {
  activeLeg.value = i;
  activeTrip.value = -1;
  const leg = routeLegs.value[i];
  if (!leg) return;
  focusPath(leg.path, "#1D4ED8");
}

/**
 * 点某一段行程 -> 高亮那一段，并把这段的时长/距离说清楚。
 *
 * ## 为什么不是 focusPath
 *
 * `focusPath` 会把地图上**别的线全清掉**（那是给「算一条路」用的——
 * 路线要盖住轨迹）。点行程段不该这样：
 * 用户是在看「今天走过的路」里的一段，其他段和底图都得留着。
 *
 * 所以这里改成**重画整条轨迹**，选中的那段变蓝，
 * 镜头再对准它。
 */
function focusTrip(i: number) {
  activeTrip.value = i;
  activeLeg.value = -1;
  selected.value = null;
  pickedPoint.value = null;
  const t = trips.value[i];
  if (!t) return;
  drawTrack();
  const snapped = snappedRoutes.value[t.start];
  const path = snapped
    ? snapped
    : t.path.map((p) => ({ lng: p[0], lat: p[1] }));
  fitBoundsToPoints(path);
  showToast(
    `${tripTitle(t)} · ${formatDistance(t.distance_m)} · ${t.minutes} 分钟`,
    "info",
  );
}

/** 收起路线。 */
function clearRoute() {
  routeLegs.value = [];
  routePts.value = [];
  routeInfo.value = "";
  routeTarget.value = null;
  routeTargetName.value = "";
  activeLeg.value = -1;
  clearPolylines();
  drawTrack();
}

/**
 * 把今天走过的路画出来。
 *
 * ## 为什么原始点也要画
 *
 * 行程段要「移动 200 米以上 + 1 分钟以上」才成段，
 * 停留要「150 米内待够 8 分钟」才成点。
 * 也就是说：刚打开 App 的头几分钟，**一段行程都还没成型**——
 * 但人**确实在动**。
 *
 * 只画成型的段的话，用户看到的地图是死的，
 * 像是 App 没在工作。所以原始点先画一条淡线，
 * 等段成型了再画粗的。
 */
function drawTrack() {
  clearPolylines();
  clearTemporaryMarks();
  clearStayMarks();

  const rawPts = (track.value?.points ?? []).map((p) => ({ lng: p.lng, lat: p.lat }));

  // **一、实际走过的路（底色）**：一条连续的线。
  //
  // 这是地图上**最要紧的那条线**——它就是「我今天实际走过的路」。
  //
  // 为什么要连成一条：
  //     只画行程段的话，停留和停留之间是**断开的**，
  //     用户看到的是几截孤零零的线，不像一条走过的路。
  //
  // 为什么要洗过再画：
  //     原始点会抖、会飞出去、会因为后台采样变稀。
  //     直接连线 = 一团锯齿 + 几根穿墙的飞线。
  //     洗三遍（去野点 -> 去重 -> 圆角）之后才像人走的。
  //
  // **点它能查**——见 pickTracePoint。
  if (rawPts.length >= 2) {
    drawLine(
      toTuples(buildTrace(rawPts)),
      "#E2572B",
      3,
      false,
      (ll) => pickTracePoint(ll.lng, ll.lat),
      20,
    );
  }

  // **二、停留点**。
  //
  // 「到过的地方」给一个淡色的圈 + HTML 大头针；
  // 「临时停留」只给一个更小的圈——
  //     它多半是路边等个人、等个红灯，
  //     给它一个带标签的大头针，地图上会多出一堆假地点。
  stays.value.forEach((s, i) => {
    drawPoint(s.lng, s.lat, stayKind(s) === "place" ? "stay" : "temporary", () =>
      pickStay(i),
    );
  });

  // **三、行程段**：一根粗的实线。点它就告诉你这段多长、多久。
  //
  // 这一段**优先用贴合到路网的线**（用户点过「贴合到路上」的），
  // 没有就用这段自己的实测点（洗过、平滑）。
  trips.value.forEach((t, i) => {
    const snapped = snappedRoutes.value[t.start];
    const path = snapped
      ? toTuples(snapped)
      : toTuples(buildTrace(t.path.map((p) => ({ lng: p[0], lat: p[1] }))));
    drawLine(
      path,
      activeTrip.value === i ? "#1D4ED8" : "#E2572B",
      snapped ? 6 : 5,
      false,
      () => focusTrip(i),
    );
  });
}

/**
 * 点轨迹线上的某一点。
 *
 * ## 为什么不能直接说「这是某某段」
 *
 * 底色那条线是**一整天**连起来的，
 * 点了它得回答「你点的这儿发生了什么」。
 *
 * 所以先找**离得最近的采集点**，再按那个点落在哪一段里回答：
 *   - 在某段行程里 -> 选中那一段（多长、多久、怎么走的）
 *   - 在某次停留里 -> 选中那一次
 *   - 都不在       -> 是个「正在记」的点，还没走成一段路
 */
function pickTracePoint(lng: number, lat: number) {
  const pts = track.value?.points ?? [];
  if (!pts.length) return;
  let best = 0;
  let bestD = Infinity;
  for (let i = 0; i < pts.length; i++) {
    const d = distanceM({ lng: pts[i].lng, lat: pts[i].lat }, { lng, lat });
    if (d < bestD) {
      bestD = d;
      best = i;
    }
  }
  if (bestD > 250) {
    showToast("这儿还没记到点", "warn");
    return;
  }
  const p = pts[best];
  const t = Date.parse(p.ts);
  const ti = trips.value.findIndex(
    (tr) => t >= Date.parse(tr.start) && t <= Date.parse(tr.end),
  );
  if (ti >= 0) {
    focusTrip(ti);
    return;
  }
  const si = stays.value.findIndex(
    (s) => t >= Date.parse(s.start) && t <= Date.parse(s.end),
  );
  if (si >= 0) {
    pickStay(si);
    return;
  }
  pickedPoint.value = { ts: p.ts, lng: p.lng, lat: p.lat };
  activeTrip.value = -1;
  selected.value = null;
}

/**
 * 点到一条折线的**像素距离**（取每一段的最近点）。
 */
function pixelDistanceToPath(
  px: number,
  py: number,
  path: [number, number][],
): number {
  let best = Infinity;
  for (let i = 0; i < path.length - 1; i++) {
    const [x1, y1] = path[i];
    const [x2, y2] = path[i + 1];
    const dx = x2 - x1;
    const dy = y2 - y1;
    const len2 = dx * dx + dy * dy;
    let t = len2 > 0 ? ((px - x1) * dx + (py - y1) * dy) / len2 : 0;
    t = Math.max(0, Math.min(1, t));
    const cx = x1 + t * dx;
    const cy = y1 + t * dy;
    const d = Math.hypot(px - cx, py - cy);
    if (d < best) best = d;
  }
  return best;
}

/**
 * 地图被点了 -> 看看点中了哪条线。
 *
 * ## 为什么自己算，不靠高德
 *
 * 高德 2.0 的 **Polyline 不派发 click**（实测：同一张图上
 * CircleMarker 的 click 正常触发，Polyline 的 click 根本不进来）。
 * 所以「线可点」这件事，高德没给。
 *
 * 自己算：把点击位置和每条线的顶点都换算成**容器像素**，
 * 取最近的那条。阈值 14 像素——跟手指头的误差差不多。
 *
 * ## 谁优先
 *
 * **后画的优先**（行程段画在底色轨迹线上面），
 * 所以从后往前找，点在重叠处时选行程段。
 */
/** 按下的位置（用来判断「这是一次点击」，不是一次拖动）。 */
let pointerDownAt: { x: number; y: number; t: number } | null = null;

/**
 * 在地图容器上**自己**判定点击。
 *
 * ## 为什么不用地图的 click 事件
 *
 * 高德 2.0 的覆盖物（折线、圆点）画在**地图画布之上的一层**，
 * 鼠标事件会被那一层吃掉。实测同一张图上：
 *   - CircleMarker 的 click 正常触发
 *   - Polyline 的 click 根本不派发
 *   - 有时候连**地图自己的** click 也不派发
 *
 * 完全不可靠。所以改成在**容器 DOM 上**自己判：
 *   按下 -> 抬起，位移不超过 6 像素、时间不超过 0.8 秒 -> 算一次点击。
 *
 * ## 谁优先
 *
 * **后画的优先**（行程段画在底色轨迹线上面），
 * 所以从后往前找，点在重叠处时选行程段。
 */
function onMapPointerDown(e: MouseEvent | TouchEvent) {
  const p = pointOf(e);
  pointerDownAt = p ? { x: p.x, y: p.y, t: Date.now() } : null;
}

function onMapPointerUp(e: MouseEvent | TouchEvent) {
  const down = pointerDownAt;
  pointerDownAt = null;
  if (!down) return;
  const p = pointOf(e);
  if (!p) return;
  // 位移大 -> 是拖动地图，不是点线
  if (Math.hypot(p.x - down.x, p.y - down.y) > 6) return;
  if (Date.now() - down.t > 800) return;
  hitTestAt(p.x, p.y);
}

/** 从鼠标/触摸事件里取出视口坐标。 */
function pointOf(e: MouseEvent | TouchEvent): { x: number; y: number } | null {
  if ("changedTouches" in e && e.changedTouches.length) {
    const t = e.changedTouches[0];
    return { x: t.clientX, y: t.clientY };
  }
  const m = e as MouseEvent;
  if (typeof m.clientX !== "number") return null;
  return { x: m.clientX, y: m.clientY };
}

/**
 * 容器里 (px, py) 这个位置，命中了哪条线？
 *
 * 命中就把那条线的回调叫起来，并把**地理坐标**给它
 * （回调要拿经纬度去找「离得最近的采集点」）。
 */
function hitTestAt(clientX: number, clientY: number): void {
  const el = mapEl.value;
  const map = amap.value;
  if (!el || !map) return;
  const rect = el.getBoundingClientRect();
  const px = clientX - rect.left;
  const py = clientY - rect.top;
  for (let i = polylineHits.length - 1; i >= 0; i--) {
    const item = polylineHits[i];
    let pts: [number, number][];
    try {
      pts = item.path.map(([lng, lat]) => {
        const p = map.lngLatToContainer([lng, lat]);
        return [p.x, p.y] as [number, number];
      });
    } catch {
      continue;
    }
    // 阈值 14 像素——跟手指头的误差差不多
    if (pixelDistanceToPath(px, py, pts) > 14) continue;
    let ll = { lng: 0, lat: 0 };
    try {
      const c = map.containerToLngLat?.([px, py]);
      if (c) ll = c;
    } catch {
      /* 拿不到坐标就算了。 */
    }
    item.handler(ll);
    return;
  }
}
/**
 * 把这一段**贴合到真实路网**上。
 *
 * ## 为什么是用户点才开始
 *
 * 贴合要把**这一段的途经点**发给高德。
 * 自动跑 = 用户的行踪自动出网。
 * 所以由用户主动点触发，而且**只发当前这一段**。
 *
 * 走不了路的（步行/骑行——高德不支持途经点）不给这个入口。
 */
async function snapTripToRoad(i: number) {
  const t = trips.value[i];
  if (!t || snappingTrip.value >= 0) return;
  const mode = effectiveMode(t);
  if (!canSnap(mode as "walk" | "bike" | "car")) {
    showToast("步行和骑行的途经点高德还不支持，只能画实测轨迹", "warn");
    return;
  }
  snappingTrip.value = i;
  showToast("正在按真实路网贴合这一段…", "info");
  try {
    const line = await planViaRoute(
      t.path.map((p) => ({ lng: p[0], lat: p[1] })),
      mode as "walk" | "bike" | "car",
    );
    if (!line) {
      showToast("这条路没算出来（key 没配途经点权限，或者网络不通）", "warn");
      return;
    }
    snappedRoutes.value = { ...snappedRoutes.value, [t.start]: line };
    drawTrack();
    showToast("这一段已经贴到路上了", "success");
  } finally {
    snappingTrip.value = -1;
  }
}

/**
 * 采集点的两种画法。
 *
 * "temporary" 是「临时停留」——
 *     它多半是路边等个人、等个红灯，
 *     所以只给一个很淡的小圈，不给带标签的大头针。
 */
type DotKind = "stay" | "temporary";

/**
 * 画一个点。
 *
 * @param onClick 点这个圈要干什么（停留的圈可点）
 */
function drawPoint(
  lng: number,
  lat: number,
  kind: DotKind,
  onClick?: () => void,
): void {
  const A = amapNs.value;
  const map = amap.value;
  if (!A?.CircleMarker || !map) return;
  try {
    const dot = new A.CircleMarker(
      kind === "stay"
        ? {
            center: [lng, lat],
            radius: 13,
            strokeColor: "#E2572B",
            strokeWeight: 2,
            strokeOpacity: 0.9,
            fillColor: "#F2A07B",
            fillOpacity: 0.32,
            zIndex: 20,
          }
        // 临时停留：小一点、淡一点。
        // 它不是「一个去过的地方」，只是「在这儿停了一下」。
        : {
            center: [lng, lat],
            radius: 7,
            strokeColor: "#E2572B",
            strokeWeight: 1.5,
            strokeOpacity: 0.5,
            fillColor: "#F2A07B",
            fillOpacity: 0.18,
            zIndex: 18,
          },
    );
    dot.setMap?.(map);
    if (onClick) dot.on?.("click", onClick);
    if (kind === "stay") stayMarks.value.push(dot);
    else temporaryMarks.value.push(dot);
  } catch {
    /* 画不上就算了。 */
  }
}

/** 清掉所有临时停留的圈。 */
function clearTemporaryMarks(): void {
  for (const d of temporaryMarks.value) {
    try {
      d.destroy?.();
    } catch {
      /* 忽略。 */
    }
  }
  temporaryMarks.value = [];
}

/** 清掉停留点上的圈。 */
function clearStayMarks(): void {
  for (const d of stayMarks.value) {
    try {
      d.destroy?.();
    } catch {
      /* 忽略。 */
    }
  }
  stayMarks.value = [];
}

/**
 * 算一组经纬度**框进给定像素框**要用的缩放级别。
 *
 * ## 为什么自己算
 *
 * 高德 2.0 的 `setFitView` 有两个坑：
 *   1. 只接受**覆盖物**（有 getBounds 的那些），
 *      传经纬度会抛 `getBounds is not a function`；
 *   2. 就算传对了覆盖物，**也不一定改缩放**（实测传一条线，缩放没动）。
 *
 * 所以自己按 Web 墨卡托算一遍：
 *   在缩放级别 z 上，整个世界宽 256 * 2^z 像素，
 *   经度每 1° 占 256 * 2^z / 360 像素，
 *   纬度要过一遍 Mercator 变形。
 * 二分找到「刚好装下」的最大 z，再留点边距。
 */
function zoomForBounds(
  minLat: number,
  maxLat: number,
  minLon: number,
  maxLon: number,
  widthPx: number,
  heightPx: number,
): number {
  /** 经纬度 -> 某个缩放级别下的世界像素坐标。 */
  const project = (lon: number, lat: number, z: number) => {
    const scale = 256 * Math.pow(2, z);
    const siny = Math.min(Math.max(Math.sin((lat * Math.PI) / 180), -0.9999), 0.9999);
    return {
      x: scale * ((lon + 180) / 360),
      y: scale * (0.5 - Math.log((1 + siny) / (1 - siny)) / (4 * Math.PI)),
    };
  };
  let lo = 2;
  let hi = 19;
  for (let i = 0; i < 24; i++) {
    const z = (lo + hi) / 2;
    const a = project(minLon, maxLat, z);
    const b = project(maxLon, minLat, z);
    const fits =
      Math.abs(b.x - a.x) <= widthPx && Math.abs(b.y - a.y) <= heightPx;
    if (fits) lo = z;
    else hi = z;
  }
  return lo;
}

/**
 * 把镜头对准一组点（并调到刚好装得下）。
 *
 * @param pts 经纬度列表
 */
function fitBoundsToPoints(pts: { lng: number; lat: number }[]): boolean {
  const map = amap.value;
  if (!map || !pts.length) return false;
  let minLon = Infinity;
  let maxLon = -Infinity;
  let minLat = Infinity;
  let maxLat = -Infinity;
  for (const p of pts) {
    if (p.lng < minLon) minLon = p.lng;
    if (p.lng > maxLon) maxLon = p.lng;
    if (p.lat < minLat) minLat = p.lat;
    if (p.lat > maxLat) maxLat = p.lat;
  }
  try {
    const el = mapEl.value;
    const w = (el?.clientWidth ?? 360) - 56;
    const h = (el?.clientHeight ?? 300) - 56;
    const zoom = zoomForBounds(minLat, maxLat, minLon, maxLon, w, h);
    map.setZoom?.(zoom);
    map.setCenter?.([(minLon + maxLon) / 2, (minLat + maxLat) / 2]);
    // 贴纸位置是算出来的，得自己顶一下才会重画。
    mapTick.value++;
    return true;
  } catch {
    return false;
  }
}

/**
 * 把镜头框到**今天走过的所有路**上。
 *
 * ## 为什么需要这个按钮
 *
 * 默认镜头是对着**人**的（用户要求的：自动校正到用户所在地）。
 * 但人一动，镜头就跟着走，历史轨迹就跑到画面外了——
 * 「今天的记录」看不到，等于没有记录。
 *
 * 所以给一个专门的入口：想看全貌的时候一键框住。
 */
function fitViewToTrack(): boolean {
  const pts: { lng: number; lat: number }[] = [];
  for (const s of stays.value) pts.push({ lng: s.lng, lat: s.lat });
  for (const t of trips.value) {
    for (const p of t.path) pts.push({ lng: p[0], lat: p[1] });
  }
  if (myPos.value) pts.push({ lng: myPos.value.lng, lat: myPos.value.lat });
  return fitBoundsToPoints(pts);
}

// --------------------------------------------------------------------------
// 约会模式
// --------------------------------------------------------------------------

/**
 * 约会模式下的位置互报。
 *
 * 每 30 秒一轮：
 *   1. 把我的位置报上去（中转站会降精度后转给 TA）
 *   2. 取 TA 的位置
 *
 * ## 为什么是 30 秒
 *
 * 位置会过期（默认 120 秒），所以刷新不能太慢；
 * 但也没必要更快——走路一分钟也才走几十米，
 * 而每次上报都要过一次网络。
 *
 * ## 取不到怎么办
 *
 * **什么都不显示，也不报错**——
 * 服务端要求「有开着的约会窗口」，没有就取不到。
 * 那本来就不是错误状态。
 */
let liveTimer: number | null = null;

async function syncLivePositions() {
  if (!dateMode.value || !myPos.value) return;
  try {
    // 我的位置报上去。
    await uploadMyPosition({
      lat: myPos.value.lat,
      lng: myPos.value.lng,
      accuracy: myPos.value.accuracy,
      at: new Date().toISOString(),
    });
  } catch {
    /* 传不上就传不上，不打扰用户。 */
  }
  try {
    const b = await currentBinding();
    const peerId = b?.peer?.account_id ?? "";
    peerName.value = b?.peer?.name ?? "";
    if (!peerId) return;
    const v = await fetchPeerPosition(peerId);
    const p = v?.position;
    if (p && typeof p.lat === "number" && typeof p.lng === "number") {
      const changed =
        !peerPos.value ||
        peerPos.value.lng !== p.lng ||
        peerPos.value.lat !== p.lat;
      peerPos.value = { lng: p.lng, lat: p.lat, stale: !!v?.stale };
      // 位置变了就重新框一下镜头（两个人的画面都要在）。
      if (changed) fitViewToPeople();
    }
  } catch {
    /* 取不到就取不到。 */
  }
}

function startLiveSync() {
  stopLiveSync();
  void syncLivePositions();
  liveTimer = window.setInterval(() => void syncLivePositions(), 30_000);
}

function stopLiveSync() {
  if (liveTimer !== null) {
    window.clearInterval(liveTimer);
    liveTimer = null;
  }
  peerPos.value = null;
}

async function toggleDateMode() {
  // **约会模式要有绑定对象**——
  // 约会模式的意义是「两个人在哪」，一个人没有对象可约。
  if (!dateMode.value && !hasPartner.value) {
    showToast("约会模式要两个人才能开 —— 先去配一把椅子", "warn");
    return;
  }
  dateMode.value = !dateMode.value;
  if (dateMode.value) {
    await loadDateMode();
    startLiveSync();
    showToast("约会模式已开启", "success");
  } else {
    stopLiveSync();
    showToast("约会模式已关闭", "info");
  }
}

async function loadDateMode() {
  const c = await ensureClient();
  if (!c) return;
  try {
    const dm = await c.dateMode();
    dateModeSession.value = dm
      ? { id: String(dm.id ?? ""), start: String(dm.start ?? ""), minutes: Number(dm.minutes ?? 0) }
      : null;
  } catch {
    dateModeSession.value = null;
  }
}

async function startDateMode() {
  const c = await ensureClient();
  if (!c) {
    showToast("设备域还没起来", "error");
    return;
  }
  try {
    const r = await c.startDateMode();
    if (r) {
      await loadDateMode();
      showToast("这一场约会开始了", "success");
    } else {
      showToast("约会模式没开起来", "error");
    }
  } catch (err) {
    showToast(`没开起来：${(err as Error).message}`, "error");
  }
}

async function endDateMode() {
  const c = await ensureClient();
  if (!c) return;
  try {
    await c.endDateMode();
    await loadDateMode();
    showToast("结束了。权限正在还原", "info");
  } catch (err) {
    showToast(`没结束掉：${(err as Error).message}`, "error");
  }
}

// --------------------------------------------------------------------------
// 数据
// --------------------------------------------------------------------------

let client: EngineClient | null = null;

async function ensureClient(): Promise<EngineClient | null> {
  if (client) return client;
  const cfg = await engineConfig();
  if (!cfg) return null;
  client = new EngineClient(cfg.baseUrl, cfg.token);
  return client;
}

/** 拉今天的轨迹。 */
async function loadTrack() {
  const c = await ensureClient();
  if (!c) return;
  try {
    track.value = await c.observationTrack();
    drawTrack();
    // 取名是**锦上添花**，慢一点没关系，不能挡住轨迹显示。
    void loadPlaceNames();
  } catch {
    track.value = null;
  }
}

onMounted(async () => {
  void initMap();
  void refreshPermission();
  void loadTrack();

  try {
    const b = await currentBinding();
    hasPartner.value = !!b?.bound;
  } catch {
    hasPartner.value = false;
  }
});

onUnmounted(() => {
  stopLiveSync();
  clearTemporaryMarks();
  clearStayMarks();
  clearPolylines();
  try {
    amap.value?.destroy();
  } catch {
    /* 忽略。 */
  }
});
</script>

<template>
  <div class="kraft-workbench relative flex h-[100dvh] w-full flex-col overflow-hidden inset-top inset-bottom">
    <div class="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
      <div class="absolute -left-4 top-20 h-5 w-24 -rotate-12 bg-cream-card/20" />
      <div class="absolute -right-5 bottom-32 h-5 w-28 rotate-12 bg-cream-card/20" />
    </div>

    <!-- 固定顶部剪纸导航 + 约会模式切换 -->
    <header class="relative z-20 flex shrink-0 items-center justify-between gap-2 px-4 pb-2 pt-5">
      <div class="flex items-center gap-1" aria-label="足迹地图">
        <span
          class="paper-shadow-sm -rotate-2 bg-cream-card px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >足</span
        >
        <span
          class="paper-shadow-sm rotate-2 bg-card-yellow px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >迹</span
        >
        <span
          class="paper-shadow-sm -rotate-1 bg-card-blue px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >地</span
        >
        <span
          class="paper-shadow-sm rotate-2 bg-card-pink px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >图</span
        >
      </div>

      <button
        type="button"
        :aria-pressed="dateMode"
        class="paper-btn-tag paper-shadow-sm rotate-1 flex items-center gap-1.5 bg-card-pink px-3 py-1 text-[11px] font-medium text-ink-charcoal"
        @click="toggleDateMode"
      >
        <span
          class="h-2 w-2 rounded-full"
          :class="dateMode ? 'bg-card-rose' : 'bg-ink-charcoal/40'"
        />
        <span>约会模式：{{ dateMode ? "开" : "关" }}</span>
      </button>
    </header>

    <main class="relative z-10 flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-4 py-2 no-scrollbar">
      <!-- 筛选条 + 今日概览 -->
      <div class="flex items-center justify-between gap-2">
        <div class="flex items-center gap-1.5">
          <button
            v-for="f in FILTERS"
            :key="f"
            type="button"
            class="map-filter paper-btn-tag paper-shadow-sm px-2.5 py-1 text-[11px]"
            :class="
              filter === f
                ? '-rotate-1 bg-card-yellow font-medium text-ink-charcoal'
                : 'rotate-1 bg-cream-card text-pencil-gray'
            "
            @click="filter = f"
          >
            {{ f }}
          </button>
        </div>
        <span class="washi-tape px-2 py-0.5 text-[10px] text-ink-charcoal">{{ todaySummary }}</span>
      </div>

      <!--
        今天记了什么。

        为什么要有这一条：
            之前用户看到的是「今天还没有留下停留点」——
            听着像「什么都没记」，其实**一直在记**，只是还没凑成停留点。
            摆出「已记 N 个点」，用户就知道 App 在干活。
      -->
      <div
        v-if="pointCount || stays.length || trips.length"
        class="flex items-center gap-3 px-1"
      >
        <span class="text-[11px] text-ink-charcoal/70">
          已记 <b class="tabular-nums text-ink-charcoal">{{ pointCount }}</b> 个点
        </span>
        <span class="text-[11px] text-ink-charcoal/70">
          <b class="tabular-nums text-ink-charcoal">{{ placeCount }}</b> 处
        </span>
        <span v-if="temporaryCount" class="text-[11px] text-ink-charcoal/70">
          <b class="tabular-nums text-ink-charcoal">{{ temporaryCount }}</b> 次临时停留
        </span>
        <span class="text-[11px] text-ink-charcoal/70">
          <b class="tabular-nums text-ink-charcoal">{{ trips.length }}</b> 段行程
        </span>
        <span v-if="lastPointAt" class="text-[10px] text-pencil-gray">
          最后一条 {{ lastPointAt }}
        </span>
      </div>

      <!--
        出行方式：每种各花了多久。

        「坐车」不细分开车还是公交——**速度分不出来**，
        分不出来就不猜（见引擎那边 MODE_LABELS）。
      -->
      <div v-if="modeSummary.length" class="flex flex-wrap items-center gap-2 px-1">
        <span
          v-for="m in modeSummary"
          :key="m.mode"
          class="flex items-center gap-1 text-[11px] text-ink-charcoal/70"
        >
          <span aria-hidden="true">{{ MODE_ICON[m.mode] ?? "•" }}</span>
          {{ MODE_NAME[m.mode] ?? "出行方式不明" }}
          <b class="tabular-nums text-ink-charcoal">{{ m.minutes }}</b>分
        </span>
      </div>

      <!--
        定位权限的提示：**一行小字**，不占地方。

        ## 为什么不做成一张卡片

        之前做成了一个大卡片（带按钮），测试时用户第一眼就看见它——
        但它只是个「提醒」：权限已经是用户自己的事了，
        我们没资格用一个卡片占掉半屏。

        所以：小字，写清楚怎么做就行。缺权限时也只给一个文字入口。
      -->
      <div
        v-if="locPerm !== 'granted' || !backgroundLocation"
        class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 px-1"
      >
        <span class="text-[10px] leading-snug text-pencil-gray">
          <template v-if="locPerm !== 'granted'">
            定位没开，足迹就记不了
          </template>
          <template v-else-if="!backgroundLocation">
            若需要保持位置记录，请将位置权限设为始终允许
          </template>
          <template v-else-if="!notificationAllowed">
            后台记录要靠通知权限
          </template>
        </span>
        <button
          v-if="locPerm === 'prompt'"
          type="button"
          class="shrink-0 text-[10px] text-ink-charcoal underline"
          @click="askLocation"
        >
          打开定位权限
        </button>
        <button
          v-else-if="locPerm === 'denied'"
          type="button"
          class="shrink-0 text-[10px] text-ink-charcoal underline"
          @click="openAppSettings"
        >
          去系统设置里开
        </button>
        <button
          v-else-if="!backgroundLocation"
          type="button"
          class="shrink-0 text-[10px] text-ink-charcoal underline"
          @click="askBackgroundLocation"
        >
          怎么改
        </button>
        <button
          v-else-if="!notificationAllowed"
          type="button"
          class="shrink-0 text-[10px] text-ink-charcoal underline"
          @click="askNotification"
        >
          允许通知
        </button>
        <button
          v-if="serviceRunning"
          type="button"
          class="shrink-0 text-[10px] text-pencil-gray underline"
          @click="stopCollecting"
        >
          停止记录
        </button>
      </div>

      <!-- 装进剪纸相框里的地图 -->
      <section
        class="sticker-wobble torn-scrap-1 paper-shadow-md relative bg-cream-card p-2.5"
      >
        <span class="washi-tape absolute -top-1.5 left-8 z-20 h-3 w-8 -rotate-6" aria-hidden="true" />
        <span class="washi-tape absolute -top-1.5 right-8 z-20 h-3 w-8 rotate-6" aria-hidden="true" />

        <!--
          真地图。

          **容器不能用 v-show 藏起来**——display:none 时容器尺寸是 0，
          地图初始化拿到的宽高都是 0，坐标换算（lngLatToContainer）全错，
          贴纸就会飞到地图外面去。
          所以容器始终占位，纸片示意改成盖在上面。

          ## 为什么外面还要包一层

          贴纸（「我在这儿」、停留点的图钉）是用
          `lngLatToContainer()` 算出来的**像素坐标**，
          而那个坐标是相对**地图容器**的。
          之前贴纸是地图容器的**兄弟节点**，
          定位基准变成了外层的相框 —— 差个内边距还能忍，
          但坐标跑到相框外面时，贴纸就飘到地图**上边**去了
          （用户会看到一枚图钉悬在地图外）。
          现在把贴纸挪进一个跟地图**完全重合**的框里，坐标才准。
        -->
        <div class="relative h-[300px] w-full">
          <div
            ref="mapEl"
            class="absolute inset-0 overflow-hidden border border-dashed border-ink-charcoal/20"
          ></div>

        <!-- 纸片示意（地图加载中、或加载不了时顶上来） -->
        <div
          v-if="!mapReady"
          class="absolute inset-0 overflow-hidden border border-dashed border-ink-charcoal/20"
          style="background-color: #f4f5f6"
        >
          <svg
            class="pointer-events-none absolute inset-0 h-full w-full"
            viewBox="0 0 340 300"
            fill="none"
            aria-hidden="true"
          >
            <path
              d="M-10 240 C75 220, 145 265, 225 240 C280 220, 320 240, 355 230 L355 280 C305 290, 250 270, 190 288 C115 304, 55 265, -10 282 Z"
              fill="#DCE9F5"
            />
            <path d="M0 80H340M0 170H340M92 0V300M232 0V300" stroke="#E3E6EA" stroke-width="5" />
            <path d="M40 0L140 300M295 0L245 300" stroke="#E8EAEE" stroke-width="3" />
          </svg>

          <span
            class="paper-shadow-sm pointer-events-none absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 bg-cream-card/95 px-2 py-1 font-hand text-[11px] text-ink-charcoal"
            >{{ mapFallbackText }}</span
          >
        </div>

        <!--
          「我在这儿」。

          **要显眼**——之前那个 16px 的小蓝点在真实底图上根本看不见。
          现在是：一圈扩散的蓝晕 + 一个深蓝实心点 + 白边。
        -->
        <div
          v-if="myPos"
          class="pointer-events-none absolute z-30 -translate-x-1/2 -translate-y-1/2"
          :style="myPosStyle()"
        >
          <span class="relative flex h-12 w-12 items-center justify-center" aria-hidden="true">
            <span class="pin-halo absolute h-12 w-12 rounded-full bg-blue-500/50" />
            <span
              class="relative h-5 w-5 rounded-full border-[3px] border-white bg-[#1D4ED8] shadow-[0_2px_8px_rgba(0,0,0,0.5)]"
            />
          </span>
        </div>

        <!--
          对方（TA）。约会模式才有。

          跟「我在这儿」区分开：一个深蓝实心点，一个粉色描边的心形。
        -->
        <div
          v-if="peerPos"
          class="pointer-events-none absolute z-30 -translate-x-1/2 -translate-y-1/2"
          :style="peerStyle()"
        >
          <span class="relative flex h-9 w-9 items-center justify-center" aria-hidden="true">
            <span
              class="absolute h-9 w-9 rounded-full bg-[#EC4899]/45"
              :class="peerPos.stale ? 'opacity-30' : ''"
            />
            <svg class="relative h-5 w-5 drop-shadow-[0_2px_4px_rgba(0,0,0,0.35)]" viewBox="0 0 24 24" fill="#EC4899">
              <path
                d="M12 21s-7.5-4.7-9.4-9.2C1 8.1 3.4 4.5 7 4.5c2 0 3.7 1.1 5 2.9 1.3-1.8 3-2.9 5-2.9 3.6 0 6 3.6 4.4 7.3C19.5 16.3 12 21 12 21z"
              />
            </svg>
          </span>
        </div>

        <!-- 停留点：珊瑚色大头针，明显到不会看漏 -->
        <button
          v-for="p in visiblePins"
          :key="p.key"
          type="button"
          class="map-pin absolute z-20 flex -translate-x-1/2 -translate-y-full flex-col items-center"
          :style="pinStyle(p)"
          :aria-label="`${p.title}，${p.note}`"
          @click="pick(p)"
        >
          <span class="relative flex flex-col items-center">
            <svg
              class="h-8 w-8 drop-shadow-[0_2px_4px_rgba(0,0,0,0.35)]"
              viewBox="0 0 24 32"
              aria-hidden="true"
            >
              <path
                d="M12 1C5.9 1 1 5.9 1 12c0 8.4 11 19 11 19s11-10.6 11-19c0-6.1-4.9-11-11-11z"
                fill="#E2572B"
                stroke="#FFFFFF"
                stroke-width="2"
              />
              <circle cx="12" cy="12" r="4.2" fill="#FFFFFF" />
            </svg>
            <span
              class="paper-shadow-sm -mt-1 max-w-[110px] truncate bg-cream-card px-1.5 py-0.5 text-[10px] font-medium leading-none text-ink-charcoal"
              >{{ p.title }}</span
            >
          </span>
        </button>

        <!--
          右下角：一个「回到定位」，一个「看足迹」。

            - 放大/缩小去掉（手机可以直接双指缩放，那是地图的基本操作）；
            - 定位按钮放大 —— 之前 h-7 w-7 在手机上根本点不准；
            - 「看足迹」把镜头框到今天走过的所有路上。
              镜头默认是跟着人走的，人一动历史就出画了，
              想看全貌得有个专门的入口。
        -->
        <div class="absolute bottom-4 right-3 z-30 flex flex-col items-end gap-2">
          <button
            type="button"
            aria-label="看今天走过的所有路"
            class="flex h-10 w-10 items-center justify-center rounded-full border-[3px] border-white bg-card-blue text-[16px] font-bold text-ink-charcoal shadow-[0_4px_10px_rgba(0,0,0,0.35)]"
            @click="fitViewToTrack"
          >
            ⌖
          </button>
          <button
            type="button"
            aria-label="回到定位"
            :disabled="locating"
            class="flex h-12 w-12 items-center justify-center rounded-full border-[3px] border-white bg-card-coral text-[20px] font-bold text-neutral-950 shadow-[0_4px_10px_rgba(0,0,0,0.35)] disabled:opacity-60"
            @click="locate"
          >
            <span v-if="!locating">◎</span>
            <span v-else class="text-[13px]">…</span>
          </button>
        </div>
        </div>
      </section>

      <!--
        选中的一条（停留点 / 行程段）。

        为什么要有这张卡：
            用户点地图上的东西，是为了**看到值**——
            这段多长、多久、什么时候。
            只有一根线是不够的。
      -->
      <section
        v-if="detail"
        class="torn-scrap-1 paper-shadow-md flex flex-col gap-1 bg-card-blue/70 p-3"
      >
        <div class="flex items-center justify-between gap-2">
          <span class="min-w-0 flex-1 truncate text-[13px] font-medium text-ink-charcoal">
            {{ detail.title }}
          </span>
          <button
            type="button"
            class="paper-btn-tag shrink-0 text-[11px] text-ink-charcoal/70"
            @click="selected = null; activeTrip = -1; pickedPoint = null"
          >
            收起
          </button>
        </div>
        <p
          v-for="(line, i) in detail.lines"
          :key="i"
          class="font-hand text-[12px] leading-snug text-ink-charcoal/85"
        >
          {{ line }}
        </p>

        <!--
          「贴合到路上」。

          ## 为什么是按钮，不是自动

          贴合要把**这一段的途经点**发给高德。
          自动跑 = 用户的行踪自动出网。
          所以由用户主动点触发，而且**只发当前这一段**。

          ## 为什么只有坐车有

          实测高德**只有驾车**的路径规划支持途经点，
          步行/骑行的途经点要么被静默忽略、要么没权限
          （见 engine/route.ts 的实测记录）。
          走不了路的就别摆这个按钮——摆一个点下去没反应更气人。
        -->
        <button
          v-if="detail.snap && !detail.snapped"
          type="button"
          class="torn-strip paper-shadow-sm mt-1 self-start bg-card-coral px-3 py-1 text-[11px] font-medium text-neutral-950 disabled:opacity-60"
          :disabled="snappingTrip >= 0"
          @click="snapTripToRoad(activeTrip)"
        >
          {{ snappingTrip >= 0 ? "正在贴合…" : "贴合到真实路网" }}
        </button>
        <p
          v-else-if="detail.snap && detail.snapped"
          class="font-hand text-[10px] text-pencil-gray"
        >
          这段已经按真实路网画了（走的不是直线，是路）。
        </p>
      </section>

      <!--
        今天待过的地方。

        ## 为什么必须有这个列表

        之前停留点只以「地图上的图钉」出现——
        用户说了「停留点记录了，但没显示出来」。
        图钉能看见位置，看不见**待了多久**，
        所以这里摆成列表：一个地方待了多长时间、什么时候。
      -->
      <section
        v-if="stays.length"
        class="sticker-wobble torn-scrap-1 paper-shadow-md flex flex-col gap-2 bg-cream-card p-3.5"
      >
        <div class="flex items-center justify-between gap-2">
          <span class="text-[13px] font-medium text-ink-charcoal">今天待过的地方</span>
          <span class="paper-shadow-sm bg-card-pink px-2 py-0.5 text-[10px] text-ink-charcoal">
            {{ placeCount }} 处<template v-if="temporaryCount">
              · {{ temporaryCount }} 次临时</template
            >
          </span>
        </div>
        <ul class="flex flex-col gap-1.5">
          <li v-for="(s, i) in stays" :key="i">
            <button
              type="button"
              class="paper-btn-tag flex w-full items-center gap-2 px-2.5 py-1.5 text-left"
              :class="[
                selected?.key === `stay-${i}` ? 'bg-card-coral/85' : 'bg-cream-card',
                stayKind(s) === 'temporary' ? 'opacity-70' : '',
              ]"
              @click="pickStay(i)"
            >
              <span
                class="flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[12px]"
                :class="stayKind(s) === 'temporary' ? 'bg-ink-charcoal/10' : 'bg-card-yellow'"
                aria-hidden="true"
              >{{ stayKind(s) === "temporary" ? "⏸" : "⏱" }}</span>
              <span class="min-w-0 flex-1">
                <span class="block truncate text-[11px] font-medium text-ink-charcoal">
                  {{
                    stayKind(s) === "temporary"
                      ? `临时停了 ${s.minutes} 分钟`
                      : formatDuration(s.minutes)
                  }}
                </span>
                <span class="block truncate text-[10px] text-pencil-gray">
                  {{ formatClock(s.start) }} → {{ formatClock(s.end) }} ·
                  {{ s.anchor || placeName(s.lng, s.lat) }}
                </span>
              </span>
              <span
                v-if="stayKind(s) === 'temporary'"
                class="paper-shadow-sm shrink-0 bg-ink-charcoal/10 px-1.5 py-0.5 text-[10px] text-ink-charcoal/70"
                >临时</span
              >
            </button>
          </li>
        </ul>
        <!-- 按地方归总：一处待了多久，一眼看到。 -->
        <p v-if="staySummary.length > 1" class="px-0.5 text-[10px] text-pencil-gray">
          合计待了
          <span v-for="(s, i) in staySummary" :key="s.place">
            <template v-if="i > 0"> · </template>
            {{ s.place }}
            <b class="tabular-nums text-ink-charcoal">{{ formatDuration(s.minutes) }}</b>
          </span>
        </p>
      </section>

      <!--
        算一条路：**次要入口**，默认收起来。

        为什么要留着它：
            它算的是「从**现在**到某个地方怎么走」——
            跟「今天实际走了哪些路」不是一回事。
            约会的时候要用（「约在哪，怎么过去」）。

        为什么不摆主位：
            用户打开地图页想看的是**自己的记录**（停留点、行程、方式），
            算路是偶尔才用的工具。
      -->
      <section
        class="sticker-wobble torn-scrap-2 paper-shadow-md flex flex-col gap-2.5 bg-cream-card p-3.5"
      >
        <button
          type="button"
          class="flex items-center justify-between gap-2"
          @click="routePanelOpen = !routePanelOpen"
        >
          <span class="text-[13px] font-medium text-ink-charcoal">算一条路</span>
          <span class="paper-shadow-sm bg-card-blue px-2 py-0.5 text-[10px] text-ink-charcoal">
            {{ routePanelOpen ? "收起 ▲" : "现在去某个地方 ▼" }}
          </span>
        </button>

        <template v-if="routePanelOpen">
        <div class="flex items-center justify-between gap-2">
          <span class="text-[12px] text-ink-charcoal">搜个地方</span>
          <span class="paper-shadow-sm bg-card-blue px-2 py-0.5 text-[10px] text-ink-charcoal">
            按{{ ROUTE_MODE_NAME[routeMode] }}规划（自动选的）
          </span>
        </div>

        <div class="flex items-center gap-2">
          <input
            v-model="placeKeyword"
            type="search"
            placeholder="找个地方（咖啡馆 / 地铁站 / 餐厅）"
            class="paper-input min-w-0 flex-1 px-3 py-2 font-hand text-[13px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
            @keyup.enter="searchPlaces"
          />
          <button
            type="button"
            :disabled="searching"
            class="torn-strip paper-shadow-sm shrink-0 bg-card-coral px-3 py-2 text-[11px] font-medium text-neutral-950 disabled:opacity-60"
            @click="searchPlaces"
          >
            {{ searching ? "找着…" : "找" }}
          </button>
        </div>

        <!-- 搜出来的候选地点 -->
        <ul v-if="places.length" class="flex flex-col gap-1.5">
          <li v-for="poi in places" :key="poi.id">
            <button
              type="button"
              class="paper-btn-tag paper-shadow-sm flex w-full items-center gap-2 bg-card-yellow/70 px-2.5 py-1.5 text-left"
              @click="choosePlace(poi)"
            >
              <span class="min-w-0 flex-1">
                <span class="block truncate text-[12px] font-medium text-ink-charcoal">{{ poi.name }}</span>
                <span class="block truncate text-[10px] text-pencil-gray">{{ poi.address }}</span>
              </span>
              <span class="shrink-0 text-[10px] text-ink-charcoal/70">算路</span>
            </button>
          </li>
        </ul>
        <p v-else-if="noResult" class="font-hand text-[12px] text-pencil-gray">
          附近没找到这个地方。换个词试试，或者先定位一下（找周边会准一些）。
        </p>

        <!-- 算出来的路线 -->
        <div v-if="routeLegs.length" class="flex flex-col gap-2">
          <div
            class="torn-scrap-1 paper-shadow-sm flex items-center justify-between gap-2 bg-card-blue/70 px-3 py-2"
          >
            <span class="min-w-0 flex-1">
              <span class="block truncate text-[12px] font-medium text-ink-charcoal">{{ routeInfo }}</span>
              <span class="block text-[10px] text-pencil-gray">
                按{{ ROUTE_MODE_NAME[routeMode] }}规划（自动选的）
              </span>
            </span>
            <button
              type="button"
              class="paper-btn-tag shrink-0 whitespace-nowrap text-[11px] text-ink-charcoal/70"
              @click="clearRoute"
            >
              收起
            </button>
          </div>
          <ul class="flex flex-col gap-1">
            <li v-for="(leg, i) in routeLegs" :key="i">
              <button
                type="button"
                class="paper-btn-tag flex w-full items-center gap-2 px-2.5 py-1.5 text-left"
                :class="activeLeg === i ? 'bg-card-coral/85' : 'bg-cream-card'"
                @click="focusLeg(i)"
              >
                <span
                  class="flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] font-bold"
                  :class="
                    leg.isMetro
                      ? 'bg-[#1D4ED8] text-white'
                      : leg.transit
                        ? 'bg-card-coral text-neutral-950'
                        : 'bg-ink-charcoal/15 text-ink-charcoal'
                  "
                  :title="leg.isMetro ? '这一段坐地铁' : leg.transit ? '这一段坐公交' : '走路'"
                >
                  {{ leg.isMetro ? "铁" : leg.transit ? "车" : i + 1 }}
                </span>
                <span class="min-w-0 flex-1">
                  <span class="block truncate text-[11px] text-ink-charcoal">
                    {{ leg.transit || leg.instruction || "走一段" }}
                  </span>
                  <span v-if="leg.transit" class="block text-[10px] text-pencil-gray">
                    {{ leg.isMetro ? "坐地铁" : "坐公交" }}
                  </span>
                </span>
                <span class="shrink-0 text-[11px] font-medium text-ink-charcoal">
                  {{ leg.distance }}m · {{ leg.minutes }}分
                </span>
              </button>
            </li>
          </ul>
        </div>
        </template>
      </section>

      <!--
        今天走过的路（真实数据）。

        **点一下某一段** -> 地图上高亮它，右边（这里）显示这段多长、多久。
      -->
      <section
        v-if="trips.length"
        class="sticker-wobble torn-scrap-1 paper-shadow-md flex flex-col gap-2.5 bg-cream-card p-3.5"
      >
        <div class="flex items-center justify-between gap-2">
          <span class="text-[13px] font-medium text-ink-charcoal">今天走过的路</span>
          <span class="paper-shadow-sm bg-card-yellow px-2 py-0.5 text-[10px] text-ink-charcoal">
            {{ trips.length }} 段
          </span>
        </div>
        <ul class="flex flex-col gap-1">
          <li v-for="(t, i) in trips" :key="i">
            <button
              type="button"
              class="paper-btn-tag flex w-full items-center gap-2 px-2.5 py-1.5 text-left"
              :class="activeTrip === i ? 'bg-card-coral/85' : 'bg-card-blue/55'"
              @click="focusTrip(i)"
            >
              <span
                class="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-cream-card text-[12px]"
                aria-hidden="true"
              >{{ MODE_ICON[effectiveMode(t)] ?? "•" }}</span>
              <span class="min-w-0 flex-1">
                <span class="block truncate text-[11px] font-medium text-ink-charcoal">
                  {{ tripTitle(t) }}
                </span>
                <span class="block text-[10px] text-pencil-gray">
                  {{ MODE_NAME[effectiveMode(t)] ?? "出行方式不明" }} · {{ t.minutes }} 分钟 ·
                  {{ formatDistance(t.distance_m) }}
                  <template v-if="t.estimated"> · 估算</template>
                </span>
              </span>
            </button>
          </li>
        </ul>
      </section>

      <!--
        没有足迹的时候说清楚为什么。

        **不要拿编的地点顶上**——那是用户没去过的地方。

        放在地图框**外面**：放里面会盖住高德的版权署名。
      -->
      <section
        v-if="!stays.length && !trips.length"
        class="sticker-wobble torn-scrap-1 paper-shadow-sm flex flex-col gap-1.5 bg-cream-card p-3.5"
      >
        <span class="text-[13px] font-medium text-ink-charcoal">
          {{
            (track?.points.length ?? 0) > 0
              ? "还在记 —— 停留点要等够 8 分钟"
              : locPerm === "granted"
                ? "今天还没有留下停留点"
                : "还没有足迹"
          }}
        </span>
        <span class="font-hand text-[12px] leading-snug text-pencil-gray">
          {{
            (track?.points.length ?? 0) > 0
              ? `已经记了 ${track?.points.length} 个点。移动满 200 米、走过 1 分钟，才算一段行程。`
              : locPerm === "granted"
                ? "待够 8 分钟、圈子不超过 150 米，才会记下一个停留点。"
                : "先在上面把定位权限打开"
          }}
        </span>
      </section>

      <!-- 约会模式专属面板（**只放真实数据**） -->
      <section
        v-if="dateMode"
        class="torn-scrap-1 paper-shadow-md -rotate-1 flex flex-col gap-2 bg-card-pink p-3"
      >
        <div class="flex items-center justify-between gap-2">
          <span class="text-[12px] font-medium text-ink-charcoal">约会模式</span>
          <span class="paper-shadow-sm bg-cream-card px-2 py-0.5 text-[10px] text-ink-charcoal">
            {{ hasPartner ? "已连线" : "没有对象" }}
          </span>
        </div>
        <p class="font-hand text-[12px] leading-snug text-ink-charcoal">
          {{
            hasPartner
              ? dateModeSession
                ? `这一场约会从 ${dateModeSession.start} 开始，约定 ${dateModeSession.minutes} 分钟。`
                : "还没开始这一场。点下面开始，两边都能看见。"
              : "约会模式是两个人用的。先去「我的」配一把椅子。"
          }}
        </p>
        <p
          v-if="peerPos"
          class="font-hand text-[12px] leading-snug text-ink-charcoal"
        >
          {{
            peerName
              ? `${peerName} 在地图上那个粉点上${
                  peerPos.stale ? "（位置有点旧了）" : ""
                }`
              : "对方在地图上那个粉点上"
          }}
        </p>
        <div class="flex items-center justify-end gap-2">
          <button
            v-if="hasPartner && !dateModeSession"
            type="button"
            class="torn-strip paper-shadow-sm shrink-0 bg-card-coral px-3 py-1 text-[11px] font-medium text-neutral-950"
            @click="startDateMode"
          >
            开始这一场
          </button>
          <button
            v-else-if="dateModeSession"
            type="button"
            class="torn-strip paper-shadow-sm shrink-0 bg-cream-card px-3 py-1 text-[11px] font-medium text-ink-charcoal"
            @click="endDateMode"
          >
            结束
          </button>
        </div>
      </section>

      <p class="px-1 text-[10px] text-pencil-gray">
        点位只在本机算——原始坐标不上云，设备域给的是聚合值。
      </p>
    </main>

    <BottomNav active="map" @change="(k) => emit('change', k)" />
  </div>
</template>
