// -*- coding: utf-8 -*-
// 中转信箱组：端到端（真服务 + 真 MySQL）。
//
// 这个组的规矩跟别处不一样，要盯的是：
//
//   1. **只准投给绑定对象**（不然就是陌生人传消息的入口）
//   2. **GET 是只读的** —— 客户端崩了不能丢消息
//   3. **确认消费才真删** —— 不留历史靠「过期即删」
//   4. **撤回**：对方看过了就撤不回
//   5. **大小上限** —— 防滥用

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
  db = await makeTempDb("tc_account_relay");
  process.env["MYSQL_DATABASE"] = db.db;
  process.env["TC_ACC_PORT"] = "0";
  process.env["TC_JWT_SECRET"] = "test-secret-not-a-real-one";
  process.env["TC_CLEANUP_INTERVAL_SEC"] = "0"; // 测试里手动跑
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

/** 一对绑定好的伴侣。 */
async function couple(): Promise<{
  a: { token: string; accountId: string };
  b: { token: string; accountId: string };
}> {
  const a = await register("小椅");
  const b = await register("小桌");
  const req = await call("POST", "/v1/bind/request", {}, a.token);
  await call("POST", "/v1/bind/redeem", { code: req.body["code"] }, b.token);
  const pending = await call("GET", "/v1/bind/pending", undefined, a.token);
  const list = pending.body["requests"] as Array<Record<string, unknown>>;
  await call(
    "POST",
    "/v1/bind/respond",
    { request_id: list[0]?.["id"], accept: true },
    a.token,
  );
  return { a, b };
}

// ---------------------------------------------------------------- 投递

test("投递：只能投给绑定对象", async () => {
  const a = await register();
  const stranger = await register();
  const r = await call(
    "POST",
    "/v1/relay/push",
    { to_account_id: stranger.accountId, kind: "hint", payload: { text: "hi" } },
    a.token,
  );
  assert.equal(r.status, 403, "没绑定也能投？");
  assert.equal(r.body["error_code"], "privacy");
});

test("投递：不能往自己的信箱里投", async () => {
  const a = await register();
  const r = await call(
    "POST",
    "/v1/relay/push",
    { to_account_id: a.accountId, kind: "hint", payload: { text: "hi" } },
    a.token,
  );
  assert.equal(r.status, 400);
});

test("投递：成功 -> 对方信箱里能取到", async () => {
  const { a, b } = await couple();
  const push = await call(
    "POST",
    "/v1/relay/push",
    {
      to_account_id: b.accountId,
      kind: "hint",
      payload: { text: "今天有点累", label: "self_setback" },
    },
    a.token,
  );
  assert.equal(push.status, 200, JSON.stringify(push.body));
  assert.equal(push.body["delivered"], true);
  assert.ok(push.body["id"]);

  const inbox = await call("GET", "/v1/relay/inbox", undefined, b.token);
  assert.equal(inbox.status, 200);
  // 信箱里还有配对流程的通知，按 kind 过滤出提示
  const all = inbox.body["items"] as Array<Record<string, unknown>>;
  const items = all.filter((i) => i["kind"] === "hint");
  assert.equal(items.length, 1);
  const payload = items[0]?.["payload"] as Record<string, unknown>;
  assert.equal(payload["text"], "今天有点累");
});

test("投递：内容太大 -> 400", async () => {
  const { a, b } = await couple();
  const r = await call(
    "POST",
    "/v1/relay/push",
    {
      to_account_id: b.accountId,
      kind: "hint",
      payload: { text: "x".repeat(5000) },
    },
    a.token,
  );
  assert.equal(r.status, 400);
});

test("投递：kind 不合法 -> 契约直接拒", async () => {
  const { a, b } = await couple();
  const r = await call(
    "POST",
    "/v1/relay/push",
    { to_account_id: b.accountId, kind: "随便什么", payload: {} },
    a.token,
  );
  assert.equal(r.status, 400);
});

// ---------------------------------------------------------------- 取 / 确认

test("取信箱：**只读** —— 客户端崩了不能丢消息", async () => {
  const { a, b } = await couple();
  await call(
    "POST",
    "/v1/relay/push",
    { to_account_id: b.accountId, kind: "hint", payload: { text: "别丢我" } },
    a.token,
  );

  const first = await call("GET", "/v1/relay/inbox", undefined, b.token);
  const second = await call("GET", "/v1/relay/inbox", undefined, b.token);
  assert.equal(first.status, 200);
  assert.equal(second.status, 200);
  const f1 = (first.body["items"] as Array<Record<string, unknown>>).filter(
    (i) => i["kind"] === "hint",
  );
  const f2 = (second.body["items"] as Array<Record<string, unknown>>).filter(
    (i) => i["kind"] === "hint",
  );
  assert.equal(f1.length, 1);
  assert.equal(f2.length, 1, "第二次取就没了？—— 客户端崩一下消息就没了");
  // id 一样 -> 客户端按 id 去重就行
  assert.equal(f1[0]?.["id"], f2[0]?.["id"]);
});

test("确认消费 -> 真的删掉了", async () => {
  const { a, b } = await couple();
  const push = await call(
    "POST",
    "/v1/relay/push",
    { to_account_id: b.accountId, kind: "hint", payload: { text: "吃掉我" } },
    a.token,
  );
  const id = push.body["id"] as string;

  const del = await call("DELETE", "/v1/relay/" + id, undefined, b.token);
  assert.equal(del.status, 200);
  assert.equal(del.body["ok"], true);

  const [rows] = await db.pool.execute<RowDataPacket[]>(
    "SELECT COUNT(*) AS n FROM relay_item WHERE id = ?",
    [id],
  );
  assert.equal(Number(rows[0]?.["n"]), 0, "确认消费了还在库里");

  const inbox = await call("GET", "/v1/relay/inbox", undefined, b.token);
  const items = (inbox.body["items"] as Array<Record<string, unknown>>).filter(
    (i) => i["kind"] === "hint",
  );
  assert.equal(items.length, 0);
});

test("确认消费：只能收件人做", async () => {
  const { a, b } = await couple();
  const push = await call(
    "POST",
    "/v1/relay/push",
    { to_account_id: b.accountId, kind: "hint", payload: { text: "x" } },
    a.token,
  );
  const id = push.body["id"] as string;
  // 第三方来删 -> 说「没有」
  const stranger = await register();
  const wrong = await call("DELETE", "/v1/relay/" + id, undefined, stranger.token);
  assert.equal(wrong.status, 404);
});

test("撤回：对方还没取走 -> 撤得回", async () => {
  const { a, b } = await couple();
  const push = await call(
    "POST",
    "/v1/relay/push",
    { to_account_id: b.accountId, kind: "hint", payload: { text: "x" } },
    a.token,
  );
  const id = push.body["id"] as string;

  const del = await call("DELETE", "/v1/relay/" + id, undefined, a.token);
  assert.equal(del.status, 200);

  const [rows] = await db.pool.execute<RowDataPacket[]>(
    "SELECT COUNT(*) AS n FROM relay_item WHERE id = ?",
    [id],
  );
  assert.equal(Number(rows[0]?.["n"]), 0);
});

test("撤回：对方已经取走了 -> 撤不回", async () => {
  const { a, b } = await couple();
  const push = await call(
    "POST",
    "/v1/relay/push",
    { to_account_id: b.accountId, kind: "hint", payload: { text: "x" } },
    a.token,
  );
  const id = push.body["id"] as string;

  // 对方取一次（标记「看过了」）
  await call("GET", "/v1/relay/inbox", undefined, b.token);

  const del = await call("DELETE", "/v1/relay/" + id, undefined, a.token);
  assert.equal(del.status, 409, "对方都取走了居然撤回了？");
  assert.equal(del.body["error_code"], "conflict");
});

// ---------------------------------------------------------------- 清理

test("清理：过期的信箱件会被删掉（不留历史靠它兑现）", async () => {
  const { a, b } = await couple();
  await call(
    "POST",
    "/v1/relay/push",
    { to_account_id: b.accountId, kind: "hint", payload: { text: "x" } },
    a.token,
  );
  // 把 TTL 推到过去
  await db.pool.execute(
    "UPDATE relay_item SET expires_at = DATE_SUB(NOW(3), INTERVAL 1 MINUTE)",
  );

  await server.cleanup.run();

  const [rows] = await db.pool.execute<RowDataPacket[]>(
    "SELECT COUNT(*) AS n FROM relay_item",
  );
  assert.equal(Number(rows[0]?.["n"]), 0, "过期了还在库里");
});
