// -*- coding: utf-8 -*-
// 契约自检：$ref 能不能解析、端点有没有漏。
//
// 两份契约都要过：
//   docs/contract/tc-api-v1.schema.json       设备域
//   docs/contract/tc-account-v1.schema.json   账号域
//
// 为什么要查 $ref：
//   契约里一个 $ref 指错了地方，校验器会在**运行到那个端点**时才炸。
//   契约是给两拨人（App 团队 / 另一套实现）照着写的，
//   指错了对方会照着写错。
import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));

export function checkSchema(schema, label) {
  const problems = [];
  const defs = schema["$defs"] ?? {};

  const walk = (node, path) => {
    if (!node || typeof node !== "object") return;
    if (Array.isArray(node)) {
      node.forEach((n, i) => walk(n, `${path}[${i}]`));
      return;
    }
    const ref = node["$ref"];
    if (typeof ref === "string") {
      if (!ref.startsWith("#/$defs/")) {
        problems.push(`${path}: 只支持 #/$defs/ 引用，收到 ${ref}`);
      } else {
        const name = ref.slice("#/$defs/".length);
        if (!(name in defs)) {
          problems.push(`${path}: $ref 指向不存在的 ${ref}`);
        }
      }
    }
    for (const [k, v] of Object.entries(node)) {
      walk(v, `${path}.${k}`);
    }
  };

  walk(schema, "$");

  const paths = schema["paths"] ?? {};
  const endpoints = [];
  for (const [p, item] of Object.entries(paths)) {
    for (const method of ["get", "post", "put", "delete", "patch"]) {
      if (!item[method]) continue;
      endpoints.push(`${method.toUpperCase()} ${p}`);
      const rb = item[method].requestBody;
      if (rb) {
        const s = rb?.content?.["application/json"]?.schema;
        if (!s) problems.push(`${method.toUpperCase()} ${p}: requestBody 没有 schema`);
      }
      // 响应有三种形态，都得认：
      //   application/json        —— 普通端点
      //   application/x-ndjson    —— 流式端点（/v1/chat/stream），
      //                              schema 描述的是**每一行**
      //   text/event-stream       —— SSE 端点（账号域 /v1/bind/stream），
      //                              schema 描述的是那条流
      const content = item[method].responses?.["200"]?.content ?? {};
      const resp = content["application/json"]?.schema
        ?? content["application/x-ndjson"]?.schema
        ?? content["text/event-stream"]?.schema;
      if (!resp) problems.push(`${method.toUpperCase()} ${p}: 200 响应没有 schema`);
    }
  }

  return { label, problems, endpoints, defs: Object.keys(defs) };
}

export function checkContractFile(path, label) {
  if (!existsSync(path)) {
    return { label, problems: [`文件不存在: ${path}`], endpoints: [], defs: [] };
  }
  const schema = JSON.parse(readFileSync(path, "utf8"));
  return checkSchema(schema, label);
}

// 直接跑：node tools/check-contract.mjs
// （用 pathToFileURL 比字符串拼 file:// 靠谱——Windows 上 argv[1] 是反斜杠）
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const targets = [
    [join(REPO_ROOT, "docs/contract/tc-api-v1.schema.json"), "设备域 tc-api-v1"],
    [join(REPO_ROOT, "docs/contract/tc-account-v1.schema.json"), "账号域 tc-account-v1"],
  ];
  let bad = 0;
  for (const [p, label] of targets) {
    const r = checkContractFile(p, label);
    console.log(`${label}: ${r.endpoints.length} 个端点, ${r.defs.length} 个定义`);
    for (const problem of r.problems) {
      console.log(`   ✗ ${problem}`);
      bad += 1;
    }
    if (!r.problems.length) console.log("   ✓ 没有问题");
  }
  process.exit(bad ? 1 : 0);
}
