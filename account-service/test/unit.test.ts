// -*- coding: utf-8 -*-
// 不碰数据库的部分先测：令牌、口令、id、手机号规范化。
//
// 为什么先测这些：
//     它们是**纯函数**，错了会一路错到底，而且很难从端到端的现象里看出来
//     （「登不进去」可能是网络、可能是数据库、也可能是 scrypt 参数写反了）。
//     纯函数单独测，坏了就一定是它。

import { test } from "node:test";
import assert from "node:assert/strict";
import { signAccessToken, verifyAccessToken, newRefreshToken } from "../src/jwt.ts";
import { hashPassword, verifyPassword, hashRefreshToken } from "../src/password.ts";
import { newId, ID } from "../src/ids.ts";
import { normalizePhone } from "../src/routes/auth.ts";
import { deriveKeys } from "../src/keys.ts";
import { loadConfig } from "../src/config.ts";

const SECRET = "test-secret-not-a-real-one";
const SCRYPT = { N: 1024, r: 8, p: 1, keylen: 32 }; // 测试里用小参数，快

test("JWT：签出来的能验回来", () => {
  const claims = {
    sub: "acc_0123456789ab",
    did: "dev_0123456789ab",
    sid: "ses_0123456789ab",
    iat: Math.floor(Date.now() / 1000),
    exp: Math.floor(Date.now() / 1000) + 900,
    jti: "abc",
  };
  const token = signAccessToken(claims, SECRET);
  const back = verifyAccessToken(token, SECRET);
  assert.deepEqual(back, claims);
});

test("JWT：签名被改过 -> 验不过", () => {
  const claims = {
    sub: "acc_1",
    did: "dev_1",
    sid: "ses_1",
    iat: 0,
    exp: Math.floor(Date.now() / 1000) + 900,
    jti: "x",
  };
  const token = signAccessToken(claims, SECRET);
  const [h, p, s] = token.split(".");
  const tampered = [h, p, s!.slice(0, -2) + "aa"].join(".");
  assert.equal(verifyAccessToken(tampered, SECRET), null);
});

test("JWT：换一把密钥就验不过", () => {
  const claims = {
    sub: "acc_1",
    did: "dev_1",
    sid: "ses_1",
    iat: 0,
    exp: Math.floor(Date.now() / 1000) + 900,
    jti: "x",
  };
  const token = signAccessToken(claims, SECRET);
  assert.equal(verifyAccessToken(token, "another-secret"), null);
});

test("JWT：过期了就是 null", () => {
  const claims = {
    sub: "acc_1",
    did: "dev_1",
    sid: "ses_1",
    iat: 0,
    exp: Math.floor(Date.now() / 1000) - 1,
    jti: "x",
  };
  assert.equal(verifyAccessToken(signAccessToken(claims, SECRET), SECRET), null);
});

test("JWT：不是 JWT 的东西不炸，只是不认", () => {
  for (const junk of ["", "x", "a.b", "a.b.c.d", "...."]) {
    assert.equal(verifyAccessToken(junk, SECRET), null);
  }
});

test("口令：哈希验得过，错的验不过", async () => {
  const stored = await hashPassword("correct horse", SCRYPT);
  assert.ok(stored.startsWith("$scrypt$"));
  assert.equal(await verifyPassword("correct horse", stored), true);
  assert.equal(await verifyPassword("wrong horse", stored), false);
});

test("口令：同一个口令两次哈希不一样（盐是随机的）", async () => {
  const a = await hashPassword("same", SCRYPT);
  const b = await hashPassword("same", SCRYPT);
  assert.notEqual(a, b);
  assert.equal(await verifyPassword("same", a), true);
  assert.equal(await verifyPassword("same", b), true);
});

test("口令：存的东西坏了就当验不过，不抛异常", async () => {
  for (const junk of ["", "x", "$scrypt$", "$scrypt$a$b$c$d$e", "$bcrypt$1$2$3$4$5"]) {
    assert.equal(await verifyPassword("whatever", junk), false);
  }
});

test("口令：参数写在串里——哈希串自带 N/r/p", async () => {
  const stored = await hashPassword("x", SCRYPT);
  const parts = stored.split("$");
  assert.equal(parts.length, 7);
  assert.equal(Number(parts[2]), SCRYPT.N);
  assert.equal(Number(parts[3]), SCRYPT.r);
  assert.equal(Number(parts[4]), SCRYPT.p);
});

test("refresh 令牌：哈希是确定性的（同一个人算两次一样）", () => {
  const t = newRefreshToken();
  const pepper = deriveKeys("master").refreshPepper;
  assert.equal(hashRefreshToken(t, pepper), hashRefreshToken(t, pepper));
  assert.notEqual(hashRefreshToken(t, pepper), hashRefreshToken(t + "x", pepper));
});

test("refresh 令牌：每次都不一样", () => {
  const set = new Set<string>();
  for (let i = 0; i < 50; i++) set.add(newRefreshToken());
  assert.equal(set.size, 50);
});

test("子密钥：同一把主密钥派出来的永远一样，不同主密钥不一样", () => {
  assert.deepEqual(deriveKeys("m"), deriveKeys("m"));
  assert.notEqual(deriveKeys("m").jwt, deriveKeys("n").jwt);
  assert.notEqual(deriveKeys("m").jwt, deriveKeys("m").refreshPepper);
});

test("id：前缀 + 12 位十六进制", () => {
  const id = newId(ID.account);
  assert.match(id, /^acc_[0-9a-f]{12}$/);
  assert.notEqual(newId(ID.account), newId(ID.account));
});

test("手机号：只留数字，各种写法归一", () => {
  assert.equal(normalizePhone("138-0013-8000"), "13800138000");
  assert.equal(normalizePhone("138 0013 8000"), "13800138000");
  assert.equal(normalizePhone("+8613800138000"), "8613800138000");
  assert.equal(normalizePhone("13800138000"), "13800138000");
});

test("配置：没配密钥时现生成一把随机的——不是拿空串去派生", () => {
  // 这个洞很险：
  //   空主密钥派生出的是 HMAC-SHA256("", "tc-account-v1/jwt-access")，
  //   那是**公开可知的常量**——谁都能拿它伪造 access token。
  const saved = process.env["TC_JWT_SECRET"];
  delete process.env["TC_JWT_SECRET"];
  try {
    const a = loadConfig();
    const b = loadConfig();
    assert.equal(a.jwtSecretEphemeral, true);
    assert.ok(a.jwtSecret.length >= 32, "密钥太短");
    assert.notEqual(a.jwtSecret, b.jwtSecret, "两次启动拿到同一把密钥？");
    // 关键：派生出来的签名密钥也不能是「空主密钥」那个公开常量
    assert.notEqual(deriveKeys(a.jwtSecret).jwt, deriveKeys("").jwt);
  } finally {
    if (saved !== undefined) process.env["TC_JWT_SECRET"] = saved;
  }
});

test("配置：配了密钥就原样用", () => {
  const saved = process.env["TC_JWT_SECRET"];
  process.env["TC_JWT_SECRET"] = "a-real-secret-value";
  try {
    const cfg = loadConfig();
    assert.equal(cfg.jwtSecret, "a-real-secret-value");
    assert.equal(cfg.jwtSecretEphemeral, false);
  } finally {
    if (saved === undefined) delete process.env["TC_JWT_SECRET"];
    else process.env["TC_JWT_SECRET"] = saved;
  }
});

test("手机号：太短太长不行", () => {
  assert.equal(normalizePhone("12345"), null);
  assert.equal(normalizePhone("1".repeat(21)), null);
  assert.equal(normalizePhone(""), null);
});
