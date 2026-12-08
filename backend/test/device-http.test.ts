// -*- coding: utf-8 -*-
// 设备域 **HTTP 门面**的测试。
//
// 为什么要单独一个文件：
//     别的测试都走「TS 网关 -> stdio -> Python worker」那条路，
//     绕开了设备域自己的 HTTP 层。而**手机上的 App 直连的就是 HTTP 层**
//     （127.0.0.1 的随机端口 + 每次启动重新生成的令牌）。
//
//     所以 HTTP 层有自己的坑，而那些坑**只有真起一个 HTTP 服务才测得到**。
//     最典型的是 **CORS**：浏览器对带 body 的 DELETE 会先发预检，
//     预检里问「允不允许 DELETE」——不允许就直接 "Failed to fetch"，
//     而且**看不出真实原因**（那个按钮就是点了没反应）。
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { spawn, type ChildProcess } from "node:child_process";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { makeIsolatedRoot, type IsolatedRoot } from "./helpers/isolated-root.ts";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));

const isolated: IsolatedRoot = makeIsolatedRoot("device_http_root");
const PORT = 45987;
const TOKEN = "test-token";
const BASE = `http://127.0.0.1:${PORT}`;

let proc: ChildProcess | null = null;

before(async () => {
  proc = spawn(
    process.env["TC_PYTHON"] ?? "python",
    [
      "-m", "tc.plugin.http_api",
      "--root", isolated.root,
      "--token", TOKEN,
      "--mock",
      "--port", String(PORT),
    ],
    {
      env: {
        ...process.env,
        // **代码根和数据根要分开**：数据根是临时目录，
        // 但 tc 包还在仓库的 src/ 里 —— 不分开就 import 不到。
        PYTHONPATH: join(REPO_ROOT, "src"),
        TC_PYTHONPATH: join(REPO_ROOT, "src"),
      },
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  // 等它起来（最多 30 秒）。
  for (let i = 0; i < 60; i++) {
    try {
      const res = await fetch(`${BASE}/v1/health`, {
        headers: { authorization: `Bearer ${TOKEN}` },
      });
      if (res.ok) return;
    } catch {
      /* 还没起来。 */
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error("设备域 HTTP 服务没起来");
});

after(() => {
  proc?.kill();
  isolated.dispose();
});

test("CORS 预检必须允许 DELETE（不然「删掉一把 Key」点了没反应）", async () => {
  const res = await fetch(`${BASE}/v1/providers/keys`, {
    method: "OPTIONS",
    headers: {
      origin: "https://localhost",
      "access-control-request-method": "DELETE",
      "access-control-request-headers": "authorization, content-type",
    },
  });
  assert.equal(res.status, 204);
  const allow = res.headers.get("access-control-allow-methods") ?? "";
  assert.match(allow, /DELETE/, `allow-methods 里没有 DELETE：${allow}`);
  assert.match(allow, /GET/);
  assert.match(allow, /POST/);
  assert.match(allow, /PUT/);
});

test("带 body 的 DELETE 能真的删掉一把 Key", async () => {
  const headers = {
    authorization: `Bearer ${TOKEN}`,
    "content-type": "application/json",
  };
  const put = await fetch(`${BASE}/v1/providers/keys`, {
    method: "POST",
    headers,
    body: JSON.stringify({
      kind: "model", id: "deepseek", value: "sk-test-1234567890",
    }),
  });
  assert.equal(put.status, 200);

  let view = await (
    await fetch(`${BASE}/v1/providers`, { headers })
  ).json();
  const ds = view.model.providers.find((p: { id: string }) => p.id === "deepseek");
  assert.equal(ds.has_key, true);

  const del = await fetch(`${BASE}/v1/providers/keys`, {
    method: "DELETE",
    headers,
    body: JSON.stringify({ kind: "model", id: "deepseek", slot: "" }),
  });
  assert.equal(del.status, 200);
  const body = await del.json();
  assert.equal(body.ok, true);
  assert.equal(body.deleted, true);

  view = await (await fetch(`${BASE}/v1/providers`, { headers })).json();
  const ds2 = view.model.providers.find((p: { id: string }) => p.id === "deepseek");
  assert.equal(ds2.has_key, false, "删掉了就不该还报有 Key");
});

test("HTTP 层也拿得到地图 key（网页层要靠它加载底图）", async () => {
  const headers = {
    authorization: `Bearer ${TOKEN}`,
    "content-type": "application/json",
  };
  await fetch(`${BASE}/v1/providers/keys`, {
    method: "POST",
    headers,
    body: JSON.stringify({
      kind: "map", id: "amap", slot: "js", value: "fake-js-key",
    }),
  });
  const res = await fetch(`${BASE}/v1/map-keys`, { headers });
  assert.equal(res.status, 200);
  const body = await res.json();
  assert.equal(body.amap.js, "fake-js-key");
  // **别的接口不许回显 key**。
  const prov = await (await fetch(`${BASE}/v1/providers`, { headers })).text();
  assert.equal(prov.includes("fake-js-key"), false, "供应商清单里漏出了 Key 明文");
});
