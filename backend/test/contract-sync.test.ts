// -*- coding: utf-8 -*-
// 契约副本不许漂。
//
// 真相源在仓库根的 docs/contract/。
// backend/contract/ 里放的是副本（为了让 backend 能单独部署）。
// 改了一边忘了另一边 -> 这条测试会红。
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const HERE = fileURLToPath(new URL("..", import.meta.url));
const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));

test("backend/contract 的副本与 docs/contract 一致", () => {
  const src = readFileSync(
    `${REPO_ROOT}docs/contract/tc-api-v1.schema.json`,
    "utf8",
  );
  const copy = readFileSync(
    `${HERE}contract/tc-api-v1.schema.json`,
    "utf8",
  );
  assert.equal(
    copy,
    src,
    "契约副本和真相源不一样了。跑 npm run sync:contract，或者直接复制过去。",
  );
});
