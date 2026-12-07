// -*- coding: utf-8 -*-
// **契约覆盖率**：契约里声明的每个端点，要么实现了，要么在计划清单里。
//
// 为什么要有这条测试：
//     手写的端点清单和 schema 一定会漂——
//     schema 加了端点，代码没加，宿主调过去就 501/404，
//     而且**没有任何东西会报错**（除非有人真的去调那个端点）。
//
//     这条测试把「漂」变成「红」：
//     契约加了端点却忘了登记或实现 -> CI 直接失败。
//
// 它同时守着另外两个方向：
//   · 实现了但契约里没有 -> 契约漏了
//   · 计划清单里有但契约里没有 -> 清单过期了（端点被删了）

import { test } from "node:test";
import assert from "node:assert/strict";
import { loadSchema, endpointSpecs } from "../../shared/contract/schema.ts";
import { buildHandlers } from "../src/server.ts";
import {
  plannedEndpoints,
  transportEndpoints,
  PLANNED,
} from "../src/routes/registry.ts";
import { loadConfig } from "../src/config.ts";
import { Logger } from "../src/log.ts";
import { join } from "node:path";
import { REPO_ROOT } from "./helpers/temp-db.ts";
import type { Pool } from "mysql2/promise";

const CONTRACT = join(REPO_ROOT, "docs", "contract", "tc-account-v1.schema.json");

test("契约端点全覆盖：每个端点要么实现了，要么登记在计划清单里", () => {
  const schema = loadSchema(CONTRACT);
  const specs = endpointSpecs(schema);
  const contractKeys = new Set(specs.map((s) => `${s.method} ${s.path}`));

  const logger = new Logger("silent");
  const handlers = buildHandlers(
    {} as unknown as Pool,
    loadConfig(),
    logger,
  );
  const implemented = new Set(handlers.keys());
  const planned = plannedEndpoints();
  // 传输层端点（SSE）不走 JSON 路由，但也是公开 API，也要算进归属。
  const transport = transportEndpoints();

  // 1. 契约里的每个端点，都要有归属
  const orphans: string[] = [];
  for (const k of contractKeys) {
    if (!implemented.has(k) && !planned.has(k) && !transport.has(k)) orphans.push(k);
  }
  assert.deepEqual(
    orphans,
    [],
    `这些契约端点既没实现、也没登记在计划清单里（漏了）：\n${orphans.join("\n")}`,
  );

  // 2. 实现了的端点，必须在契约里
  const extraImpl = [...implemented].filter((k) => !contractKeys.has(k));
  assert.deepEqual(extraImpl, [], "实现了契约里没有的端点");

  // 3. 计划清单里的端点，必须在契约里（清单不能过期）
  const extraPlanned = [...planned].filter((k) => !contractKeys.has(k));
  assert.deepEqual(extraPlanned, [], "计划清单里有契约里不存在的端点");

  // 4. 传输层端点也必须在契约里（不然就是契约漏了它）
  const extraTransport = [...transport].filter((k) => !contractKeys.has(k));
  assert.deepEqual(
    extraTransport,
    [],
    "传输层端点里有契约里不存在的端点（契约漏了？）",
  );
});

test("数量对得上：契约端点 = 已实现 + 计划中", () => {
  const schema = loadSchema(CONTRACT);
  const specs = endpointSpecs(schema);
  const contractKeys = new Set(specs.map((s) => `${s.method} ${s.path}`));

  const handlers = buildHandlers(
    {} as unknown as Pool,
    loadConfig(),
    new Logger("silent"),
  );
  const implemented = new Set(handlers.keys());
  const planned = plannedEndpoints();
  const transport = transportEndpoints();

  assert.equal(contractKeys.size, 37, "契约端点数变了？（加端点要同步改这里）");
  // 已实现的只增不减。**具体数字不写死**——
  //   写死的话每加一个端点这个测试就红一次，那是噪音；
  //   真正要抓的是「漏了」，上面那条「全覆盖」已经抓得住。
  assert.ok(implemented.size >= 7, "已实现的端点数变少了？");
  assert.equal(
    implemented.size + planned.size + transport.size,
    contractKeys.size,
    "实现 + 计划 + 传输层 应当等于契约总数（漏了或者清单过期了）",
  );
});

test("计划清单：每组都非空，且端点不重复", () => {
  const seen = new Set<string>();
  for (const g of PLANNED) {
    assert.ok(g.endpoints.length > 0, `组「${g.group}」是空的`);
    assert.ok(g.intent.length > 0, `组「${g.group}」没写意图`);
    for (const e of g.endpoints) {
      assert.ok(!seen.has(e), `端点 ${e} 出现在两个组里`);
      seen.add(e);
    }
  }
});
