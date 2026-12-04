// -*- coding: utf-8 -*-
// 进程监管：把「Python 进程」这件事从业务代码里藏起来。
//
// 宿主要的三件事：
//   1. 起来就能用——服务启动时把 worker 拉起来并等它真的能应答，
//      而不是「进程在了就算好」。
//   2. 崩了能自愈——AI 侧崩了不该让整个 App 白屏，
//      要能退避重启；重启期间请求要有明确的人话，而不是无限等。
//   3. 降级要说清楚——重启不了、版本对不上、令牌不对，
//      每一种都要有一句中文给用户看。
//
// 退避：1s → 2s → 4s → 8s → 16s → 封顶 30s。
// 不做成指数级无限退避——用户不会等一分钟。

import { WorkerClient, WorkerCrashed, WorkerError } from "./client.ts";
import type { HealthReply } from "../contract/types.ts";

export interface SupervisorOptions {
  command: string;
  args: string[];
  cwd: string;
  env: Record<string, string | undefined>;
  token?: string;
  requestTimeoutMs?: number;
  onLog?: (line: string) => void;
  /** 退避上限（毫秒）。默认 30s。 */
  maxBackoffMs?: number;
}

export interface CallOptions {
  timeoutMs?: number;
  onEvent?: (event: unknown) => void;
}

export class WorkerUnavailable extends Error {
  code: string;
  detail: string;
  constructor(code: string, detail: string) {
    super(detail);
    this.name = "WorkerUnavailable";
    this.code = code;
    this.detail = detail;
  }
}

export class Supervisor {
  #options: SupervisorOptions;
  #client: WorkerClient | null = null;
  #ready = false;
  #starting: Promise<void> | null = null;
  #backoffMs = 1_000;
  #stopping = false;
  #lastHealth: HealthReply | null = null;

  constructor(options: SupervisorOptions) {
    this.#options = options;
  }

  get ready(): boolean {
    return this.#ready && !!this.#client?.alive;
  }

  get health(): HealthReply | null {
    return this.#lastHealth;
  }

  /**
   * 拉起 worker 并等它能应答。
   *
   * 幂等：并发调只会真的起一次。
   */
  async start(): Promise<void> {
    if (this.ready) return;
    if (this.#starting) return this.#starting;
    this.#starting = this.#doStart().finally(() => {
      this.#starting = null;
    });
    return this.#starting;
  }

  async #doStart(): Promise<void> {
    this.#ready = false;
    const client = new WorkerClient({
      command: this.#options.command,
      args: this.#options.args,
      cwd: this.#options.cwd,
      env: this.#options.env,
      token: this.#options.token,
      requestTimeoutMs: this.#options.requestTimeoutMs,
      onLog: this.#options.onLog,
      onExit: () => {
        // 进程自己退了：标记成不健康，并安排重启。
        this.#ready = false;
        if (!this.#stopping) {
          this.#options.onLog?.("[supervisor] worker 退出了，准备重启");
          void this.#restartLater();
        }
      },
    });
    this.#client = client;

    try {
      const health = await client.call<HealthReply>(
        "health",
        {},
        { timeoutMs: 30_000 },
      );
      this.#lastHealth = health;
      if (!health || health.contract_version !== this.#expectedVersion()) {
        await client.close();
        this.#client = null;
        throw new WorkerUnavailable(
          "protocol",
          `契约版本对不上：要 ${this.#expectedVersion()}，worker 给的是 ${health?.contract_version ?? "不知道"}`,
        );
      }
      this.#ready = true;
      this.#backoffMs = 1_000;
      this.#options.onLog?.(
        `[supervisor] worker 就绪（引擎 ${health.engine_version ?? "?"}，Python ${health.python ?? "?"}）`,
      );
    } catch (err) {
      await client.close().catch(() => {});
      this.#client = null;
      if (err instanceof WorkerUnavailable) throw err;
      throw new WorkerUnavailable(
        "degraded",
        `AI 侧暂时没起来：${(err as Error).message}`,
      );
    }
  }

  #expectedVersion(): string {
    return process.env["TC_CONTRACT_VERSION"] ?? "v1";
  }

  async #restartLater(): Promise<void> {
    const wait = this.#backoffMs;
    this.#backoffMs = Math.min(
      (this.#backoffMs ?? 1_000) * 2,
      this.#options.maxBackoffMs ?? 30_000,
    );
    await new Promise((r) => setTimeout(r, wait));
    if (this.#stopping) return;
    try {
      await this.start();
    } catch {
      // 还在起不来：再排一次。
      void this.#restartLater();
    }
  }

  /** 发一个请求。worker 不在就现起一个。 */
  async call<T = unknown>(
    method: string,
    params: unknown = {},
    opts: CallOptions = {},
  ): Promise<T> {
    if (!this.ready) {
      try {
        await this.start();
      } catch (err) {
        const e = err as WorkerUnavailable;
        throw new WorkerUnavailable(
          e.code ?? "degraded",
          e.detail ?? "AI 侧暂时没起来",
        );
      }
    }
    const client = this.#client;
    if (!client) {
      throw new WorkerUnavailable("degraded", "AI 侧暂时没起来");
    }
    try {
      return await client.call<T>(method, params, opts);
    } catch (err) {
      if (err instanceof WorkerCrashed) {
        this.#ready = false;
        throw new WorkerUnavailable(
          "degraded",
          "AI 侧刚才出了点问题，正在重新起来",
        );
      }
      if (err instanceof WorkerError) {
        // worker 已经把错误分类好了，原样透传。
        throw err;
      }
      throw err;
    }
  }

  async stop(): Promise<void> {
    this.#stopping = true;
    const client = this.#client;
    this.#client = null;
    this.#ready = false;
    if (client) await client.close().catch(() => {});
  }
}
