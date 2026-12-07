// -*- coding: utf-8 -*-
// 配对实时推送（SSE）：端到端（真服务 + 真 MySQL）。
//
// 为什么这个流程必须有测试：
//     配对是**两段式**的，而 SSE 只有一条连接——
//     服务端必须在**同一个连接上**推两个方向：
//       bind_request（有人来连我）给发码的那一方
//       bind_result（我发起的匹配有结果了）给拿码的那一方
//     少推一个方向，另一边就永远在干等。
//
// 这里锁住的几件事，都是**真踩过的坑**：
//   1. 去重键必须是 id + state，不能只是 id。
//      同一个请求先是 redeemed 再变成 accepted，
//      只按 id 去重的话，最后那个结果永远推不出去。
//   2. redeemed 不该推——发起方自己知道自己在等。
//      推了只会让人以为「有结果了」，其实还没有。
//   3. decided_at 不能直接 toISOString()：
//      MySQL 的 DATETIME 不保证读成 Date 对象，
//      直接调会抛「toISOString is not a function」。
//   4. 401 也要带 CORS 头——不带的话浏览器报的是
//      「Failed to fetch」，把「令牌过期」这个真原因藏起来了。

import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { startServer, type ServerHandle } from "../src/server.ts";
import { makeTempDb, type TempDb } from "./helpers/temp-db.ts";

let db: TempDb;
let server: ServerHandle;
let base = "";

let memberSeq = 0;
function memberId(prefix: "a" | "b" | "c"): string {
  memberSeq += 1;
  const tail = memberSeq.toString(16).padStart(2, "0");
  return "u_" + (prefix + "000000000").slice(0, 8) + tail;
}

before(async () => {
  db = await makeTempDb("tc_account_stream");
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
  const token = r.body["access_token"] as string;
  if (displayName) {
    await call("PUT", "/v1/me/profile", { display_name: displayName }, token);
  }
  return {
    token,
    accountId: (r.body["account"] as Record<string, unknown>)["id"] as string,
  };
}

// ---------------------------------------------------------------- SSE 客户端

interface SseEvent {
  event: string;
  data: unknown;
}

/**
 * 连上 SSE，把收到的事件攒起来。
 *
 * 不用 EventSource（Node 里也没有），自己读 ReadableStream。
 */
async function openStream(
  token: string,
): Promise<{
  events: SseEvent[];
  stop: () => void;
}> {
  const ctrl = new AbortController();
  const res = await fetch(base + "/v1/bind/stream", {
    headers: {
      authorization: "Bearer " + token,
      accept: "text/event-stream",
    },
    signal: ctrl.signal,
  });
  assert.equal(res.status, 200, "SSE 连接失败");
  assert.match(
    res.headers.get("content-type") ?? "",
    /text\/event-stream/,
    "content-type 不对",
  );
  // **实际响应也要带 CORS 头**——预检带了还不够。
  assert.ok(
    res.headers.get("access-control-allow-origin"),
    "实际响应漏了 CORS 头（浏览器会报 Failed to fetch）",
  );

  const events: SseEvent[] = [];
  const reader = res.body!.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  let event = "";
  let data = "";

  void (async () => {
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let idx: number;
        while ((idx = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, idx).replace(/\r$/, "");
          buf = buf.slice(idx + 1);
          if (line === "") {
            if (data) {
              let parsed: unknown = null;
              try {
                parsed = JSON.parse(data);
              } catch {
                /* 不是 JSON，丢掉 */
              }
              if (parsed !== null) events.push({ event: event || "message", data: parsed });
            }
            event = "";
            data = "";
            continue;
          }
          if (line.startsWith(":")) continue; // 心跳
          if (line.startsWith("event:")) event = line.slice(6).trim();
          else if (line.startsWith("data:")) data += line.slice(5).trim();
        }
      }
    } catch {
      /* 断开了，正常。 */
    }
  })();

  return { events, stop: () => ctrl.abort() };
}

/** 等某个事件出现。返回它，超时就 null。 */
async function waitEvent(
  stream: { events: SseEvent[] },
  name: string,
  timeoutMs = 8000,
): Promise<SseEvent | null> {
  const t0 = Date.now();
  for (;;) {
    const hit = stream.events.find((e) => e.event === name);
    if (hit) return hit;
    if (Date.now() - t0 > timeoutMs) return null;
    await new Promise((r) => setTimeout(r, 100));
  }
}

// ---------------------------------------------------------------- 用例

test("令牌不对 -> 401，而且要带 CORS 头", async () => {
  const res = await fetch(base + "/v1/bind/stream", {
    headers: { accept: "text/event-stream" },
  });
  assert.equal(res.status, 401);
  assert.ok(
    res.headers.get("access-control-allow-origin"),
    "401 漏了 CORS 头（浏览器会报 Failed to fetch，看不到真原因）",
  );
  await res.body?.cancel();
});

test("A 收到 bind_request（带对方昵称），B 收到 bind_result（accepted）", async () => {
  const a = await register("13800001001", memberId("a"), "小椅");
  const b = await register("13800001002", memberId("b"), "小桌");

  const sa = await openStream(a.token);
  const sb = await openStream(b.token);
  try {
    // 第一条一定是 ready
    const ready = await waitEvent(sa, "ready");
    assert.ok(ready, "没收到 ready");

    // A 要码
    const req = await call("POST", "/v1/bind/request", {}, a.token);
    assert.equal(req.status, 200);
    const code = req.body["code"] as string;

    // B 用码 -> A 应该被推 bind_request
    const red = await call("POST", "/v1/bind/redeem", { code }, b.token);
    assert.equal(red.status, 200);

    const pushed = await waitEvent(sa, "bind_request");
    assert.ok(pushed, "A 没收到 bind_request");
    const pr = pushed.data as Record<string, unknown>;
    assert.equal(pr["state"], "redeemed");
    assert.equal(pr["peer_name"], "小桌", "没带对方昵称");

    // B 这边**不该**收到 bind_request（那是 A 的方向）
    await new Promise((r) => setTimeout(r, 300));
    assert.equal(
      sb.events.filter((e) => e.event === "bind_request").length,
      0,
      "B 不该收到 bind_request",
    );

    // A 确认
    const pending = await call("GET", "/v1/bind/pending", undefined, a.token);
    const list = pending.body["requests"] as Array<Record<string, unknown>>;
    const resp = await call(
      "POST",
      "/v1/bind/respond",
      { request_id: list[0]!["id"], accept: true },
      a.token,
    );
    assert.equal(resp.status, 200);

    // **关键**：B 必须收到 accepted。
    // 去重键只按 id 的话，这个事件永远推不出去。
    const result = await waitEvent(sb, "bind_result");
    assert.ok(result, "B 没收到 bind_result");
    const rr = result.data as Record<string, unknown>;
    assert.equal(rr["state"], "accepted", "收到的不是 accepted");
    assert.equal(rr["id"], pr["id"], "事件 id 对不上");
    assert.ok(rr["decided_at"], "没有 decided_at");
    assert.match(
      String(rr["decided_at"]),
      /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}/,
      "decided_at 不是 ISO 8601",
    );

    // 也不能推「还在等」那种没结果的状态
    assert.equal(
      sb.events.filter((e) => e.event === "bind_result" && (e.data as Record<string, unknown>)["state"] === "redeemed")
        .length,
      0,
      "不该推 state=redeemed（发起方自己知道在等）",
    );
  } finally {
    sa.stop();
    sb.stop();
  }
});

test("对方拒绝 -> B 收到 bind_result（declined）", async () => {
  const a = await register("13800001003", memberId("a"), "小椅");
  const b = await register("13800001004", memberId("b"), "小桌");

  const sa = await openStream(a.token);
  const sb = await openStream(b.token);
  try {
    const req = await call("POST", "/v1/bind/request", {}, a.token);
    const code = req.body["code"] as string;
    await call("POST", "/v1/bind/redeem", { code }, b.token);

    const pushed = await waitEvent(sa, "bind_request");
    assert.ok(pushed, "A 没收到 bind_request");

    const pending = await call("GET", "/v1/bind/pending", undefined, a.token);
    const list = pending.body["requests"] as Array<Record<string, unknown>>;
    await call(
      "POST",
      "/v1/bind/respond",
      { request_id: list[0]!["id"], accept: false },
      a.token,
    );

    const result = await waitEvent(sb, "bind_result");
    assert.ok(result, "B 没收到 bind_result");
    assert.equal(
      (result.data as Record<string, unknown>)["state"],
      "declined",
      "收到的不是 declined",
    );
  } finally {
    sa.stop();
    sb.stop();
  }
});
