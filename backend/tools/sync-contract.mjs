// 契约副本同步。
//
// 真相源在仓库根的 docs/contract/tc-api-v1.schema.json；
// backend/contract/ 里放的是副本（为了让 backend 能单独部署）。
//
// 改完契约要跑一次这个；忘了跑的话
// test/contract-sync.test.ts 会红。
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const HERE = fileURLToPath(new URL("..", import.meta.url));
const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));

const SRC = `${REPO_ROOT}docs/contract/tc-api-v1.schema.json`;
const DST = `${HERE}contract/tc-api-v1.schema.json`;

const text = readFileSync(SRC, "utf8");
writeFileSync(DST, text, "utf8");
console.log(`已同步: ${SRC}\n     -> ${DST}`);
