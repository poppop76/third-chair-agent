// -*- coding: utf-8 -*-
// 基座压测。
//
// 要回答的问题是「这套东西最高能扛多少 QPS」。但 QPS 在这里
// 是个容易误导的指标——所以分三层测，每层单独看：
//
//   1. channel：只测**传输层**（NDJSON over stdio）往返。
//      worker 的 ping 在进引擎前就返回，所以这一层不碰引擎、
//      不碰模型、不碰存储。它是桥本身的吞吐上限。
//   2. engine：跑**真引擎**（mock 端点），不调模型。
//      这一层测的是编排 + 检索 + 落盘 + 门禁的真实成本。
//   3. 真实模型：这一层测不了（要花钱、要看配额），
//      只能从「一轮要调几次模型 × 每次多久」推出来。
//
// 跑法：
//   node tools/bench.ts --mode channel --n 20000 --concurrency 64
//   node tools/bench.ts --mode engine  --n 100 --concurrency 4
import { WorkerClient } from "../src/worker/client.ts";
import { fileURLToPath } from "node:url";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));

function arg(name: string, fallback: string): string {
  const i = process.argv.indexOf(`--${name}`);
  if (i >= 0 && i + 1 < process.argv.length) return process.argv[i + 1]!;
  return fallback;
}

const mode = arg("mode", "channel");
const n = Number.parseInt(arg("n", "5000"), 10);
const concurrency = Number.parseInt(arg("concurrency", "32"), 10);
const engineConcurrency = Number.parseInt(arg("engine-concurrency", "4"), 10);
const method = arg("method", mode === "channel" ? "ping" : "memory.list");

const client = new WorkerClient({
  command: process.env["TC_PYTHON"] ?? "python",
  args: [
    "-m",
    "tc.plugin.worker",
    "--root",
    REPO_ROOT,
    "--mock",
    "--token",
    "bench",
    "--concurrency",
    String(engineConcurrency),
  ],
  cwd: REPO_ROOT,
  env: { ...process.env, PYTHONPATH: `${REPO_ROOT}/src` },
  token: "bench",
  onLog: () => {},
});

// 等 worker 起来
await new Promise<void>((resolve, reject) => {
  const t = setTimeout(() => reject(new Error("worker 启动超时")), 30_000);
  const poll = async () => {
    try {
      await client.call("ping", {}, { timeoutMs: 5_000 });
      clearTimeout(t);
      resolve();
    } catch {
      setTimeout(poll, 300);
    }
  };
  void poll();
});

const latencies: number[] = [];
let errors = 0;
let issued = 0;
let done = 0;

const params =
  method === "chat"
    ? { message: "压测消息", user: "u_62cd73a5e5", mode: "chat" }
    : method === "memory.list"
      ? { user: "u_62cd73a5e5", mode: "chat" }
      : {};

const t0 = process.hrtime.bigint();
await Promise.all(
  Array.from({ length: concurrency }, async () => {
    while (issued < n) {
      issued += 1;
      const s = process.hrtime.bigint();
      try {
        await client.call(method, params, { timeoutMs: 180_000 });
        const e = process.hrtime.bigint();
        latencies.push(Number(e - s) / 1e6);
      } catch {
        errors += 1;
      }
      done += 1;
    }
  }),
);
const elapsedMs = Number(process.hrtime.bigint() - t0) / 1e6;

latencies.sort((a, b) => a - b);
const pct = (p: number) =>
  latencies.length
    ? latencies[Math.min(latencies.length - 1, Math.floor((p / 100) * latencies.length))]!
    : NaN;

console.log(`模式        : ${mode}（method=${method}）`);
console.log(`并发        : ${concurrency}（引擎侧 semaphore=${engineConcurrency}）`);
console.log(`请求数      : ${done}（错误 ${errors}）`);
console.log(`总耗时      : ${(elapsedMs / 1000).toFixed(2)} s`);
console.log(`QPS         : ${((done / elapsedMs) * 1000).toFixed(1)}`);
console.log(`延迟 p50    : ${pct(50).toFixed(2)} ms`);
console.log(`延迟 p95    : ${pct(95).toFixed(2)} ms`);
console.log(`延迟 p99    : ${pct(99).toFixed(2)} ms`);
console.log(`延迟 max    : ${latencies[latencies.length - 1]?.toFixed(2) ?? "-"} ms`);

await client.close();
