// -*- coding: utf-8 -*-
// 约会邀请组：端到端（真服务 + 真 MySQL）。
//
// 重点是**三个时间**和**约会窗口**：
//
//   start_at    约会开始
//   minutes     持续多久
//   expires_at  邀请本身的答复期限
//
// 以及窗口 = [start_at - 30 分钟, start_at + minutes]。
// 窗口没开 -> 共享实时位置一律拒绝。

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
/** 几小时后的 ISO 时间。 */
function inHours(h: number): string {
  return new Date(Date.now() + h * 3600_000).toISOString();
}

before(async () => {
  db = await makeTempDb("tc_account_date");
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

// ---------------------------------------------------------------- 发起

test("发起约会：不能约自己", async () => {
  const a = await register();
  const r = await call(
    "POST",
    "/v1/date-invite",
    { target_account_id: a.accountId, start_at: inHours(2) },
    a.token,
  );
  assert.equal(r.status, 400);
});

test("发起约会：start_at 必须在未来", async () => {
  const a = await register();
  const b = await register();
  const past = new Date(Date.now() - 3600_000).toISOString();
  const r = await call(
    "POST",
    "/v1/date-invite",
    { target_account_id: b.accountId, start_at: past },
    a.token,
  );
  assert.equal(r.status, 400);
  assert.equal(r.body["error_code"], "protocol");
});

test("发起约会：start_at 不合法 -> 400", async () => {
  const a = await register();
  const b = await register();
  const r = await call(
    "POST",
    "/v1/date-invite",
    { target_account_id: b.accountId, start_at: "下周六下午" },
    a.token,
  );
  assert.equal(r.status, 400);
});

test("发起约会：找不到的人 -> 404", async () => {
  const a = await register();
  const r = await call(
    "POST",
    "/v1/date-invite",
    { target_account_id: "acc_000000000000", start_at: inHours(2) },
    a.token,
  );
  assert.equal(r.status, 404);
});

test("发起约会：成功 -> 对方收到", async () => {
  const a = await register("小椅");
  const b = await register("小桌");
  const r = await call(
    "POST",
    "/v1/date-invite",
    { target_account_id: b.accountId, start_at: inHours(2), minutes: 120 },
    a.token,
  );
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(r.body["ok"], true);
  assert.ok(r.body["invite_id"]);

  const inbox = await call("GET", "/v1/date-invites", undefined, b.token);
  const list = inbox.body["inbox"] as Array<Record<string, unknown>>;
  assert.equal(list.length, 1);
  assert.equal(list[0]?.["state"], "pending");
  assert.equal(list[0]?.["minutes"], 120);
  assert.equal(list[0]?.["from_name"], "小椅");
  assert.ok(list[0]?.["start_at"], "没有开始时刻");
});

test("发起约会：幂等（同一个人重复约，不产生第二条待办）", async () => {
  const a = await register();
  const b = await register();
  const first = await call(
    "POST",
    "/v1/date-invite",
    { target_account_id: b.accountId, start_at: inHours(2) },
    a.token,
  );
  const second = await call(
    "POST",
    "/v1/date-invite",
    { target_account_id: b.accountId, start_at: inHours(3) },
    a.token,
  );
  assert.equal(second.status, 200);
  assert.equal(second.body["invite_id"], first.body["invite_id"]);

  const inbox = await call("GET", "/v1/date-invites", undefined, b.token);
  const list = inbox.body["inbox"] as Array<Record<string, unknown>>;
  assert.equal(list.length, 1, "对方收件箱里有两条");
});

test("发起约会：拉黑之后不能约", async () => {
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
    "/v1/date-invite",
    { target_account_id: b.accountId, start_at: inHours(2) },
    a.token,
  );
  assert.equal(r.status, 403);
  assert.equal(r.body["error_code"], "privacy");
});

// ---------------------------------------------------------------- 拍板

test("拍板：只有被邀请方能处理", async () => {
  const a = await register();
  const b = await register();
  const inv = await call(
    "POST",
    "/v1/date-invite",
    { target_account_id: b.accountId, start_at: inHours(2) },
    a.token,
  );
  const wrong = await call(
    "POST",
    "/v1/date-invite/respond",
    { invite_id: inv.body["invite_id"], accept: true },
    a.token,
  );
  assert.equal(wrong.status, 404);
});

test("拍板：答应 -> 会话窗口 = start_at + minutes", async () => {
  const a = await register();
  const b = await register();
  const inv = await call(
    "POST",
    "/v1/date-invite",
    { target_account_id: b.accountId, start_at: inHours(2), minutes: 120 },
    a.token,
  );
  const res = await call(
    "POST",
    "/v1/date-invite/respond",
    { invite_id: inv.body["invite_id"], accept: true },
    b.token,
  );
  assert.equal(res.status, 200);
  assert.equal(res.body["state"], "accepted");

  const [rows] = await db.pool.execute<RowDataPacket[]>(
    "SELECT accepted_at, session_expires_at FROM date_invite WHERE id = ?",
    [String(inv.body["invite_id"])],
  );
  assert.ok(rows[0]?.["accepted_at"], "没记 accepted_at");
  assert.ok(rows[0]?.["session_expires_at"], "没算会话窗口");

  // 窗口截止 = start_at + minutes
  const [rows2] = await db.pool.execute<RowDataPacket[]>(
    "SELECT TIMESTAMPDIFF(MINUTE, start_at, session_expires_at) AS m FROM date_invite WHERE id = ?",
    [String(inv.body["invite_id"])],
  );
  assert.equal(Number(rows2[0]?.["m"]), 120, "会话窗口时长不对");
});

test("拍板：幂等", async () => {
  const a = await register();
  const b = await register();
  const inv = await call(
    "POST",
    "/v1/date-invite",
    { target_account_id: b.accountId, start_at: inHours(2) },
    a.token,
  );
  const first = await call(
    "POST",
    "/v1/date-invite/respond",
    { invite_id: inv.body["invite_id"], accept: true },
    b.token,
  );
  const second = await call(
    "POST",
    "/v1/date-invite/respond",
    { invite_id: inv.body["invite_id"], accept: true },
    b.token,
  );
  assert.equal(first.status, 200);
  assert.equal(second.status, 200);
  assert.equal(second.body["state"], "accepted");
});

test("拍板：拒绝 -> 发起方那边显示 declined", async () => {
  const a = await register();
  const b = await register();
  const inv = await call(
    "POST",
    "/v1/date-invite",
    { target_account_id: b.accountId, start_at: inHours(2) },
    a.token,
  );
  const res = await call(
    "POST",
    "/v1/date-invite/respond",
    { invite_id: inv.body["invite_id"], accept: false },
    b.token,
  );
  assert.equal(res.status, 200);
  assert.equal(res.body["state"], "declined");

  const outbox = await call("GET", "/v1/date-invites", undefined, a.token);
  const list = outbox.body["outbox"] as Array<Record<string, unknown>>;
  assert.equal(list.length, 1);
  assert.equal(list[0]?.["state"], "declined");
});

test("拍板：约会时间已经过去了 -> 不能答应", async () => {
  const a = await register();
  const b = await register();
  // start_at 在 1 分钟后 —— 造邀请时还没过去，等它过去再答复
  const soon = new Date(Date.now() + 60_000).toISOString();
  const inv = await call(
    "POST",
    "/v1/date-invite",
    { target_account_id: b.accountId, start_at: soon },
    a.token,
  );
  assert.equal(inv.status, 200);

  // 把 start_at 推到过去（模拟时间流逝）
  await db.pool.execute(
    "UPDATE date_invite SET start_at = DATE_SUB(NOW(3), INTERVAL 1 HOUR) WHERE id = ?",
    [String(inv.body["invite_id"])],
  );

  const res = await call(
    "POST",
    "/v1/date-invite/respond",
    { invite_id: inv.body["invite_id"], accept: true },
    b.token,
  );
  assert.equal(res.status, 410);
  assert.equal(res.body["error_code"], "expired");
});

// ---------------------------------------------------------------- 窗口

test("约会窗口：没到时间不开，到了才开", async () => {
  const a = await register();
  const b = await register();
  const inv = await call(
    "POST",
    "/v1/date-invite",
    { target_account_id: b.accountId, start_at: inHours(5) },
    a.token,
  );
  await call(
    "POST",
    "/v1/date-invite/respond",
    { invite_id: inv.body["invite_id"], accept: true },
    b.token,
  );

  const [before] = await db.pool.execute<RowDataPacket[]>(
    `SELECT COUNT(*) AS n FROM date_invite
      WHERE state = 'accepted'
        AND DATE_SUB(start_at, INTERVAL 30 MINUTE) <= NOW(3)
        AND session_expires_at > NOW(3)`,
  );
  assert.equal(Number(before[0]?.["n"]), 0, "约会还没开始，窗口怎么就开了");

  // 把 start_at 挪到 10 分钟后 -> 窗口开了
  await db.pool.execute(
    "UPDATE date_invite SET start_at = DATE_ADD(NOW(3), INTERVAL 10 MINUTE) WHERE id = ?",
    [String(inv.body["invite_id"])],
  );
  const [after] = await db.pool.execute<RowDataPacket[]>(
    `SELECT COUNT(*) AS n FROM date_invite
      WHERE state = 'accepted'
        AND DATE_SUB(start_at, INTERVAL 30 MINUTE) <= NOW(3)
        AND session_expires_at > NOW(3)`,
  );
  assert.equal(Number(after[0]?.["n"]), 1, "提前 30 分钟了，窗口还没开？");
});
