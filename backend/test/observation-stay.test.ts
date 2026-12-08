// -*- coding: utf-8 -*-
// 停留的**分级**：到过的地方 vs 临时停留。
//
// ## 为什么要有这个分级
//
// 8 分钟的门槛回答的是「他停下来了没有」——
// 等人、等红灯、接个电话，全都会超过 8 分钟。
//
// 但「在路边停了 9 分钟」跟「在咖啡馆待了 9 分钟」不是一回事：
// 前者是临时有事耽搁，后者是到了一个地方。
//
// 混在一起会有两个坏处：
//   1. 地图上多出一堆「去过的地方」，其实他哪也没去；
//   2. AI 把「他在路边等了 9 分钟」说成「他去了 XX」——
//      这是把临时停靠说成行程，比不说更糟。
//
// 所以：8~20 分钟 = temporary，>= 20 分钟 = place。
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

async function withFreshServer(
  fn: (req: (method: string, path: string, body?: unknown) => Promise<Res>) => Promise<void>,
): Promise<void> {
  const isolated = makeIsolatedRoot(`stay_root_${seq++}`);
  process.env["TC_ROOT"] = isolated.root;
  process.env["TC_PYTHONPATH"] = join(REPO_ROOT, "src");
  process.env["TC_MOCK"] = "1";
  process.env["TC_PYTHON"] = process.env["TC_PYTHON"] ?? "python";
  process.env["TC_API_TOKEN"] = "stay-token";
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
          authorization: "Bearer stay-token",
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
 * 造一段「走过去 -> 停 N 分钟 -> 再走开」的定位点。
 *
 * @param stopMinutes 中间停多久
 */
function stopPoints(stopMinutes: number): unknown[] {
  const base = Date.now() - 90 * 60 * 1000;
  const lat0 = 39.908;
  const mPerDegLon = 111320 * Math.cos((lat0 * Math.PI) / 180);
  const out: unknown[] = [];
  let t = 0;
  const push = (lon: number, lat: number, speed: number) => {
    out.push({
      ts: new Date(base + t * 1000).toISOString(),
      lon,
      lat,
      accuracy_m: 10,
      speed_mps: speed,
      coord_system: "gcj02",
      provider: "amap",
    });
    t += 30;
  };
  // 走过去（3 分钟）
  for (let i = 0; i < 6; i++) push(116.397 + (i * 100) / mPerDegLon, lat0, 1.3);
  // 停下来
  const steps = Math.round((stopMinutes * 60) / 30);
  for (let i = 0; i < steps; i++) push(116.397 + 600 / mPerDegLon, lat0, 0);
  // 走开
  for (let i = 0; i < 6; i++) {
    push(116.397 + (600 + 100 + i * 100) / mPerDegLon, lat0, 1.3);
  }
  return out;
}

interface TrackStay {
  minutes: number;
  kind: string;
}

async function reportStop(stopMinutes: number): Promise<TrackStay[]> {
  let stays: TrackStay[] = [];
  await withFreshServer(async (req) => {
    const r = await req("POST", "/v1/observation/points", {
      points: stopPoints(stopMinutes),
      flush: true,
    });
    assert.equal(r.status, 200, JSON.stringify(r.body));
    const t = await req("GET", "/v1/observation/track");
    assert.equal(t.status, 200, JSON.stringify(t.body));
    stays = (t.body["stays"] as TrackStay[]) ?? [];
  });
  return stays;
}

test("停留：路边停 12 分钟是「临时停留」，不是去过的地方", async () => {
  const stays = await reportStop(12);
  assert.ok(stays.length >= 1, "应该切出一次停留：" + JSON.stringify(stays));
  const stay = stays[0];
  assert.equal(
    stay.kind,
    "temporary",
    "12 分钟是临时有事耽搁：" + JSON.stringify(stay),
  );
});

test("停留：待了 40 分钟就是「到过的地方」", async () => {
  const stays = await reportStop(40);
  assert.ok(stays.length >= 1, "应该切出一次停留：" + JSON.stringify(stays));
  const stay = stays[0];
  assert.equal(stay.kind, "place", "40 分钟是到了一个地方：" + JSON.stringify(stay));
});

test("停留：分开的两个数——去过几处 / 临时停了几次", async () => {
  await withFreshServer(async (req) => {
    const r = await req("POST", "/v1/observation/points", {
      points: stopPoints(12),
      flush: true,
    });
    assert.equal(r.status, 200, JSON.stringify(r.body));
    const s = await req("GET", "/v1/observation");
    assert.equal(s.status, 200, JSON.stringify(s.body));
    const mine = s.body["mine"] as {
      days?: Array<{
        stays?: number;
        place_stays?: number;
        temporary_stays?: number;
      }>;
    };
    const day = (mine.days ?? [])[0];
    assert.ok(day, "应该有一天有记录");
    assert.equal(day.stays, 1, "总共停了一次");
    assert.equal(day.place_stays, 0, "12 分钟不算「去过的地方」");
    assert.equal(day.temporary_stays, 1, "它算「临时停留」");
  });
});
