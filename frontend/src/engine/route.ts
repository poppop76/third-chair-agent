// -*- coding: utf-8 -*-
/**
 * 把「实际走过的路」**贴合到真实路网**上。
 *
 * ## 为什么需要这一步
 *
 * GPS 采样是离散的——两点之间画直线，路上拐个弯、
 * 穿过个小区口，线就穿墙了。用户看到的不是「他走过的路」，
 * 是一堆折线。
 *
 * 路径规划能把这些点当成**途经点**，算出一条真正走在路上的线。
 *
 * ## 高德的能力边界（2026-12-08 实测）
 *
 *   端点                       途经点
 *   -------------------------  ---------------------------------
 *   v3 direction/driving       ✅ 生效（**分号**分隔，不是竖线）
 *   v5 direction/driving       ✅ 生效
 *   v3 direction/walking       ❌ **静默忽略**（返回的还是首尾那条线）
 *   v5 direction/walking       ❌ HAVE_NO_PERMISSION
 *   v5 direction/bicycling     ❌ HAVE_NO_PERMISSION
 *
 * 所以**只有坐车**（驾车路网）能贴合。
 * 步行/骑行拿回来的只是首尾两点之间的规划线——
 * 那不是用户走的那条路，拿来画等于骗人。宁可画实测轨迹。
 *
 * ## 隐私
 *
 * 这个函数会把**这一段**的途经点发给高德。
 * 所以它**不是自动跑的**——由用户点「贴合到路上」才触发，
 * 而且只发**当前这一段**，不是整天的轨迹。
 */
import { amapWebKey } from "./amap";
import { thinPoints, type LatLng } from "./trace";

/** 能贴合路网的出行方式。 */
export type SnapMode = "walk" | "bike" | "car";

/** 高德一次最多接受多少个途经点（超了会拒绝）。 */
const MAX_WAYPOINTS = 12;

/**
 * 坐车走的就是车行道——公交也一样。
 *
 * 所以「坐车」和「坐公交」都用**驾车路网**去贴合：
 * 公交车开的就是机动车道，路径规划给驾车路线基本就是公交的走法。
 */
function planningMode(mode: SnapMode): "driving" | "walking" | "bicycling" | null {
  if (mode === "car") return "driving";
  // 步行/骑行：高德不支持途经点 -> 贴不了
  if (mode === "walk") return null;
  if (mode === "bike") return null;
  return null;
}

/** 高德返回的 polyline 是一串 "lng,lat;lng,lat"。 */
function parsePolyline(poly: string): LatLng[] {
  const out: LatLng[] = [];
  for (const seg of poly.split(";")) {
    if (!seg) continue;
    const parts = seg.split(",");
    const lng = Number(parts[0]);
    const lat = Number(parts[1]);
    if (Number.isFinite(lng) && Number.isFinite(lat)) out.push({ lng, lat });
  }
  return out;
}

/**
 * 用途经点规划一条真实路网的线。
 *
 * @param points 这一段**实际走过的**点（已经是 GCJ-02）
 * @param mode 出行方式
 * @returns 真实路网的折线；贴不了 / 失败就返回 null（调用方要退回实测轨迹）
 */
export async function planViaRoute(
  points: LatLng[],
  mode: SnapMode,
): Promise<LatLng[] | null> {
  const path = planningMode(mode);
  if (!path) return null;
  if (points.length < 2) return null;

  const key = await amapWebKey();
  if (!key) return null;

  // 途经点：首尾由 origin/destination 承担，中间这些才是途经点。
  const middle = thinPoints(points.slice(1, -1), MAX_WAYPOINTS - 2);
  const origin = points[0];
  const destination = points[points.length - 1];
  const waypoints = middle
    .map((p) => `${p.lng},${p.lat}`)
    .join(";"); // **分号**，竖线高德不认（实测竖线会被整段忽略）

  const q = new URLSearchParams({
    origin: `${origin.lng},${origin.lat}`,
    destination: `${destination.lng},${destination.lat}`,
    key,
    extensions: "base",
  });
  if (waypoints) q.set("waypoints", waypoints);

  try {
    const res = await fetch(`https://restapi.amap.com/v3/direction/${path}?${q.toString()}`);
    const data = (await res.json()) as {
      status?: string;
      route?: { paths?: Array<{ steps?: Array<{ polyline?: string }> }> };
    };
    if (String(data.status) !== "1") return null;
    const steps = data.route?.paths?.[0]?.steps ?? [];
    const line: LatLng[] = [];
    for (const st of steps) line.push(...parsePolyline(String(st.polyline ?? "")));
    if (line.length < 2) return null;
    return line;
  } catch {
    return null;
  }
}

/**
 * 这一段能不能贴合路网（用来决定要不要显示那个按钮）。
 *
 * 现在只有「坐车」能；等高德开放了步行/骑行的途经点，
 * 这里改一下就行。
 */
export function canSnap(mode: SnapMode): boolean {
  return planningMode(mode) !== null;
}
