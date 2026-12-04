// -*- coding: utf-8 -*-
// 数据迁移组：端到端（真服务 + 真 MySQL）。
//
// 这个组的第一原则：**服务器只见密文**。
// 所以测的重点是：
//
//   1. 传上来的是密文，服务端**不解密、不存口令**
//   2. 服务端该做的校验做了：size_bytes 对不对、base64 合不合法、大小上限
//   3. **只有 owner 能下载**（id 不可枚举不等于不能猜）
//   4. 幂等：网络重试上传同一个包 -> 只留一份
//   5. 过期自动清掉

import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { startServer, type ServerHandle } from "../src/server.ts";
import { makeTempDb, type TempDb } from "./helpers/temp-db.ts";
import type { RowDataPacket } from "mysql2/promise";

let db: TempDb;
let server: ServerHandle;
let base = "";

let seq = 0;
function memberId(): string {
  seq += 1;
  const tail = seq.toString(16).padStart(2, "0");
  // u_ + 正好 10 位十六进制
  return "u_" + ("a" + "000000000").slice(0, 8) + tail;
}
function phone(): string {
  seq += 1;
  return "139" + String(10000000 + seq);
}

/** 一份"密文"（内容随便，反正是不可解的字节）。 */
function fakeCipher(n = 64): Buffer {
  return Buffer.from(Array.from({ length: n }, (_, i) => (i * 37 + 11) % 251));
}

before(async () => {
  db = await makeTempDb("tc_account_migration");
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

async function register(): Promise<{ token: string; accountId: string }> {
  const r = await call("POST", "/v1/auth/register", {
    phone: phone(),
    password: "correct horse",
    member_id: memberId(),
    platform: "android",
  });
  assert.equal(r.status, 200, "注册失败：" + JSON.stringify(r.body));
  return {
    token: r.body["access_token"] as string,
    accountId: (r.body["account"] as Record<string, unknown>)["id"] as string,
  };
}

function uploadBody(content: Buffer) {
  return {
    items: ["memories", "chat"],
    salt: "salt1234",
    nonce: "nonce1234",
    size_bytes: content.byteLength,
    content_base64: content.toString("base64"),
  };
}

// ---------------------------------------------------------------- 上传

test("上传：成功 -> 返回包 id", async () => {
  const a = await register();
  const r = await call(
    "POST",
    "/v1/migration/upload",
    uploadBody(fakeCipher()),
    a.token,
  );
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.ok(r.body["package_id"]);
  assert.ok(r.body["expires_at"]);
});

test("上传：**幂等** —— 同样的内容只留一份", async () => {
  const a = await register();
  const content = fakeCipher(128);
  const first = await call("POST", "/v1/migration/upload", uploadBody(content), a.token);
  const second = await call("POST", "/v1/migration/upload", uploadBody(content), a.token);
  assert.equal(first.status, 200);
  assert.equal(second.status, 200);
  assert.equal(
    second.body["package_id"],
    first.body["package_id"],
    "同样的内容产生了两个包",
  );

  const [rows] = await db.pool.execute<RowDataPacket[]>(
    "SELECT COUNT(*) AS n FROM migration_package WHERE owner_account_id = ?",
    [a.accountId],
  );
  assert.equal(Number(rows[0]?.["n"]), 1);
});

test("上传：size_bytes 对不上 -> 400", async () => {
  const a = await register();
  const content = fakeCipher();
  const body = uploadBody(content);
  body.size_bytes = content.byteLength + 100;
  const r = await call("POST", "/v1/migration/upload", body, a.token);
  assert.equal(r.status, 400);
  assert.equal(r.body["error_code"], "protocol");
});

test("上传：base64 不合法 -> 400", async () => {
  const a = await register();
  const body = uploadBody(fakeCipher());
  body.content_base64 = "这不是 base64 !!!";
  const r = await call("POST", "/v1/migration/upload", body, a.token);
  assert.equal(r.status, 400);
});

test("上传：缺 salt / nonce -> 400", async () => {
  const a = await register();
  const body = uploadBody(fakeCipher());
  delete (body as Record<string, unknown>)["salt"];
  const r = await call("POST", "/v1/migration/upload", body, a.token);
  assert.equal(r.status, 400);
});

test("上传：太大 -> 400", async () => {
  const a = await register();
  const body = uploadBody(fakeCipher(32 * 1024 * 1024));
  const r = await call("POST", "/v1/migration/upload", body, a.token);
  assert.equal(r.status, 400);
});

// ---------------------------------------------------------------- 读 / 下载

test("读信息：只有 owner 能看", async () => {
  const a = await register();
  const other = await register();
  const up = await call("POST", "/v1/migration/upload", uploadBody(fakeCipher()), a.token);
  const id = up.body["package_id"] as string;

  const mine = await call("GET", "/v1/migration/" + id, undefined, a.token);
  assert.equal(mine.status, 200);
  assert.deepEqual(mine.body["items"], ["memories", "chat"]);

  // 别人的包 -> 说「没有」，不泄露它存不存在
  const theirs = await call("GET", "/v1/migration/" + id, undefined, other.token);
  assert.equal(theirs.status, 404);
  assert.equal(theirs.body["error_code"], "not_found");
});

test("下载：密文原样拿回来", async () => {
  const a = await register();
  const content = fakeCipher(256);
  const up = await call("POST", "/v1/migration/upload", uploadBody(content), a.token);
  const id = up.body["package_id"] as string;

  const dl = await call("GET", "/v1/migration/" + id + "/download", undefined, a.token);
  assert.equal(dl.status, 200);
  assert.equal(dl.body["salt"], "salt1234");
  assert.equal(dl.body["nonce"], "nonce1234");
  assert.deepEqual(dl.body["items"], ["memories", "chat"]);
  const back = Buffer.from(String(dl.body["content_base64"]), "base64");
  assert.ok(back.equals(content), "密文没原样拿回来");
});

test("下载：只有 owner 能下", async () => {
  const a = await register();
  const other = await register();
  const up = await call("POST", "/v1/migration/upload", uploadBody(fakeCipher()), a.token);
  const id = up.body["package_id"] as string;
  const r = await call("GET", "/v1/migration/" + id + "/download", undefined, other.token);
  assert.equal(r.status, 404);
});

test("删掉：之后就读不到了", async () => {
  const a = await register();
  const up = await call("POST", "/v1/migration/upload", uploadBody(fakeCipher()), a.token);
  const id = up.body["package_id"] as string;

  const del = await call("DELETE", "/v1/migration/" + id, undefined, a.token);
  assert.equal(del.status, 200);
  assert.equal(del.body["ok"], true);

  const after = await call("GET", "/v1/migration/" + id, undefined, a.token);
  assert.equal(after.status, 404);

  const [rows] = await db.pool.execute<RowDataPacket[]>(
    "SELECT COUNT(*) AS n FROM migration_package WHERE id = ?",
    [id],
  );
  assert.equal(Number(rows[0]?.["n"]), 0);
});

test("删掉：别人的包 -> 404", async () => {
  const a = await register();
  const other = await register();
  const up = await call("POST", "/v1/migration/upload", uploadBody(fakeCipher()), a.token);
  const id = up.body["package_id"] as string;
  const r = await call("DELETE", "/v1/migration/" + id, undefined, other.token);
  assert.equal(r.status, 404);
});

test("服务器不存口令（表里没有口令相关的东西）", async () => {
  const [cols] = await db.pool.query(
    "SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_NAME = 'migration_package'",
  );
  const names = (cols as unknown as Array<{ COLUMN_NAME: string }>).map(
    (c) => c.COLUMN_NAME,
  );
  for (const bad of ["passphrase", "password", "passwd", "key"]) {
    assert.ok(
      !names.includes(bad),
      "migration_package 里不该有 " + bad + " 这一列",
    );
  }
});

test("清理：过期的迁移包会被删掉", async () => {
  const a = await register();
  await call("POST", "/v1/migration/upload", uploadBody(fakeCipher()), a.token);
  await db.pool.execute(
    "UPDATE migration_package SET expires_at = DATE_SUB(NOW(3), INTERVAL 1 DAY)",
  );
  await server.cleanup.run();
  const [rows] = await db.pool.execute<RowDataPacket[]>(
    "SELECT COUNT(*) AS n FROM migration_package WHERE owner_account_id = ?",
    [a.accountId],
  );
  assert.equal(Number(rows[0]?.["n"]), 0);
});
