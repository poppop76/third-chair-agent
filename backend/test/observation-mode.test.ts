// -*- coding: utf-8 -*-
// 出行方式判定：**点不够的时候**也要认得出来。
//
// ## 为什么每个用例都自己起一个服务
//
// 定位点进的是**同一个缓冲区**。两个用例的点要是混在一起，
// 会被切成同一段行程，断言就说不清「这一段到底是谁的」。
// 所以每个用例一块全新的数据根、一个全新的服务。
import { test } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { startServer, type ServerHandle } from "../src/server.ts";
import { makeIsolatedRoot } from "./helpers/isolated-root.ts";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));

let seq = 0;

interface Res {
  status: number;
  body: Record<string, unknown>;
}

/**
 * 起一个干净的服务，跑一段断言，然后收摊。
 *
 * @param fn 拿到请求函数，去打契约
 */
async function withFreshServer(
  fn: (req: (method: string, path: string, body?: unknown) => Promise<Res>) => Promise<void>,
): Promise<void> {
  const isolated = makeIsolatedRoot(`mode_root_${seq++}`);
  process.env["TC_ROOT"] = isolated.root;
  process.env["TC_PYTHONPATH"] = join(REPO_ROOT, "src");
  process.env["TC_MOCK"] = "1";
  process.env["TC_PYTHON"] = process.env["TC_PYTHON"] ?? "python";
  process.env["TC_API_TOKEN"] = "mode-token";
  process.env["TC_LOG_LEVEL"] = "silent";
  process.env["TC_REQUEST_TIMEOUT_MS"] = "60000";

  let handle: ServerHandle | undefined;
  try {
    handle = await startServer();
    const req = async (
      method: string,
      path: string,
      body?: unknown,
    ): Promise<Res> => {
      const res = await fetch(`${handle!.url}${path}`, {
        method,
        headers: {
          "content-type": "application/json",
          authorization: "Bearer mode-token",
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      const text = await res.text();
      let parsed: Record<string, unknown> = {};
      try {
        parsed = JSON.parse(text) as Record<string, unknown>;
      } catch {
        parsed = { raw: text };
      }
      return { status: res.status, body: parsed };
    };
    await fn(req);
  } finally {
    await handle?.close();
    isolated.dispose();
  }
}

/**
 * 一段「开 -> 停 -> 开」的稀疏定位点。
 *
 * ## 为什么点这么稀
 *
 * 点少于 10 个就走**估算**分支（`MODE_MIN_POINTS`）。
 * 真实场景里点稀是常事：App 在后台，系统的后台限制会把采样间隔拉到
 * 几十秒甚至几分钟。
 *
 * ## 为什么中间要停
 *
 * 停下来的时间**不算位移**，所以「总位移 / 总时间」会被拉低。
 * 堵 5 分钟的话，1200 米 / 360 秒 = 3.3 m/s，
 * 老算法直接判成「骑车」——明明是开车。
 */
function sparseTripPoints(opts: {
  /** 上报的速度（米/秒）。 */
  speed: number;
  /** 中间停了多久（秒）。 */
  stopSeconds: number;
  /** 走/开的那一段各多久（秒）。 */
  moveSeconds: number;
}): unknown[] {
  const base = Date.now() - 40 * 60_000;
  const lat0 = 39.908;
  const mPerDegLon = 111320 * Math.cos((lat0 * Math.PI) / 180);
  const out: unknown[] = [];
  const at = (sec: number, dist: number, speed: number) =>
    out.push({
      ts: new Date(base + sec * 1000).toISOString(),
      lon: 116.397 + dist / mPerDegLon,
      lat: lat0,
      accuracy_m: 10,
      speed_mps: speed,
      coord_system: "gcj02",
      provider: "amap",
    });
  const firstLeg = opts.speed * opts.moveSeconds;
  at(0, 0, opts.speed);
  at(opts.moveSeconds, firstLeg, opts.speed);
  at(opts.moveSeconds + opts.stopSeconds, firstLeg, 0);
  at(opts.moveSeconds * 2 + opts.stopSeconds, firstLeg * 2, opts.speed);
  return out;
}

/** 从上报结果里把新切出来的行程捞出来。 */
function tripsOf(body: Record<string, unknown>): Record<string, unknown>[] {
  const trips = body["trips"];
  return Array.isArray(trips) ? (trips as Record<string, unknown>[]) : [];
}

test("出行方式：堵了 5 分钟也还是坐车（看上报的速度，不看位移除以时间）", async () => {
  await withFreshServer(async (req) => {
    const r = await req("POST", "/v1/observation/points", {
      points: sparseTripPoints({ speed: 25, moveSeconds: 30, stopSeconds: 300 }),
    });
    assert.equal(r.status, 200, JSON.stringify(r.body));
    const trips = tripsOf(r.body);
    assert.ok(trips.length >= 1, "应该切出一段行程：" + JSON.stringify(r.body));
    const trip = trips[trips.length - 1];
    assert.equal(
      trip["mode"],
      "car",
      "上报 25 m/s 就是坐车：" + JSON.stringify(trip),
    );
    // 估算出来的置信度**故意压在门槛以下**
    // （界面会标「估算」，但 AI 不许把它当事实说）。
    assert.ok(
      Number(trip["mode_confidence"]) < 0.7,
      "估算出来的置信度要低于 0.7：" + JSON.stringify(trip),
    );
  });
});

test("出行方式：走着去的就别算成坐车", async () => {
  await withFreshServer(async (req) => {
    const r = await req("POST", "/v1/observation/points", {
      points: sparseTripPoints({ speed: 1.3, moveSeconds: 180, stopSeconds: 60 }),
    });
    assert.equal(r.status, 200, JSON.stringify(r.body));
    const trips = tripsOf(r.body);
    assert.ok(trips.length >= 1, "应该切出一段行程：" + JSON.stringify(r.body));
    const trip = trips[trips.length - 1];
    assert.equal(
      trip["mode"],
      "walk",
      "1.3 m/s 是走路：" + JSON.stringify(trip),
    );
  });
});

