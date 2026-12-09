// -*- coding: utf-8 -*-
// 校验器本身要对。
//
// 校验器是契约的唯一执法点——它错了，整条边界就形同虚设。
// 所以先测它，再拿它去测别的。
import { test } from "node:test";
import assert from "node:assert/strict";
import { validate, formatErrors } from "../../shared/contract/validate.ts";
import { loadSchema, endpointSpecs } from "../../shared/contract/schema.ts";
import { fileURLToPath } from "node:url";
import { join } from "node:path";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));
/** 校验器测的是**真相源**那份契约（不是 backend/contract/ 的副本）。 */
const CONTRACT = join(REPO_ROOT, "docs", "contract", "tc-api-v1.schema.json");

test("契约里声明的端点都能抽出 schema", () => {
  const specs = endpointSpecs(loadSchema(CONTRACT));
  const keys = specs.map((s) => `${s.method} ${s.path}`).sort();
  assert.deepEqual(keys, [
    "DELETE /v1/memory/{content_hash}",
    "DELETE /v1/providers/keys",
    "GET /v1/cards",
    "GET /v1/date-mode",
    "GET /v1/date-mode/restore-pending",
    "GET /v1/device-share",
    "GET /v1/health",
    "GET /v1/history",
    "GET /v1/map-keys",
    "GET /v1/map-provider",
    "GET /v1/memory/diary",
    "GET /v1/memory/episodes",
    "GET /v1/memory/impressions",
    "GET /v1/memory/list",
    "GET /v1/model-config",
    "GET /v1/observation",
    "GET /v1/observation/track",
    "GET /v1/persona",
    "GET /v1/persona/list",
    "GET /v1/progress",
    "GET /v1/prompts",
    "GET /v1/providers",
    "GET /v1/providers/keys",
    "GET /v1/providers/models",
    "GET /v1/relation",
    "GET /v1/sessions",
    "GET /v1/trace/{trace_id}",
    "GET /v1/usage",
    "POST /v1/backup/export",
    "POST /v1/backup/import",
    "POST /v1/chat",
    "POST /v1/chat/stream",
    "POST /v1/confirm",
    "POST /v1/date-mode",
    "POST /v1/date-mode/end",
    "POST /v1/date-mode/restored",
    "POST /v1/memory/search",
    "POST /v1/observation/points",
    "POST /v1/observation/routes",
    "POST /v1/providers/activate",
    "POST /v1/providers/keys",
    "POST /v1/providers/test",
    "POST /v1/relation/confirm",
    "POST /v1/relation/invite",
    "POST /v1/relation/join",
    "POST /v1/relation/unbind",
    "POST /v1/translate",
    "PUT /v1/device-share",
    "PUT /v1/map-provider",
    "PUT /v1/model-config",
    "PUT /v1/persona",
    "PUT /v1/persona/prompt",
    "PUT /v1/prompts",
    "PUT /v1/providers",
  ]);
  for (const s of specs) {
    assert.ok(s.response, `${s.method} ${s.path} 应该有响应 schema`);
    if (s.method === "POST") {
      assert.ok(
        s.request,
        `${s.method} ${s.path} 应该有请求体 schema`
          + "（解析不出来 = 请求体不校验 = 非法请求会进引擎）",
      );
    }
  }
});

test("必填字段缺失要报错", () => {
  const schema = loadSchema(CONTRACT);
  const defs = schema["$defs"] as Record<string, never>;
  const chat = (defs as unknown as Record<string, object>)["ChatRequest"];
  const errs = validate(chat, {} as never, schema, "$");
  assert.ok(errs.length > 0, "空的 ChatRequest 应该不合法");
  assert.match(formatErrors(errs), /message/);
});

test("成员标识的格式被校验", () => {
  const schema = loadSchema(CONTRACT);
  const defs = schema["$defs"] as unknown as Record<string, object>;
  const chat = defs["ChatRequest"] as never;
  const good = { message: "你好", user: "u_96f39d654f" };
  const bad = { message: "你好", user: "A" };
  assert.equal(validate(chat, good as never, schema, "$").length, 0);
  assert.ok(validate(chat, bad as never, schema, "$").length > 0);
});

test("oneOf 能正确区分 null 与字符串", () => {
  const schema = loadSchema(CONTRACT);
  const defs = schema["$defs"] as unknown as Record<string, object>;
  const pending = defs["PendingMemory"] as never;
  const ok = validate(
    pending,
    { id: "x", text: "t", scope: "shared", fact_type: "事件", level: "private" } as never,
    schema,
    "$",
  );
  assert.equal(ok.length, 0, formatErrors(ok));
  const bad = validate(
    pending,
    { id: "x", text: "t", scope: "shared", fact_type: "事件", level: "nope" } as never,
    schema,
    "$",
  );
  assert.ok(bad.length > 0);
});

test("契约里没出现校验器不支持的关键字", () => {
  // 校验器遇到不支持的关键字会**抛错**，而不是静默放过。
  // 所以这里跑一遍全部 schema：能跑完就说明关键字都在支持范围内。
  const schema = loadSchema(CONTRACT);
  const defs = schema["$defs"] as unknown as Record<string, object>;
  for (const [name, sub] of Object.entries(defs)) {
    assert.doesNotThrow(
      () => validate(sub as never, undefined, schema, "$"),
      `$defs.${name} 用到了不支持的关键字`,
    );
  }
});
