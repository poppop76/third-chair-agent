// -*- coding: utf-8 -*-
/**
 * 轨迹的「描线」：把一堆 GPS 点变成一条**像样的线**。
 *
 * ## 为什么不能拿点直接连
 *
 * GPS 点有三个毛病：
 *
 *   1. **抖**——站着不动的时候坐标也在飘，连起来是一团锯齿；
 *   2. **有野点**——偶尔飘出去一个（进隧道、贴窗边、定位漂移），
 *      连起来就是一根长长的「飞线」；
 *   3. **采样稀**——App 在后台时系统会把采样间隔拉到几十秒，
 *      两点之间画直线，拐角全被切平。
 *
 * 所以画之前要洗三遍：**去野点 -> 去重 -> 圆角**。
 *
 * 这里全是**纯函数**，不碰浏览器也不碰高德，所以能直接被测。
 */

/** 一个经纬度点。 */
export interface LatLng {
  lng: number;
  lat: number;
}

/** 两点之间的米数（等距圆柱近似，几十米精度，够画线用了）。 */
export function distanceM(a: LatLng, b: LatLng): number {
  const mPerDegLat = 111320;
  const mPerDegLon = 111320 * Math.cos(((a.lat + b.lat) / 2) * (Math.PI / 180));
  const dx = (b.lng - a.lng) * mPerDegLon;
  const dy = (b.lat - a.lat) * mPerDegLat;
  return Math.sqrt(dx * dx + dy * dy);
}

/**
 * 扔掉「飞出去」的野点。
 *
 * ## 判据
 *
 * 野点的特征是：**它跟前后两点都很远，但前后两点本身离得很近**。
 * 换句话说：跳过它反而更近。
 *
 * 真拐弯（掉头、拐进小区）不满足这条——跳过拐角不会更近，
 * 所以真拐弯会被保留（只是随后被圆角处理）。
 *
 * @param points 原始点
 * @param factor 宽容度：路径长度超过「跳过它的长度」这么多倍才算野点
 */
export function dropOutliers(points: LatLng[], factor = 2.5): LatLng[] {
  if (points.length < 3) return points.slice();
  const out: LatLng[] = [points[0]];
  for (let i = 1; i < points.length - 1; i++) {
    const prev = out[out.length - 1];
    const cur = points[i];
    const next = points[i + 1];
    const dPrev = distanceM(prev, cur);
    const dNext = distanceM(cur, next);
    const dSkip = distanceM(prev, next);
    // 「跳过它」明显更近 + 绝对距离也不大 -> 这是个飞出去的点
    if (dSkip < 300 && dPrev + dNext > factor * dSkip) continue;
    out.push(cur);
  }
  out.push(points[points.length - 1]);
  return out;
}

/**
 * 把挨得太近的点合并（同一个位置反复上报，留一个就够）。
 *
 * @param minM 小于这个距离算同一个点
 */
export function dedupe(points: LatLng[], minM = 2): LatLng[] {
  if (!points.length) return [];
  const out: LatLng[] = [points[0]];
  for (let i = 1; i < points.length; i++) {
    if (distanceM(out[out.length - 1], points[i]) >= minM) out.push(points[i]);
  }
  // 最后一个点别丢——哪怕跟上一个重合（那是路线的终点）
  if (out.length === 1 && points.length > 1) out.push(points[points.length - 1]);
  return out;
}

/**
 * 圆角（Chaikin 切角）。
 *
 * ## 为什么是「切角」而不是「移动平均」
 *
 * 移动平均会把整条线往里缩——直线上的点没问题，
 * 但**拐角**会被抹平（路走的是拐角，不是圆弧）。
 * Chaikin 是把每条线段切成四段两两插值，
 * 结果是**沿着原来的线走**，只是拐角变圆了。
 *
 * @param rounds 切几轮（每一轮点数翻倍）
 */
export function smoothPath(points: LatLng[], rounds = 2): LatLng[] {
  let pts = points;
  for (let r = 0; r < rounds; r++) {
    if (pts.length < 3) break;
    const next: LatLng[] = [pts[0]];
    for (let i = 0; i < pts.length - 1; i++) {
      const a = pts[i];
      const b = pts[i + 1];
      next.push({
        lng: a.lng * 0.75 + b.lng * 0.25,
        lat: a.lat * 0.75 + b.lat * 0.25,
      });
      next.push({
        lng: a.lng * 0.25 + b.lng * 0.75,
        lat: a.lat * 0.25 + b.lat * 0.75,
      });
    }
    next.push(pts[pts.length - 1]);
    pts = next;
  }
  return pts;
}

/**
 * 按**距离**做移动平均（把 GPS 抖动磨掉）。
 *
 * ## 为什么按距离，不按点数
 *
 * 采样间隔是**不匀**的：前台 15~30 秒，后台能到几分钟。
 * 按点数平均 = 按时间平均 = 走得快的地方抖得厉害、
 * 站着的地方被拉成一团。
 *
 * 按距离平均才是「这一段路上取个重心」。
 *
 * ## 窗口多大
 *
 * 默认 60 米。理由：
 *   - GPS 抖动幅度大约 5~15 米，采样间距 20~40 米；
 *   - 60 米的窗口能压掉两个采样周期的抖动；
 *   - 而真实的路至少几十米才拐一次弯，
 *     所以 60 米不会把真正的拐角抹平。
 *
 * @param points 原始点
 * @param windowM 窗口直径（米）
 */
export function smoothByDistance(points: LatLng[], windowM = 60): LatLng[] {
  if (points.length < 3) return points.slice();
  const half = windowM / 2;
  const out: LatLng[] = [];
  // 双指针：窗口的左右边界随点往前挪
  let lo = 0;
  let hi = 0;
  for (let i = 0; i < points.length; i++) {
    while (hi + 1 < points.length && distanceM(points[i], points[hi + 1]) <= half) hi++;
    while (lo < i && distanceM(points[i], points[lo]) > half) lo++;
    let sx = 0;
    let sy = 0;
    let n = 0;
    for (let k = lo; k <= hi; k++) {
      sx += points[k].lng;
      sy += points[k].lat;
      n++;
    }
    out.push({ lng: sx / n, lat: sy / n });
  }
  return out;
}

/**
 * 抽稀到最多 `max` 个点，**首尾一定保留**。
 *
 * 用途：路径规划的「途经点」不能太多（高德那边有上限），
 * 而且点太多反而让规划出来的路更拧巴。
 *
 * @param points 原始点
 * @param max 最多留几个
 */
export function thinPoints(points: LatLng[], max: number): LatLng[] {
  if (points.length <= max || max < 2) return points.slice();
  const out: LatLng[] = [];
  const step = (points.length - 1) / (max - 1);
  for (let i = 0; i < max; i++) {
    out.push(points[Math.min(points.length - 1, Math.round(i * step))]);
  }
  return out;
}

/**
 * 把原始点洗成一条能画的线。
 *
 * 顺序是有讲究的：
 *   先去野点（否则野点会把后面的点都带偏），
 *   再去重（不然原地抖动会堆出一坨密集点），
 *   最后圆角。
 *
 * @param points 原始点
 * @param smooth 要不要圆角
 */
export function buildTrace(
  points: LatLng[],
  smooth = true,
): LatLng[] {
  let pts = dropOutliers(points);
  pts = dedupe(pts);
  if (smooth) {
    // **先磨抖动，再圆角。**
    //
    // 顺序反了不行：圆角（Chaikin）是沿着原线走的，
    // 它只会把「锯齿」变成「圆锯齿」，抖还是抖。
    // 要先把抖动磨掉（移动平均），再把剩下的折角圆一下。
    pts = smoothByDistance(pts);
    pts = smoothPath(pts, 1);
  }
  return pts;
}

/**
 * 转成高德要的**数组元组**形式（`[lng, lat]`）。
 *
 * 高德的图形类只认 `[lng, lat]` 这种数组，
 * 而我们内部一路用 `{lng, lat}` 对象（读起来清楚、不容易写错顺序）。
 * 转换只在这一处发生。
 */
export function toTuples(points: LatLng[]): [number, number][] {
  return points.map((p) => [p.lng, p.lat] as [number, number]);
}
