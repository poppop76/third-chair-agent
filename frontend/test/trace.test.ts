import assert from "node:assert/strict";
import { test } from "node:test";
import {
  buildTrace,
  dedupe,
  distanceM,
  dropOutliers,
  smoothPath,
  thinPoints,
  toTuples,
  type LatLng,
} from "../src/engine/trace.ts";

/** 按米数造点（比直接写经纬度好读）。 */
function line(start: LatLng, metres: number, steps: number, bearing = 0): LatLng[] {
  const mPerDegLat = 111320;
  const mPerDegLon = 111320 * Math.cos((start.lat * Math.PI) / 180);
  const out: LatLng[] = [];
  for (let i = 0; i < steps; i++) {
    const d = (metres * i) / (steps - 1);
    out.push({
      lng: start.lng + (d * Math.sin((bearing * Math.PI) / 180)) / mPerDegLon,
      lat: start.lat + (d * Math.cos((bearing * Math.PI) / 180)) / mPerDegLat,
    });
  }
  return out;
}

test("描线：飞出去的野点要被扔掉", () => {
  const clean = line({ lng: 121.572, lat: 29.909 }, 1000, 11);
  const withFly = [...clean];
  withFly.splice(5, 0, { lng: 121.6, lat: 29.93 }); // 飞出去 3 公里
  const out = dropOutliers(withFly);
  assert.equal(out.length, clean.length, "野点应该被扔掉");
  assert.ok(
    out.every((p, i) => distanceM(p, clean[i]) < 1),
    "留下的点应该跟干净的那条一一对应",
  );
});

test("描线：真的拐弯不能被当成野点扔掉", () => {
  // 走 300 米，拐个直角，再走 300 米
  const a = line({ lng: 121.572, lat: 29.909 }, 300, 7);
  const b = line({ lng: 121.572, lat: 29.909 + 300 / 111320 }, 300, 7, 90);
  const corner = [...a, ...b.slice(1)];
  const out = dropOutliers(corner);
  assert.equal(out.length, corner.length, "拐角必须留着");
});

test("描线：原地抖动要合并成极少数的点", () => {
  const jitter = [
    { lng: 121.572, lat: 29.909 },
    { lng: 121.572001, lat: 29.909001 },
    { lng: 121.571999, lat: 29.909002 },
  ];
  // 20 个抖动的点 -> 最多留 2 个（起点和终点）。
  // 留终点是为了规划路线时有明确的 destination。
  assert.ok(dedupe(jitter).length <= 2, "抖动点要被合并");
});

test("描线：圆角之后首尾不变、中间不跑偏", () => {
  const pts = line({ lng: 121.572, lat: 29.909 }, 1000, 11);
  const out = smoothPath(pts);
  assert.deepEqual(out[0], pts[0], "起点不能动");
  assert.deepEqual(out[out.length - 1], pts[pts.length - 1], "终点不能动");
  // 直线上的点不该被圆角拉偏太远
  for (const p of out) {
    const near = Math.min(...pts.map((q) => distanceM(p, q)));
    assert.ok(near < 60, `圆角后的点离原线太远了：${near.toFixed(0)} 米`);
  }
});

test("描线：抽稀要留住首尾", () => {
  const pts = line({ lng: 121.572, lat: 29.909 }, 1000, 50);
  const out = thinPoints(pts, 8);
  assert.equal(out.length, 8);
  assert.deepEqual(out[0], pts[0]);
  assert.deepEqual(out[out.length - 1], pts[pts.length - 1]);
});

test("描线：一堆抖动的点，洗完是一条干净的线", () => {
  // 模拟静止时的 GPS 抖动：坐标在 5 米范围内飘
  const jittery: LatLng[] = [];
  for (let i = 0; i < 20; i++) {
    jittery.push({
      lng: 121.572 + (i % 3) * 0.00001,
      lat: 29.909 + (i % 5) * 0.00001,
    });
  }
  const out = buildTrace(jittery);
  assert.ok(out.length >= 2, "至少要有两点才能画线");
  // 圆角会让点数翻倍（这是设计如此），但不能失控
  assert.ok(out.length <= jittery.length * 8, "洗完点数失控了");
  // 抖动点全在 10 米范围内，洗完的范围不该变大
  const span = distanceM(out[0], out[out.length - 1]);
  assert.ok(span < 30, `抖动被放大了：${span.toFixed(0)} 米`);
});

test("描线：转成高德要的数组元组", () => {
  assert.deepEqual(toTuples([{ lng: 1.5, lat: 2.5 }]), [[1.5, 2.5]]);
});
