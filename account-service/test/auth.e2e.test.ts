// -*- coding: utf-8 -*-
// 端到端：真的服务 + 真的 MySQL。
//
// 为什么不用 mock 库：
//     这个服务一半的价值就在**跟 MySQL 的配合**——
//     生成列模拟的部分唯一索引、级联删除、UTC 时区、DECIMAL/DATETIME 的取回形态，
//     这些 mock 一个都测不出来。mock 过的服务上线照样炸。
//
// 库是**临时库**，跑完就删——不碰用户自己的库。

import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { createConnection } from "mysql2/promise";
import { startServer, type ServerHandle } from "../src/server.ts";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));
const SCHEMA_FILE = join(REPO_ROOT, "docs", "schema.mysql.sql");
const DB = process.env["TC_TEST_DB"] ?? "tc_account_test";

const MYSQL = {
  host: process.env["MYSQL_HOST"] ?? "127.0.0.1",
  port: Number.parseInt(process.env["MYSQL_PORT"] ?? "3306", 10),
  user: process.env["MYSQL_USER"] ?? "root",
  password: process.env["MYSQL_PASSWORD"] ?? "",
};

let server: ServerHandle;
let base = "";

before(async () => {
  // 建临时库 + 灌 schema
  const admin = await createConnection({ ...MYSQL, multipleStatements: true });
  await admin.query("DROP DATABASE IF EXISTS " + DB);
  await admin.query("CREATE DATABASE " + DB + " CHARACTER SET utf8mb4");
  await admin.query("USE " + DB);
  await admin.query(readFileSync(SCHEMA_FILE, "utf8"));
  await admin.end();

  // 起服务（环境变量要在 startServer 之前设好）
  process.env["MYSQL_DATABASE"] = DB;
  process.env["TC_ACC_PORT"] = "0";
  process.env["TC_JWT_SECRET"] = "test-secret-not-a-real-one";
  process.env["TC_MAX_FAILED_LOGINS"] = "3";
  process.env["TC_LOCK_MINUTES"] = "15";
  process.env["TC_REFRESH_GRACE_SEC"] = "60";
  server = await startServer();
  base = server.url;
});

after(async () => {
  if (server) await server.close();
  const admin = await createConnection(MYSQL);
  await admin.query("DROP DATABASE IF EXISTS " + DB);
  await admin.end();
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

const MEMBER_A = "u_aaaaaaaaaa";
const MEMBER_B = "u_bbbbbbbbbb";

test("健康检查：版本握手", async () => {
  const r = await call("GET", "/v1/health");
  assert.equal(r.status, 200);
  assert.equal(r.body["ok"], true);
  assert.equal(r.body["contract_version"], "v1");
});

test("注册：拿到令牌", async () => {
  const r = await call("POST", "/v1/auth/register", {
    phone: "13800138000",
    password: "correct horse",
    member_id: MEMBER_A,
    platform: "android",
  });
  assert.equal(r.status, 200);
  assert.ok(typeof r.body["access_token"] === "string");
  assert.ok(typeof r.body["refresh_token"] === "string");
  assert.equal(r.body["expires_in"], 900);
});

test("注册：同一个手机号再来一次 -> 冲突", async () => {
  const r = await call("POST", "/v1/auth/register", {
    phone: "138-0013-8000", // 写法不同，但归一之后是同一个号
    password: "correct horse",
    member_id: "u_cccccccccc",
    platform: "android",
  });
  assert.equal(r.status, 409);
  assert.equal(r.body["error_code"], "conflict");
});

test("注册：密码太短 -> 协议错", async () => {
  const r = await call("POST", "/v1/auth/register", {
    phone: "13900139000",
    password: "short",
    member_id: "u_dddddddddd",
    platform: "android",
  });
  assert.equal(r.status, 400);
  assert.equal(r.body["error_code"], "protocol");
});

test("注册：缺字段 -> 协议错（契约校验拦住了）", async () => {
  const r = await call("POST", "/v1/auth/register", { phone: "13900139000" });
  assert.equal(r.status, 400);
  assert.equal(r.body["error_code"], "protocol");
});

test("没有令牌 -> 401", async () => {
  const r = await call("GET", "/v1/me");
  assert.equal(r.status, 401);
  assert.equal(r.body["error_code"], "unauthorized");
});

test("令牌不对 -> 401", async () => {
  const r = await call("GET", "/v1/me", undefined, "not-a-token");
  assert.equal(r.status, 401);
});

test("注册完的账号：me 能看到自己", async () => {
  const reg = await call("POST", "/v1/auth/register", {
    phone: "13700137000",
    password: "correct horse",
    member_id: MEMBER_B,
    platform: "android",
  });
  const token = reg.body["access_token"] as string;

  const r = await call("GET", "/v1/me", undefined, token);
  assert.equal(r.status, 200);
  const account = r.body["account"] as Record<string, unknown>;
  assert.equal(account["phone"], "13700137000");
  assert.match(String(account["id"]), /^acc_[0-9a-f]{12}$/);
  assert.ok(Array.isArray(r.body["devices"]));
  const binding = r.body["binding"] as Record<string, unknown>;
  assert.equal(binding["bound"], false);
  const share = r.body["share_settings"] as Record<string, unknown>;
  assert.equal(share["enabled"], false);
  assert.deepEqual(share["fields"], []);
});

test("改资料：昵称能存住", async () => {
  const reg = await call("POST", "/v1/auth/register", {
    phone: "13600136000",
    password: "correct horse",
    member_id: "u_eeeeeeeeee",
    platform: "android",
  });
  const token = reg.body["access_token"] as string;

  const r = await call("PUT", "/v1/me/profile", { display_name: "小椅" }, token);
  assert.equal(r.status, 200);
  assert.equal(r.body["display_name"], "小椅");

  const me = await call("GET", "/v1/me", undefined, token);
  const devices = me.body["devices"] as Array<Record<string, unknown>>;
  assert.equal(devices[0]?.["display_name"], "小椅");
});

test("登录：密码不对 -> 401", async () => {
  const r = await call("POST", "/v1/auth/login", {
    phone: "13800138000",
    password: "wrong horse",
    member_id: MEMBER_A,
    platform: "android",
  });
  assert.equal(r.status, 401);
  assert.equal(r.body["error_code"], "unauthorized");
});

test("登录：对的 -> 拿到新令牌", async () => {
  const r = await call("POST", "/v1/auth/login", {
    phone: "13800138000",
    password: "correct horse",
    member_id: MEMBER_A,
    platform: "android",
  });
  assert.equal(r.status, 200);
  assert.ok(typeof r.body["access_token"] === "string");
  assert.ok(typeof r.body["refresh_token"] === "string");
});

test("刷新：换一对新令牌，而且**轮换**了", async () => {
  const login = await call("POST", "/v1/auth/login", {
    phone: "13800138000",
    password: "correct horse",
    member_id: MEMBER_A,
    platform: "android",
  });
  const oldRefresh = login.body["refresh_token"] as string;

  const r = await call("POST", "/v1/auth/refresh", { refresh_token: oldRefresh });
  assert.equal(r.status, 200);
  const newRefresh = r.body["refresh_token"] as string;
  assert.notEqual(newRefresh, oldRefresh);
  assert.ok(typeof r.body["access_token"] === "string");

  // 旧令牌在**宽限期**内还能用一次
  //   （服务已经把新令牌发出去了、响应丢在半路时的保险）
  const again = await call("POST", "/v1/auth/refresh", { refresh_token: oldRefresh });
  assert.equal(again.status, 200);
});

test("刷新：完全没见过的令牌 -> 401", async () => {
  const r = await call("POST", "/v1/auth/refresh", { refresh_token: "nope" });
  assert.equal(r.status, 401);
});

test("注销：吊销之后刷新令牌就废了", async () => {
  const login = await call("POST", "/v1/auth/login", {
    phone: "13800138000",
    password: "correct horse",
    member_id: MEMBER_A,
    platform: "android",
  });
  const refresh = login.body["refresh_token"] as string;

  const out = await call("POST", "/v1/auth/logout", { refresh_token: refresh });
  assert.equal(out.status, 200);
  assert.equal(out.body["ok"], true);

  const r = await call("POST", "/v1/auth/refresh", { refresh_token: refresh });
  assert.equal(r.status, 401);
});

test("注销：重复注销也回 ok（幂等）", async () => {
  const r = await call("POST", "/v1/auth/logout", { refresh_token: "whatever" });
  assert.equal(r.status, 200);
  assert.equal(r.body["ok"], true);
});

test("撞库：连续失败够数就锁住", async () => {
  const reg = await call("POST", "/v1/auth/register", {
    phone: "13500135000",
    password: "correct horse",
    member_id: "u_ffffffffff",
    platform: "android",
  });
  assert.equal(reg.status, 200);

  // TC_MAX_FAILED_LOGINS = 3
  for (let i = 0; i < 3; i++) {
    const bad = await call("POST", "/v1/auth/login", {
      phone: "13500135000",
      password: "wrong",
      member_id: "u_ffffffffff",
      platform: "android",
    });
    assert.equal(bad.status, 401);
  }

  // 锁住了：密码对的也进不去
  const good = await call("POST", "/v1/auth/login", {
    phone: "13500135000",
    password: "correct horse",
    member_id: "u_ffffffffff",
    platform: "android",
  });
  assert.equal(good.status, 401);
});

test("未知端点 -> 404", async () => {
  const r = await call("GET", "/v1/nope");
  assert.equal(r.status, 404);
});

// 「契约里有但还没实现的端点 -> 501」这条搬到 test/router.test.ts 了——
//   因为**所有端点都做完了**，没法再从端到端调到一个「还没做」的端点。
//   那个机制改由直接测路由器来守。

test("错误响应里带 trace_id（用户报障时能直接报出来）", async () => {
  const r = await call("GET", "/v1/me");
  assert.equal(r.status, 401);
  assert.ok(typeof r.body["trace_id"] === "string");
  assert.ok(String(r.body["trace_id"]).length > 0);
});
