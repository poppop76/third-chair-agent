// -*- coding: utf-8 -*-
// 配好模型之后，**重启 App 还能聊**。
//
// ## 病根
//
// 用户在设置页配好模型、点「用这家」，是**当场生效**的
// （activate_provider 里直接换了 client.remote）。
//
// 但 App 一重启，client 是按 **config.toml + 环境变量**重新装配的
// （app.py 的 _build_remote）——那两样在手机上永远是空的。
//
// 结果：配好了能聊，重启就不能聊了，还报「还没配模型端点」。
//
// ## 现在
//
// 启动时从**供应商注册表**（真正的真相源）把当前生效的那家接回来。
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { startServer, type ServerHandle } from "../src/server.ts";
import { makeIsolatedRoot, type IsolatedRoot } from "./helpers/isolated-root.ts";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));

const isolated: IsolatedRoot = makeIsolatedRoot("model_restart_root");
process.env["TC_ROOT"] = isolated.root;
process.env["TC_PYTHONPATH"] = join(REPO_ROOT, "src");
process.env["TC_MOCK"] = "1";
process.env["TC_PYTHON"] = process.env["TC_PYTHON"] ?? "python";
process.env["TC_API_TOKEN"] = "restart-token";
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
      authorization: "Bearer restart-token",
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

test("模型：配好之后重启 App，远端端点要接回来", async () => {
  // 1) 配一家：地址 + 模型清单 + Key + 选用
  let r = await req("PUT", "/v1/providers", {
    kind: "model",
    providers: [
      {
        id: "deepseek",
        name: "DeepSeek",
        base_url: "https://api.deepseek.com/v1",
        enabled: true,
        models: [{ id: "deepseek-chat", enabled: true }],
      },
    ],
    active: "deepseek",
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));

  r = await req("POST", "/v1/providers/keys", {
    kind: "model",
    id: "deepseek",
    slot: "",
    value: "sk-restart-test",
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));

  r = await req("POST", "/v1/providers/activate", { kind: "model", id: "deepseek" });
  assert.equal(r.status, 200, JSON.stringify(r.body));

  // 当场是生效的
  r = await req("GET", "/v1/model-config");
  assert.equal(r.status, 200);
  assert.equal(r.body["active_base_url"], "https://api.deepseek.com/v1",
    "当场就该生效：" + JSON.stringify(r.body));

  // 2) 重启（同一个数据根）
  //
  // 这次**不用 mock**：mock 端点会占住 `client.remote`，
  // 恢复逻辑就不会走（那是设计如此——已经有端点了就别换）。
  // 关掉 mock 才测得到「从注册表恢复」这条路径。
  await handle.close();
  process.env["TC_MOCK"] = "0";
  handle = await startServer();

  // 3) 重启之后还要能用
  r = await req("GET", "/v1/model-config");
  assert.equal(r.status, 200);
  assert.equal(r.body["active_base_url"], "https://api.deepseek.com/v1",
    "重启之后远端端点丢了：" + JSON.stringify(r.body));
  assert.equal(r.body["has_key"], true, "Key 也得还在");
});
