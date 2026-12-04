// -*- coding: utf-8 -*-
// 共享定位组：端到端（真服务 + 真 MySQL）。
//
// 这个组最容易出问题的地方不是 SQL，是**授权**。
// 所以测的重点是「谁在什么时候能看到什么」：
//
//   1. 没批准 -> 看不到，也传不了
//   2. 批准了 -> 共享的是**交集**，不是"对方要什么就给什么"
//   3. 关掉大开关 -> **已经共享出去的数据立刻删**
//   4. 去掉某一项 -> 已经共享出去的那部分也被裁掉
//   5. 坐标混进 payload -> **整个请求被拒**（契约护栏）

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
  db = await makeTempDb("tc_account_share");
  process.env["MYSQL_DATABASE"] = db.db;
  process.env["TC_ACC_PORT"] = "0";
  process.env["TC_JWT_SECRET"] = "test-secret-not-a-real-one";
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

async function register(
  displayName?: string,
): Promise<{ token: string; accountId: string }> {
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
 * 一对已经批准好的账号。
 *
 * **角色别搞反**（这个坑我踩了一次）：
 *   asker = 发起请求的人 = **想看对方数据的人** = 快照的 viewer
 *   owner = 被请求的人 = **同意共享的人** = 数据的主人 = 快照的 owner
 *
 *   所以：**owner 写快照，asker 读快照。**
 */
async function approvedPair(): Promise<{
  asker: { token: string; accountId: string };
  owner: { token: string; accountId: string };
}> {
  const asker = await register("小椅");
  const owner = await register("小桌");
  const req = await call(
    "POST",
    "/v1/share/request",
    { target_account_id: owner.accountId, fields: ["mileage", "stays"] },
    asker.token,
  );
  assert.equal(req.status, 200, "请求失败：" + JSON.stringify(req.body));
  const res = await call(
    "POST",
    "/v1/share/respond",
    { request_id: req.body["request_id"], accept: true },
    owner.token,
  );
  assert.equal(res.status, 200);
  return { asker, owner };
}

// ---------------------------------------------------------------- 设置

test("共享设置：默认全关", async () => {
  const a = await register();
  const r = await call("GET", "/v1/share/settings", undefined, a.token);
  assert.equal(r.status, 200);
  assert.equal(r.body["enabled"], false);
  assert.deepEqual(r.body["fields"], []);
});

test("共享设置：改完读得回来", async () => {
  const a = await register();
  const put = await call(
    "PUT",
    "/v1/share/settings",
    { enabled: true, fields: ["mileage", "places"] },
    a.token,
  );
  assert.equal(put.status, 200);
  assert.equal(put.body["enabled"], true);
  assert.deepEqual(put.body["fields"], ["mileage", "places"]);

  const get = await call("GET", "/v1/share/settings", undefined, a.token);
  assert.deepEqual(get.body["fields"], ["mileage", "places"]);
});

test("共享设置：非法项被**契约**拒掉（不是服务端静默过滤）", async () => {
  const a = await register();
  const put = await call(
    "PUT",
    "/v1/share/settings",
    { enabled: true, fields: ["mileage", "坐标", "coords"] },
    a.token,
  );
  // 契约的 enum 直接拒 —— **响亮地失败** 比静默丢掉好：
  //   客户端知道自己传错了，而不是以为「开了但没生效」。
  assert.equal(put.status, 400);
  assert.equal(put.body["error_code"], "protocol");
});

// ---------------------------------------------------------------- 请求

test("请求共享：不能向自己请求", async () => {
  const a = await register();
  const r = await call(
    "POST",
    "/v1/share/request",
    { target_account_id: a.accountId, fields: ["mileage"] },
    a.token,
  );
  assert.equal(r.status, 400);
});

test("请求共享：找不到的人 -> 404", async () => {
  const a = await register();
  const r = await call(
    "POST",
    "/v1/share/request",
    { target_account_id: "acc_000000000000", fields: ["mileage"] },
    a.token,
  );
  assert.equal(r.status, 404);
});

test("请求共享：幂等（同一个人重复请求不产生第二个待办）", async () => {
  const a = await register();
  const b = await register();
  const first = await call(
    "POST",
    "/v1/share/request",
    { target_account_id: b.accountId, fields: ["mileage"] },
    a.token,
  );
  const second = await call(
    "POST",
    "/v1/share/request",
    { target_account_id: b.accountId, fields: ["mileage"] },
    a.token,
  );
  assert.equal(second.status, 200);
  assert.equal(
    second.body["request_id"],
    first.body["request_id"],
    "产生了两个待办",
  );

  const inbox = await call("GET", "/v1/share/inbox", undefined, b.token);
  const list = inbox.body["requests"] as Array<Record<string, unknown>>;
  assert.equal(list.length, 1, "对方收件箱里有两条一样的");
});

test("请求共享：收件箱带对方昵称", async () => {
  const a = await register("小椅");
  const b = await register();
  await call(
    "POST",
    "/v1/share/request",
    { target_account_id: b.accountId, fields: ["mileage"] },
    a.token,
  );
  const inbox = await call("GET", "/v1/share/inbox", undefined, b.token);
  const list = inbox.body["requests"] as Array<Record<string, unknown>>;
  assert.equal(list.length, 1);
  assert.equal(list[0]?.["from_name"], "小椅");
  assert.deepEqual(list[0]?.["fields"], ["mileage"]);
});

test("拍板：只有被请求方能处理", async () => {
  const a = await register();
  const b = await register();
  const req = await call(
    "POST",
    "/v1/share/request",
    { target_account_id: b.accountId, fields: ["mileage"] },
    a.token,
  );
  const wrong = await call(
    "POST",
    "/v1/share/respond",
    { request_id: req.body["request_id"], accept: true },
    a.token,
  );
  assert.equal(wrong.status, 404);
});

test("拍板：同意 -> 打开我的大开关并并入请求的项", async () => {
  const a = await register();
  const b = await register();
  const req = await call(
    "POST",
    "/v1/share/request",
    { target_account_id: b.accountId, fields: ["mileage", "stays"] },
    a.token,
  );
  const res = await call(
    "POST",
    "/v1/share/respond",
    { request_id: req.body["request_id"], accept: true },
    b.token,
  );
  assert.equal(res.status, 200);
  assert.equal(res.body["state"], "approved");

  const settings = await call("GET", "/v1/share/settings", undefined, b.token);
  assert.equal(settings.body["enabled"], true);
  assert.deepEqual(settings.body["fields"], ["mileage", "stays"]);
});

test("拍板：拒绝 -> 我发出去的显示 declined", async () => {
  const a = await register();
  const b = await register();
  const req = await call(
    "POST",
    "/v1/share/request",
    { target_account_id: b.accountId, fields: ["mileage"] },
    a.token,
  );
  const res = await call(
    "POST",
    "/v1/share/respond",
    { request_id: req.body["request_id"], accept: false },
    b.token,
  );
  assert.equal(res.status, 200);
  assert.equal(res.body["state"], "declined");

  const outbox = await call("GET", "/v1/share/outbox", undefined, a.token);
  const list = outbox.body["requests"] as Array<Record<string, unknown>>;
  assert.equal(list.length, 1);
  assert.equal(list[0]?.["state"], "declined");
});

// ---------------------------------------------------------------- 快照

test("快照：没批准 -> 传不了也读不到", async () => {
  const a = await register();
  const b = await register();
  const put = await call(
    "PUT",
    "/v1/share/snapshot",
    { peer_account_id: b.accountId, payload: { mileage: 12 } },
    a.token,
  );
  assert.equal(put.status, 403, "没批准就传出去了？");
  assert.equal(put.body["error_code"], "privacy");

  const get = await call(
    "GET",
    "/v1/share/snapshot?peer_account_id=" + b.accountId,
    undefined,
    b.token,
  );
  assert.equal(get.status, 403);
});

test("快照：批准之后能读写", async () => {
  const { asker, owner } = await approvedPair();
  // owner（数据的主人）写快照，peer 是 asker
  const put = await call(
    "PUT",
    "/v1/share/snapshot",
    { peer_account_id: asker.accountId, payload: { mileage: 128 } },
    owner.token,
  );
  assert.equal(put.status, 200);

  // asker 读 owner 的数据
  const get = await call(
    "GET",
    "/v1/share/snapshot?peer_account_id=" + owner.accountId,
    undefined,
    asker.token,
  );
  assert.equal(get.status, 200);
  const payload = get.body["payload"] as Record<string, unknown>;
  assert.equal(payload["mileage"], 128);
  assert.ok(get.body["updated_at"], "没有更新时间");
});

test("快照：**服务端按交集裁剪**——不传的项不给", async () => {
  const { asker, owner } = await approvedPair();
  // owner 只开 mileage，但上传了 mileage + stays
  await call(
    "PUT",
    "/v1/share/settings",
    { enabled: true, fields: ["mileage"] },
    owner.token,
  );
  const put = await call(
    "PUT",
    "/v1/share/snapshot",
    { peer_account_id: asker.accountId, payload: { mileage: 12, stays: 300 } },
    owner.token,
  );
  assert.equal(put.status, 200);

  const get = await call(
    "GET",
    "/v1/share/snapshot?peer_account_id=" + owner.accountId,
    undefined,
    asker.token,
  );
  const payload = get.body["payload"] as Record<string, unknown>;
  assert.equal(payload["mileage"], 12);
  assert.equal(
    payload["stays"],
    undefined,
    "我没开 stays，却共享出去了 —— 隐私护栏失效",
  );
});

test("快照：**坐标混进 payload -> 整个请求被拒**（契约护栏）", async () => {
  const { asker, owner } = await approvedPair();
  const put = await call(
    "PUT",
    "/v1/share/snapshot",
    {
      peer_account_id: asker.accountId,
      payload: { mileage: 12, lat: 31.2, lng: 121.4 },
    },
    owner.token,
  );
  assert.equal(put.status, 400, "坐标竟然被收下了？");
  assert.equal(put.body["error_code"], "protocol");

  // 库里也不能有
  const [rows] = await db.pool.execute<RowDataPacket[]>(
    "SELECT COUNT(*) AS n FROM share_snapshot WHERE owner_account_id = ?",
    [owner.accountId],
  );
  assert.equal(Number(rows[0]?.["n"]), 0);
});

test("快照：撤销授权 -> **已经共享出去的数据立刻删**", async () => {
  const { asker, owner } = await approvedPair();
  await call(
    "PUT",
    "/v1/share/snapshot",
    { peer_account_id: asker.accountId, payload: { mileage: 12 } },
    owner.token,
  );

  // owner 撤销
  const off = await call(
    "PUT",
    "/v1/share/settings",
    { enabled: false },
    owner.token,
  );
  assert.equal(off.status, 200);

  // 库里那一行没了
  const [rows] = await db.pool.execute<RowDataPacket[]>(
    "SELECT COUNT(*) AS n FROM share_snapshot WHERE owner_account_id = ?",
    [owner.accountId],
  );
  assert.equal(
    Number(rows[0]?.["n"]),
    0,
    "撤销授权了，数据还在我们服务器上",
  );
});

test("快照：去掉某一项 -> 已共享出去的那部分也被裁掉", async () => {
  const { asker, owner } = await approvedPair();
  await call(
    "PUT",
    "/v1/share/snapshot",
    { peer_account_id: asker.accountId, payload: { mileage: 12, stays: 300 } },
    owner.token,
  );

  // owner 把 stays 关掉（之前开过的其他项保留）
  const cur = await call("GET", "/v1/share/settings", undefined, owner.token);
  const fields = (cur.body["fields"] as string[]).filter((x) => x !== "stays");
  await call(
    "PUT",
    "/v1/share/settings",
    { enabled: true, fields },
    owner.token,
  );

  // owner 再上传一次 -> asker 读到的 stays 不在了
  await call(
    "PUT",
    "/v1/share/snapshot",
    { peer_account_id: asker.accountId, payload: { mileage: 12, stays: 300 } },
    owner.token,
  );
  const get = await call(
    "GET",
    "/v1/share/snapshot?peer_account_id=" + owner.accountId,
    undefined,
    asker.token,
  );
  const payload = get.body["payload"] as Record<string, unknown>;
  assert.equal(payload["mileage"], 12);
  assert.equal(payload["stays"], undefined, "关掉的那一项还在共享");
});

test("快照：拉黑之后不能请求共享", async () => {
  const a = await register();
  const b = await register();
  await call(
    "POST",
    "/v1/bind/block",
    { peer_account_id: b.accountId },
    a.token,
  );
  const r = await call(
    "POST",
    "/v1/share/request",
    { target_account_id: b.accountId, fields: ["mileage"] },
    a.token,
  );
  assert.equal(r.status, 403);
  assert.equal(r.body["error_code"], "privacy");
});

test("快照：还没有数据时，payload 是空对象（不是错误）", async () => {
  const { asker, owner } = await approvedPair();
  const get = await call(
    "GET",
    "/v1/share/snapshot?peer_account_id=" + owner.accountId,
    undefined,
    asker.token,
  );
  assert.equal(get.status, 200);
  assert.deepEqual(get.body["payload"], {});
});

test("授权方向不能搞反（写反了不会报错，只会一直 403）", async () => {
  const { asker, owner } = await approvedPair();

  // 正确：owner 写给 asker
  const okPut = await call(
    "PUT",
    "/v1/share/snapshot",
    { peer_account_id: asker.accountId, payload: { mileage: 12 } },
    owner.token,
  );
  assert.equal(okPut.status, 200);

  // 反过来：asker 想写给 owner —— **没有这个授权**
  const badPut = await call(
    "PUT",
    "/v1/share/snapshot",
    { peer_account_id: owner.accountId, payload: { mileage: 12 } },
    asker.token,
  );
  assert.equal(badPut.status, 403, "方向反了居然也允许？");

  // 正确：asker 读 owner 的
  const okGet = await call(
    "GET",
    "/v1/share/snapshot?peer_account_id=" + owner.accountId,
    undefined,
    asker.token,
  );
  assert.equal(okGet.status, 200);

  // 反过来：owner 读 asker 的 —— 没有数据也没有授权
  const badGet = await call(
    "GET",
    "/v1/share/snapshot?peer_account_id=" + asker.accountId,
    undefined,
    owner.token,
  );
  assert.equal(badGet.status, 403, "方向反了居然也能读？");
});
