// -*- coding: utf-8 -*-
// 测试用的**隔离数据根**。
//
// 为什么必须隔离：
//     这些测试要真的跑引擎（发对话、查记忆、写提示）。
//     引擎会往数据根里写调用链（state/traces/）、提示（hint_channel/）、
//     用户状态（state/users/）——
//     而数据根**就是用户的真实数据**。
//     真实数据被测试写花，测试就变成了「污染源」。
//
//     这次的教训很具体：coupling.test.ts 用的是仓库根，
//     于是它发的每一条「压测」都留在了用户的 state/traces/ 里
//     （清的时候发现 208 条 trace 全是「压测」，一条用户数据都没有）。
//
// 怎么隔离：
//     1. 在 .tmp_tests/ 下建一个临时根（已 gitignore）；
//     2. 把 config.toml 复制过去，但把 model_path 改成**绝对路径**——
//        模型路径是相对项目根解析的，隔离根里没有 models/embedder，
//        而那玩意儿 94MB，不该复制；
//     3. 跑完删掉。
//
// **代码根和数据根是两回事**：隔离根只是数据落地的位置，
// tc 包还在仓库的 src/ 里 —— 不分开指定，worker 就 import 不到包。

import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

export const REPO_ROOT = fileURLToPath(new URL("../../..", import.meta.url));

export interface IsolatedRoot {
  /** 数据根。 */
  root: string;
  /** 清理。 */
  dispose: () => void;
}

export function makeIsolatedRoot(name: string): IsolatedRoot {
  const root = join(REPO_ROOT, ".tmp_tests", name);
  rmSync(root, { recursive: true, force: true });
  mkdirSync(root, { recursive: true });

  const cfg = readFileSync(join(REPO_ROOT, "config.toml"), "utf8").replace(
    /model_path\s*=\s*"[^"]*"/,
    `model_path = "${join(REPO_ROOT, "models", "embedder").replace(/\\/g, "/")}"`,
  );
  writeFileSync(join(root, "config.toml"), cfg, "utf8");

  return {
    root,
    dispose: () => rmSync(root, { recursive: true, force: true }),
  };
}
