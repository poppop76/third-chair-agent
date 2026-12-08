// -*- coding: utf-8 -*-
// 提示词**必须进 APK**。
//
// ## 为什么这条要单独测
//
// 之前提示词放在仓库根的 `prompts/`，而 Chaquopy 只打 `src/`、且只打 .py/.pyc。
// 于是手机上的引擎读不到那两个文件，一直在跑内置的兜底骨架——
// **能跑、只是说的话不对，而且不报错**。
//
// 这种「安静地坏掉」最怕的就是没人发现，所以钉一条测试。
//
// ## 找不到 APK 就跳过
//
// APK 是构建产物，CI 上不一定有。没有就跳过，
// 不让这条测试在没构建 APK 的环境里变成噪音。
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { execFileSync } from "node:child_process";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));

/** 提示词文件（必须在 Python 包里，才能跟着包进 APK）。 */
const PROMPT_FILES = [
  "src/tc/prompts/persona.txt",
  "src/tc/prompts/reply.txt",
];

test("提示词文件在 Python 包里（不是仓库根）", () => {
  for (const rel of PROMPT_FILES) {
    const p = join(REPO_ROOT, rel);
    assert.ok(existsSync(p), `${rel} 不在了`);
    const text = readFileSync(p, "utf8");
    assert.ok(text.trim().length > 200, `${rel} 是空的（${text.length} 字）`);
  }
  // **仓库根那个目录不该再存在**——
  // 它进不了 APK，留着只会让人以为改那儿有用。
  assert.equal(
    existsSync(join(REPO_ROOT, "prompts")),
    false,
    "仓库根的 prompts/ 已经挪进包里了，别又挪回去",
  );
});

/** 找 APK：环境变量优先，然后是几个常见位置。 */
function findApk(): string | null {
  const candidates = [
    process.env["TC_APK"] ?? "",
    "E:\\tc-build\\app\\outputs\\apk\\debug\\app-debug.apk",
    join(REPO_ROOT, "frontend", "android", "app", "build", "outputs", "apk", "debug", "app-debug.apk"),
  ].filter(Boolean);
  for (const c of candidates) {
    if (existsSync(c)) return c;
  }
  return null;
}

test("APK 里带着提示词（读不到就等于跑兜底骨架）", (t) => {
  const apk = findApk();
  if (!apk) {
    t.skip("没找到 APK（构建产物不在，跳过）");
    return;
  }
  // 用 Python 的 zipfile 读（app.imy 是个套娃 zip）。
  const script = `
import io, json, sys, zipfile
apk = sys.argv[1]
z = zipfile.ZipFile(apk)
data = z.read("assets/chaquopy/app.imy")
inner = zipfile.ZipFile(io.BytesIO(data))
names = inner.namelist()
want = ["tc/prompts/persona.txt", "tc/prompts/reply.txt"]
out = {}
for w in want:
    out[w] = len(inner.read(w).decode("utf-8")) if w in names else 0
print(json.dumps(out))
`;
  const out = execFileSync(
    process.env["TC_PYTHON"] ?? "python",
    ["-c", script, apk],
    { encoding: "utf8" },
  );
  const got = JSON.parse(out.trim()) as Record<string, number>;
  for (const [name, chars] of Object.entries(got)) {
    assert.ok(chars > 200, `APK 里的 ${name} 是空的（${chars} 字）——提示词没打进包`);
  }
});
