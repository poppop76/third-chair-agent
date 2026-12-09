// -*- coding: utf-8 -*-
// 聊天记录要**一直留着**。
//
// ## 病根
//
// 会话日志（state/sessions/）**只有读、没有写**——
// 引擎把每一轮写进了记忆层的话题段（episodes），
// 但那是**归纳**出来的「值得长期记住的事」，不是原始对话。
//
// 结果：聊天界面的记录是残的，重开 App 就没了。
//
// ## 现在
//
// 每一轮都写进会话日志，`GET /v1/history` 读得回来。
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { startServer, type ServerHandle } from "../src/server.ts";
import { makeIsolatedRoot, type IsolatedRoot } from "./helpers/isolated-root.ts";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));

const isolated: IsolatedRoot = makeIsolatedRoot("chat_history_root");
process.env["TC_ROOT"] = isolated.root;
process.env["TC_PYTHONPATH"] = join(REPO_ROOT, "src");
process.env["TC_MOCK"] = "1";
process.env["TC_PYTHON"] = process.env["TC_PYTHON"] ?? "python";
process.env["TC_API_TOKEN"] = "history-token";
process.env["TC_LOG_LEVEL"] = "silent";
process.env["TC_REQUEST_TIMEOUT_MS"] = "60000";

let handle: ServerHandle;

before(async () => {
  handle = await startServer();
});

after(async () => {
  await handle.close();
  isolated.dispose();
});

interface Res {
  status: number;
  body: Record<string, unknown>;
}

async function req(method: string, path: string, body?: unknown): Promise<Res> {
  const res = await fetch(`${handle.url}${path}`, {
    method,
    headers: {
      "content-type": "application/json",
      authorization: "Bearer history-token",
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
}

test("聊天记录：聊过一轮之后读得回来", async () => {
  const q = "今天有点累，想歇会儿";
  let r = await req("POST", "/v1/chat", { message: q, mode: "chat" });
  assert.equal(r.status, 200, JSON.stringify(r.body));

  r = await req("GET", "/v1/history?mode=chat");
  assert.equal(r.status, 200);
  const items = (r.body["items"] as { role: string; text: string }[]) ?? [];
  assert.ok(items.length >= 2, "应该有问有答：" + JSON.stringify(items));
  assert.ok(
    items.some((x) => x.role === "user" && x.text.includes("今天有点累")),
    "问的那句得在：" + JSON.stringify(items),
  );
  assert.ok(
    items.some((x) => x.role === "assistant"),
    "答的那句也得在：" + JSON.stringify(items),
  );
});

test("聊天记录：能搜", async () => {
  const r = await req("GET", "/v1/history?mode=chat&query=累");
  assert.equal(r.status, 200);
  const items = (r.body["items"] as { text: string }[]) ?? [];
  assert.ok(items.length >= 1, "搜得到：" + JSON.stringify(items));
  assert.ok(items.every((x) => x.text.includes("累")), "搜出来的都该含关键词");
});

test("聊天记录：别的 mode 看不到", async () => {
  // 私密倾诉的内容不该出现在普通对话里。
  const r = await req("GET", "/v1/history?mode=private");
  assert.equal(r.status, 200);
  const items = (r.body["items"] as unknown[]) ?? [];
  assert.equal(items.length, 0, "private 那边没有记录才对：" + JSON.stringify(items));
});
