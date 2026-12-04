// -*- coding: utf-8 -*-
// 两份契约都要过自检。
//
// 契约是给两拨人照着写的（App 团队 / 另一套实现），
// $ref 指错了地方，对方会照着写错——所以要机械地查一遍。
import { test } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { checkContractFile } from "../tools/check-contract.mjs";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));

for (const [file, label] of [
  ["tc-api-v1.schema.json", "设备域 tc-api-v1"],
  ["tc-account-v1.schema.json", "账号域 tc-account-v1"],
] as const) {
  test(`${label}：契约自检`, () => {
    const r = checkContractFile(
      join(REPO_ROOT, "docs", "contract", file),
      label,
    );
    assert.deepEqual(r.problems, [], `${label} 有问题`);
    assert.ok(r.endpoints.length > 0, "应该有端点");
  });
}
