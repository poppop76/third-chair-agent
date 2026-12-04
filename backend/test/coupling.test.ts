// -*- coding: utf-8 -*-
// 本地流量不许堵住模型请求。
//
// 这条测试盯的是一个真实踩过的坑：
//   worker 早先是**所有方法共用一个并发闸门**，
//   于是 memory.list / memory.diary 这些根本不调模型的读接口，
//   照样占着「模型闸门」的槽位，把 chat 堵在门外。
//
//   实测（闸门=1）：
//     8 个 chat                 -> chat p50 =  12 ms
//     8 个 chat + 160 个本地读  -> chat p50 = 164 ms   （13.7 倍）
//
//   拆成两个闸门之后：
//     8 个 chat + 160 个本地读  -> chat p50 =  35 ms
//
// 为什么用闸门=1 测：闸门开到 4 时排队效应被摊薄，
// 测不出来——那正是这个 bug 能在代码里活下来的原因。
//
// **数据根是隔离的**（helpers/isolated-root.ts）：
//     这个测试要真的发对话，会写调用链、提示、用户状态。
//     写进真实数据根 = 污染用户的 memories/ 和 state/。
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { WorkerClient } from "../src/worker/client.ts";
import { makeIsolatedRoot, REPO_ROOT, type IsolatedRoot } from "./helpers/isolated-root.ts";

let client: WorkerClient;
let isolated: IsolatedRoot;

before(async () => {
  isolated = makeIsolatedRoot("coupling_root");
  client = new WorkerClient({
    command: process.env["TC_PYTHON"] ?? "python",
    args: [
      "-m",
      "tc.plugin.worker",
      "--root",
      isolated.root,
      "--mock",
      "--token",
      "coupling",
      "--concurrency",
      "1",
    ],
    cwd: REPO_ROOT,
    env: { ...process.env, PYTHONPATH: `${REPO_ROOT}/src` },
    token: "coupling",
    onLog: () => {},
  });
  for (let i = 0; i < 60; i++) {
    try {
      await client.call("ping", {}, { timeoutMs: 3_000 });
      return;
    } catch {
      await new Promise((r) => setTimeout(r, 300));
    }
  }
  throw new Error("worker 没起来");
});

after(async () => {
  await client.close();
  if (isolated) isolated.dispose();
});

async function chatP50(localPerChat: number): Promise<number> {
  const tasks: Promise<number>[] = [];
  for (let i = 0; i < 8; i++) {
    for (let k = 0; k < localPerChat; k++) {
      tasks.push(
        client
          .call("memory.list", { user: "u_testlocal01", mode: "chat" })
          .then(() => 0),
      );
    }
    tasks.push(
      (async () => {
        const t0 = Date.now();
        await client.call("chat", {
          message: "压测",
          user: "u_testlocal01",
          mode: "chat",
        });
        return Date.now() - t0;
      })(),
    );
  }
  const out = await Promise.all(tasks);
  const chats = out.filter((x) => x > 0).sort((a, b) => a - b);
  return chats[Math.floor(chats.length / 2)] ?? 0;
}

test("本地读流量不把模型请求堵在门外", async () => {
  const baseline = await chatP50(0);
  const loaded = await chatP50(50); // 每个 chat 配 50 个本地读（400 个）
  assert.ok(baseline > 0, "基线应该测得到");

  // 没拆闸门时这一项是 ~600ms（160 个本地读就已经 164ms）。
  // 阈值给到 200ms：修复后实测 ~35ms，留了 5 倍余量防抖动。
  assert.ok(
    loaded < 200,
    `本地流量把模型请求堵住了：基线 ${baseline}ms，带本地流量 ${loaded}ms`,
  );
});
