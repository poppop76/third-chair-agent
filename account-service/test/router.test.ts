// -*- coding: utf-8 -*-
// 路由器本身的行为。
//
// 单独测它，是因为有些行为**没法从端到端看到**：
// 比如「契约里有、代码里还没做」那个端点 ——
// 等所有端点都做完了，就没有那个端点可以调了。
//
// 所以这里**造一个只实现了一个端点的路由器**，直接调它。

import { test } from "node:test";
import assert from "node:assert/strict";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { Router } from "../src/router.ts";
import { loadSchema } from "../../shared/contract/schema.ts";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));
const CONTRACT = join(REPO_ROOT, "docs", "contract", "tc-account-v1.schema.json");

class FakeRes {
  status = 0;
  body = "";
  headers: Record<string, string> = {};

  writeHead(status: number, headers?: Record<string, string>): void {
    this.status = status;
    if (headers) this.headers = headers;
  }

  end(text?: string): void {
    this.body = text ?? "";
  }
}

function fakeReq(
  method: string,
  url: string,
  headers: Record<string, string> = {},
): unknown {
  return {
    method,
    url,
    headers,
    async *[Symbol.asyncIterator]() {
      // 没有 body
    },
  };
}

test("契约里有但没实现的端点 -> 501 + degraded（不是 500）", async () => {
  const schema = loadSchema(CONTRACT);
  const router = new Router({
    schema,
    // 只实现 health —— 别的都「还没做」
    handlers: new Map([
      [
        "GET /v1/health",
        async () => ({ ok: true, contract_version: "v1" }),
      ],
    ]),
    publicEndpoints: new Set(["GET /v1/health"]),
    verify: () => null,
  });

  const res = new FakeRes();
  await router.handle(
    fakeReq("GET", "/v1/share/settings") as never,
    res as never,
  );

  assert.equal(res.status, 501, "应该回 501（还没做），不是 500（服务端坏了）");
  const body = JSON.parse(res.body) as { error_code?: string };
  assert.equal(body.error_code, "degraded");
});

test("已实现的端点正常走", async () => {
  const schema = loadSchema(CONTRACT);
  const router = new Router({
    schema,
    handlers: new Map([
      [
        "GET /v1/health",
        async () => ({ ok: true, contract_version: "v1" }),
      ],
    ]),
    publicEndpoints: new Set(["GET /v1/health"]),
    verify: () => null,
  });

  const res = new FakeRes();
  await router.handle(fakeReq("GET", "/v1/health") as never, res as never);
  assert.equal(res.status, 200);
});

test("契约里根本没有的端点 -> 404", async () => {
  const schema = loadSchema(CONTRACT);
  const router = new Router({
    schema,
    handlers: new Map(),
    publicEndpoints: new Set(),
    verify: () => null,
  });

  const res = new FakeRes();
  await router.handle(fakeReq("GET", "/v1/nope") as never, res as never);
  assert.equal(res.status, 404);
});

test("响应没过契约 -> 500（是我们的问题，不该让宿主看到半截数据）", async () => {
  const schema = loadSchema(CONTRACT);
  const router = new Router({
    schema,
    handlers: new Map([
      [
        "GET /v1/health",
        // 契约要求 ok + contract_version，少给一个
        async () => ({ ok: true }),
      ],
    ]),
    publicEndpoints: new Set(["GET /v1/health"]),
    verify: () => null,
  });

  const res = new FakeRes();
  await router.handle(fakeReq("GET", "/v1/health") as never, res as never);
  assert.equal(res.status, 500);
});
