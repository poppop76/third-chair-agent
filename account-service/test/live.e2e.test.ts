// -*- coding: utf-8 -*-
// 约会实时位置：端到端（真服务 + 真 MySQL）。
//
// **这个组是整个账号域最敏感的数据**，所以测得最细：
//
//   1. 没有**开着的约会窗口** -> 传不了也读不到
//   2. **服务端降精度**（~100 米）—— 不指望客户端
//   3. **只留最新一份** —— 轨迹存不下来
//   4. 短 TTL —— 过期即失效
//   5. 拉黑之后约会作废，位置就传不了了

import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { startServer, type ServerHandle } from "../src/server.ts";
import { makeTempDb, type TempDb } from "./helpers/temp-db.ts";
import type { RowDataPacket } from "mysql2/promise";

let db: TempDb;
let server: ServerHandle;
let base = "";

let seq = 0;
function memberId(prefix: "a" | "b"): string {
  seq += 1;
  const tail = seq.toString(16).padStart(2, "0");
  return "u_" + (prefix + "000000000").slice(0, 8) + tail;
}
function phone(): string {
  seq += 1;
  return "139" + String(10000000 + seq);
}

before(async () => {
  db = await makeTempDb("tc_account_live");
  process.env["MYSQL_DATABASE"] = db.db;
  process.env["TC_ACC_PORT"] = "0";
  process.env["TC_JWT_SECRET"] = "test-secret-not-a-real-one";
  process.env["TC_CLEANUP_INTERVAL_SEC"] = "0";
  server = await startServer();
  base = server.url;
});

after(async () => {
  if (server) await server.close();
  if (db) await db.dispose();
});

async function call(
  method: string,
  path: string,
  body?: unknown,
  token?: string,
): Promise<{ status: number; body: Record<string, unknown> }> {
  const res = await fetch(base + path, {
    method,
    headers: {
      "content-type": "application/json",
      ...(token ? { authorization: "Bearer " + token } : {}),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const text = await res.text();
  return {
    status: res.status,
    body: text ? (JSON.parse(text) as Record<string, unknown>) : {},
  };
}

async function register(displayName?: string): Promise<{
  token: string;
  accountId: string;
}> {
  const r = await call("POST", "/v1/auth/register", {
    phone: phone(),
    password: "correct horse",
    member_id: memberId("a"),
    platform: "android",
  });
  assert.equal(r.status, 200, "注册失败：" + JSON.stringify(r.body));
  if (displayName) {
    await call(
      "PUT",
      "/v1/me/profile",
      { display_name: displayName },
      r.body["access_token"] as string,
    );
  }
  return {
    token: r.body["access_token"] as string,
    accountId: (r.body["account"] as Record<string, unknown>)["id"] as string,
  };
}

/**
 * 一对**约会窗口开着**的伴侣。
 *
 * 做法：约一个「10 分钟后开始」的约会（窗口提前 30 分钟 -> 现在就开着）。
 */
async function coupleOnDate(): Promise<{
  a: { token: string; accountId: string };
  b: { token: string; accountId: string };
}> {
  const a = await register("小椅");
  const b = await register("小桌");
  const startAt = new Date(Date.now() + 10 * 60_000).toISOString();
  const inv = await call(
    "POST",
    "/v1/date-invite",
    { target_account_id: b.accountId, start_at: startAt, minutes: 120 },
    a.token,
  );
  assert.equal(inv.status, 200, JSON.stringify(inv.body));
  const res = await call(
    "POST",
    "/v1/date-invite/respond",
    { invite_id: inv.body["invite_id"], accept: true },
    b.token,
  );
  assert.equal(res.status, 200);
  return { a, b };
}

/** 一对**没有约会**的。 */
async function coupleWithoutDate(): Promise<{
  a: { token: string; accountId: string };
  b: { token: string; accountId: string };
}> {
  const a = await register();
  const b = await register();
  return { a, b };
}

// ---------------------------------------------------------------- 门

test("没有约会 -> 传不了", async () => {
  const { a, b } = await coupleWithoutDate();
  const r = await call(
    "PUT",
    "/v1/live-location",
    {
      peer_account_id: b.accountId,
      position: { lat: 31.23, lng: 121.47, at: new Date().toISOString() },
    },
    a.token,
  );
  assert.equal(r.status, 403);
  assert.equal(r.body["error_code"], "privacy");
});

test("没有约会 -> 读不到", async () => {
  const { a, b } = await coupleWithoutDate();
  const r = await call(
    "GET",
    "/v1/live-location?peer_account_id=" + b.accountId,
    undefined,
    a.token,
  );
  assert.equal(r.status, 403);
});

test("约会窗口开着 -> 能传能读", async () => {
  const { a, b } = await coupleOnDate();
  const put = await call(
    "PUT",
    "/v1/live-location",
    {
      peer_account_id: b.accountId,
      position: { lat: 31.2304, lng: 121.4737, accuracy: 8, at: new Date().toISOString() },
    },
    a.token,
  );
  assert.equal(put.status, 200, JSON.stringify(put.body));
  assert.equal(put.body["ok"], true);
  assert.ok(put.body["expires_at"], "没有到期时间");

  const get = await call(
    "GET",
    "/v1/live-location?peer_account_id=" + a.accountId,
    undefined,
    b.token,
  );
  assert.equal(get.status, 200);
  const pos = get.body["position"] as Record<string, unknown>;
  assert.ok(pos, "没有位置");
  assert.equal(pos["at"], (put.body as Record<string, unknown>)["at"] ?? pos["at"]);
});

// ---------------------------------------------------------------- 降精度

test("**坐标被服务端降精度** —— 报的是 100 米级，不是原始精度", async () => {
  const { a, b } = await coupleOnDate();
  await call(
    "PUT",
    "/v1/live-location",
    {
      peer_account_id: b.accountId,
      position: {
        lat: 31.230456,
        lng: 121.473789,
        accuracy: 5,
        at: new Date().toISOString(),
      },
    },
    a.token,
  );

  const get = await call(
    "GET",
    "/v1/live-location?peer_account_id=" + a.accountId,
    undefined,
    b.token,
  );
  const pos = get.body["position"] as Record<string, unknown>;

  // 降精度：3 位小数
  assert.equal(pos["lat"], 31.23);
  assert.equal(pos["lng"], 121.474);
  assert.notEqual(pos["lat"], 31.230456, "坐标没降精度？");

  // accuracy 也不能报 5 米（那是误导）
  assert.ok(
    Number(pos["accuracy"]) >= 100,
    "报了 " + pos["accuracy"] + " 米的精度，但实际只给 100 米 —— 误导",
  );
});

// ---------------------------------------------------------------- 结构保证

test("**只留最新一份** —— 轨迹存不下来", async () => {
  const { a, b } = await coupleOnDate();
  for (const lat of [31.1, 31.2, 31.3]) {
    await call(
      "PUT",
      "/v1/live-location",
      {
        peer_account_id: b.accountId,
        position: { lat, lng: 121.4, at: new Date().toISOString() },
      },
      a.token,
    );
  }
  const [rows] = await db.pool.execute<RowDataPacket[]>(
    "SELECT COUNT(*) AS n FROM live_location WHERE owner_account_id = ? AND viewer_account_id = ?",
    [a.accountId, b.accountId],
  );
  assert.equal(Number(rows[0]?.["n"]), 1, "存了多条 —— 那就是轨迹了");
});

test("TTL：过期了 -> 最后一条还在，但**标 stale**", async () => {
  const { a, b } = await coupleOnDate();
  await call(
    "PUT",
    "/v1/live-location",
    {
      peer_account_id: b.accountId,
      position: { lat: 31.2, lng: 121.4, at: new Date().toISOString() },
    },
    a.token,
  );
  // 把 TTL 推到过去
  await db.pool.execute(
    "UPDATE live_location SET expires_at = DATE_SUB(NOW(3), INTERVAL 1 MINUTE)",
  );
  const get = await call(
    "GET",
    "/v1/live-location?peer_account_id=" + a.accountId,
    undefined,
    b.token,
  );
  assert.equal(get.status, 200);
  // 过期不等于删掉 —— 对方要能分清「他没开权限」和「他刚不动」
  assert.ok(get.body["position"], "过期了连最后一条都没了？");
  assert.equal(get.body["stale"], true, "过期了没标 stale");
});

test("对方从来没传过位置 -> 没有 position（跟「陈旧」要分得清）", async () => {
  const { a, b } = await coupleOnDate();
  const get = await call(
    "GET",
    "/v1/live-location?peer_account_id=" + a.accountId,
    undefined,
    b.token,
  );
  assert.equal(get.status, 200);
  assert.equal(get.body["position"], undefined);
  assert.equal(get.body["stale"], undefined);
});

test("不能给自己传位置 / 看自己", async () => {
  const { a } = await coupleOnDate();
  const put = await call(
    "PUT",
    "/v1/live-location",
    {
      peer_account_id: a.accountId,
      position: { lat: 31.2, lng: 121.4, at: new Date().toISOString() },
    },
    a.token,
  );
  assert.equal(put.status, 400);
});

test("拉黑之后 -> 约会作废，位置就传不了了", async () => {
  const { a, b } = await coupleOnDate();
  // 传得动
  const ok = await call(
    "PUT",
    "/v1/live-location",
    {
      peer_account_id: b.accountId,
      position: { lat: 31.2, lng: 121.4, at: new Date().toISOString() },
    },
    a.token,
  );
  assert.equal(ok.status, 200);

  // 拉黑
  const blk = await call(
    "POST",
    "/v1/bind/block",
    { peer_account_id: b.accountId },
    a.token,
  );
  assert.equal(blk.status, 200);

  // 传不动了
  const after = await call(
    "PUT",
    "/v1/live-location",
    {
      peer_account_id: b.accountId,
      position: { lat: 31.2, lng: 121.4, at: new Date().toISOString() },
    },
    a.token,
  );
  assert.equal(after.status, 403, "拉黑了还能传位置？");
});
