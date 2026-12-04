// -*- coding: utf-8 -*-
// 配对 + 拉黑：端到端（真服务 + 真 MySQL）。
//
// 这个流程是**整个产品的入口**（登录 → 匹配 → 才有后面的一切），
// 而且它是**唯一能识破冒充**的地方（双向确认）。
// 所以每一条规则都要测到。
//
// 测的规则：
//   1. 码明文只返回一次，服务器只存摘要
//   2. 码全用户唯一
//   3. 已有绑定就不能再匹配
//   4. 单向不算匹配（要双方都同意）
//   5. 两端拿到的**关系 id 一样**（这是跨设备对得上的关键）
//   6. 拉黑双向生效
//   7. 一切幂等（网络重试是常态）
//   8. 错误信息不泄露「码存不存在」

import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { startServer, type ServerHandle } from "../src/server.ts";
import { makeTempDb, type TempDb } from "./helpers/temp-db.ts";
import { deriveRelationId, inviteCodeDigest } from "../src/invite.ts";
import type { RowDataPacket } from "mysql2/promise";

let db: TempDb;
let server: ServerHandle;
let base = "";

const MEMBER_A = "u_aaaaaaaaaa";
const MEMBER_B = "u_bbbbbbbbbb";

/**
 * member_id 生成器。
 *
 * 为什么不用手写字符串：
 *     契约要求「u_ 加 10 位十六进制」—— **正好 10 位**。
 *     手写很容易多一位少一位，然后被契约校验拦成 400，
 *     报错信息还跟 member_id 没关系（"密码至少 8 位"）——
 *     排查起来很费劲。这个坑本轮真踩了一次。
 */
let memberSeq = 0;
function memberId(prefix: "a" | "b"): string {
  memberSeq += 1;
  const tail = memberSeq.toString(16).padStart(2, "0");
  return "u_" + (prefix + "000000000").slice(0, 8) + tail;
}

before(async () => {
  db = await makeTempDb("tc_account_bind");
  process.env["MYSQL_DATABASE"] = db.db;
  process.env["TC_ACC_PORT"] = "0";
  process.env["TC_JWT_SECRET"] = "test-secret-not-a-real-one";
  process.env["TC_REDEEM_RATE_MAX"] = "5";
  process.env["TC_REDEEM_RATE_WINDOW_SEC"] = "600";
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
  phone: string,
  memberIdValue: string,
  displayName?: string,
): Promise<{ token: string; accountId: string }> {
  const r = await call("POST", "/v1/auth/register", {
    phone,
    password: "correct horse",
    member_id: memberIdValue,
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

// ---------------------------------------------------------------- 主流程

test("完整配对流程：A 发码 -> B 用码 -> A 确认 -> 双向绑定", async () => {
  const a = await register("13800000001", MEMBER_A, "小椅");
  const b = await register("13800000002", MEMBER_B, "小桌");

  // 1. A 要一个码
  const req = await call("POST", "/v1/bind/request", {}, a.token);
  assert.equal(req.status, 200);
  const code = req.body["code"] as string;
  assert.match(code, /^[ABCDEFGHJKMNPQRSTUVWXYZ23456789]{8}$/);
  assert.equal(
    req.body["uri"],
    "thirdchair://join?code=" + code,
    "二维码内容不对",
  );
  assert.ok(req.body["expires_at"], "没有到期时间");

  // 2. 服务器只存摘要，明文不留
  const [rows] = await db.pool.execute<RowDataPacket[]>(
    "SELECT code_digest FROM bind_request WHERE issuer_account_id = ?",
    [a.accountId],
  );
  const digest = rows[0];
  assert.ok(digest);
  assert.equal(digest["code_digest"], inviteCodeDigest(code));
  assert.notEqual(digest["code_digest"], code, "明文落库了？");

  // 3. B 用码来 -> 单向不算匹配
  const red = await call("POST", "/v1/bind/redeem", { code }, b.token);
  assert.equal(red.status, 200);
  assert.equal(red.body["ok"], true);
  assert.equal(red.body["status"], "pending");

  // 4. 这时候还没绑定
  const bBefore = await call("GET", "/v1/bind", undefined, b.token);
  assert.equal(bBefore.status, 200);
  assert.equal(bBefore.body["bound"], false);

  // 5. A 看到待确认的请求（**带对方昵称** —— 靠它认出是不是 TA）
  const pending = await call("GET", "/v1/bind/pending", undefined, a.token);
  assert.equal(pending.status, 200);
  const list = pending.body["requests"] as Array<Record<string, unknown>>;
  assert.equal(list.length, 1);
  assert.equal(list[0]?.["peer_name"], "小桌", "没带对方昵称");
  assert.equal(list[0]?.["state"], "redeemed");

  // 6. A 确认 -> 绑定成立
  const resp = await call(
    "POST",
    "/v1/bind/respond",
    { request_id: list[0]?.["id"], accept: true },
    a.token,
  );
  assert.equal(resp.status, 200);
  assert.equal(resp.body["ok"], true);
  const relationId = resp.body["relation_id"] as string;
  assert.match(relationId, /^rel_[0-9a-f]{16}$/);

  // 7. **两端的 relation_id 必须一样** —— 这是跨设备对得上的关键
  const aView = await call("GET", "/v1/bind", undefined, a.token);
  const bView = await call("GET", "/v1/bind", undefined, b.token);
  // GET /v1/bind 直接返回 BindingView（没有 binding 外层）
  const aBind = aView.body;
  const bBind = bView.body;
  assert.equal(aBind["bound"], true);
  assert.equal(bBind["bound"], true);
  assert.equal(aBind["relation_id"], bBind["relation_id"], "两端关系 id 不一样");
  assert.equal(aBind["relation_id"], relationId);

  // 8. 而且它就是双方各自派生出来的那个值
  assert.equal(relationId, deriveRelationId(MEMBER_A, MEMBER_B));

  // 9. 对方的信息能看到
  const peer = aBind["peer"] as Record<string, unknown>;
  assert.equal(peer["member_id"], MEMBER_B);
  assert.equal(peer["name"], "小桌");

  // 10. 对方那边也看到我
  const bPeer = bBind["peer"] as Record<string, unknown>;
  assert.equal(bPeer["member_id"], MEMBER_A);
  assert.equal(bPeer["name"], "小椅");

  // 11. 通知也投递了（信箱）
  const [relay] = await db.pool.execute<RowDataPacket[]>(
    "SELECT kind, payload FROM relay_item WHERE to_account_id = ?",
    [b.accountId],
  );
  // kind 只有五种（hint/notice/match_request/share_request/date_invite），
  // 具体是什么事看 payload.event。
  // payload 是 JSON 列，mysql2 已经解析成对象了
  const events = relay.map((r) => {
    const p = r["payload"] as { event?: string };
    return String(p?.event ?? "");
  });
  assert.ok(
    events.includes("bind_accepted"),
    "通知内容不对：" + events.join(","),
  );
});

test("已有绑定就不能再要码", async () => {
  const a = await register("13800000011", memberId("a"));
  const b = await register("13800000012", memberId("b"));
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

  const again = await call("POST", "/v1/bind/request", {}, a.token);
  assert.equal(again.status, 409);
  assert.equal(again.body["error_code"], "conflict");
});

test("码不对 -> 一句统一的话，不区分「不存在 / 过期 / 用掉了」", async () => {
  const b = await register("13800000022", memberId("b"));
  const r1 = await call("POST", "/v1/bind/redeem", { code: "ZZZZ9999" }, b.token);
  const r2 = await call("POST", "/v1/bind/redeem", { code: "ABCD2345" }, b.token);
  assert.equal(r1.status, 404);
  assert.equal(r2.status, 404);
  assert.equal(
    r1.body["error_detail"],
    r2.body["error_detail"],
    "错误信息不一样 -> 能枚举码",
  );
});

test("redeem 幂等：同一个码提交两次，不会产生第二个请求", async () => {
  const a = await register("13800000031", memberId("a"));
  const b = await register("13800000032", memberId("b"));
  const req = await call("POST", "/v1/bind/request", {}, a.token);

  const first = await call(
    "POST",
    "/v1/bind/redeem",
    { code: req.body["code"] },
    b.token,
  );
  const second = await call(
    "POST",
    "/v1/bind/redeem",
    { code: req.body["code"] },
    b.token,
  );
  assert.equal(first.status, 200);
  assert.equal(second.status, 200);
  assert.equal(second.body["status"], "pending");

  const pending = await call("GET", "/v1/bind/pending", undefined, a.token);
  const list = pending.body["requests"] as Array<Record<string, unknown>>;
  assert.equal(list.length, 1, "产生了两个请求");
});

test("不能用自己的码给自己用", async () => {
  const a = await register("13800000041", memberId("a"));
  const req = await call("POST", "/v1/bind/request", {}, a.token);
  const r = await call(
    "POST",
    "/v1/bind/redeem",
    { code: req.body["code"] },
    a.token,
  );
  assert.equal(r.status, 409);
  assert.equal(r.body["error_code"], "conflict");
});

test("重新签发 -> 旧码立刻失效", async () => {
  const a = await register("13800000051", memberId("a"));
  const b = await register("13800000052", memberId("b"));
  const first = await call("POST", "/v1/bind/request", {}, a.token);
  const second = await call("POST", "/v1/bind/request", {}, a.token);
  assert.notEqual(first.body["code"], second.body["code"], "两次要码给了同一个？");

  // 旧码作废了
  const old = await call(
    "POST",
    "/v1/bind/redeem",
    { code: first.body["code"] },
    b.token,
  );
  assert.equal(old.status, 404);
  // 新码能用
  const fresh = await call(
    "POST",
    "/v1/bind/redeem",
    { code: second.body["code"] },
    b.token,
  );
  assert.equal(fresh.status, 200);
});

test("解除绑定：双方都解，且幂等", async () => {
  const a = await register("13800000061", memberId("a"));
  const b = await register("13800000062", memberId("b"));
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

  const un = await call("DELETE", "/v1/bind", undefined, a.token);
  assert.equal(un.status, 200);
  assert.equal(un.body["ok"], true);

  // 双方都不再是「已绑定」
  const aView = await call("GET", "/v1/bind", undefined, a.token);
  const bView = await call("GET", "/v1/bind", undefined, b.token);
  assert.equal(aView.body["bound"], false);
  assert.equal(bView.body["bound"], false);

  // 再解一次也回 ok（幂等）
  const again = await call("DELETE", "/v1/bind", undefined, a.token);
  assert.equal(again.status, 200);
  assert.equal(again.body["ok"], true);
});

test("拉黑：双向生效，且顺带解绑", async () => {
  const a = await register("13800000071", memberId("a"));
  const b = await register("13800000072", memberId("b"));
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

  // A 拉黑 B
  const blk = await call(
    "POST",
    "/v1/bind/block",
    { peer_account_id: b.accountId },
    a.token,
  );
  assert.equal(blk.status, 200);

  // 绑定被解掉了
  const aView = await call("GET", "/v1/bind", undefined, a.token);
  assert.equal(aView.body["bound"], false);

  // 名单里有他
  const listBlk = await call("GET", "/v1/bind/block", undefined, a.token);
  const blocked = listBlk.body["blocked"] as Array<Record<string, unknown>>;
  assert.equal(blocked.length, 1);
  assert.equal(blocked[0]?.["account_id"], b.accountId);

  // **B 不能再向 A 匹配**（拉黑是双向生效的）
  const req2 = await call("POST", "/v1/bind/request", {}, b.token);
  assert.equal(req2.status, 200);
  const red = await call(
    "POST",
    "/v1/bind/redeem",
    { code: req2.body["code"] },
    a.token,
  );
  assert.equal(red.status, 403, "拉黑之后还能匹配？");
  assert.equal(red.body["error_code"], "privacy");

  // 取消拉黑 -> 又能匹配了
  const unblk = await call(
    "DELETE",
    "/v1/bind/block",
    { peer_account_id: b.accountId },
    a.token,
  );
  assert.equal(unblk.status, 200);
  const red2 = await call(
    "POST",
    "/v1/bind/redeem",
    { code: req2.body["code"] },
    a.token,
  );
  assert.equal(red2.status, 200, "取消拉黑后还是不能匹配？");
});

test("不能拉黑自己", async () => {
  const a = await register("13800000081", memberId("a"));
  const r = await call(
    "POST",
    "/v1/bind/block",
    { peer_account_id: a.accountId },
    a.token,
  );
  assert.equal(r.status, 400);
  assert.equal(r.body["error_code"], "protocol");
});

test("只有发起方能拍板别人的请求", async () => {
  const a = await register("13800000091", memberId("a"));
  const b = await register("13800000092", memberId("b"));
  const req = await call("POST", "/v1/bind/request", {}, a.token);
  await call("POST", "/v1/bind/redeem", { code: req.body["code"] }, b.token);
  const pending = await call("GET", "/v1/bind/pending", undefined, a.token);
  const list = pending.body["requests"] as Array<Record<string, unknown>>;
  const requestId = list[0]?.["id"] as string;

  // B 不是发起方 -> 应该说「没有这个请求」，不泄露「存在但不是你的」
  const wrong = await call(
    "POST",
    "/v1/bind/respond",
    { request_id: requestId, accept: true },
    b.token,
  );
  assert.equal(wrong.status, 404);
  assert.equal(wrong.body["error_code"], "not_found");
});
