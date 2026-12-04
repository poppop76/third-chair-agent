// -*- coding: utf-8 -*-
// Python worker 的 NDJSON 客户端。
//
// 通道是 **stdio**，不是 HTTP：
//   - 不占端口。本机端口任何进程都能连，而这个进程握着全部记忆。
//   - 生命周期天然绑定：Python 死了管道就关，宿主立刻知道。
//   - 不用心跳、不用端口回收、不用「上次那个进程还在吗」。
//
// 协议（一行一个 JSON）：
//   请求 {"id":"r1","method":"chat","params":{...},"token":"..."}
//   响应 {"id":"r1","type":"result"|"event"|"error", ...}
//
// 并发：多条请求可以同时在飞，靠 id 配对。
// 引擎侧有并发上限（semaphore），这里不限制——
// 让排队发生在**引擎**那一侧，语义更准。

import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { createInterface } from "node:readline";
import { randomUUID } from "node:crypto";

export interface WorkerRequest {
  id: string;
  method: string;
  params?: unknown;
  token?: string;
}

export type WorkerMessage =
  | { id: string; type: "result"; result: unknown }
  | { id: string; type: "event"; event: unknown }
  | { id: string; type: "error"; code: string; detail: string };

export class WorkerError extends Error {
  code: string;
  detail: string;
  constructor(code: string, detail: string) {
    super(detail || code);
    this.name = "WorkerError";
    this.code = code;
    this.detail = detail;
  }
}

export class WorkerCrashed extends Error {
  constructor(message: string) {
    super(message);
    this.name = "WorkerCrashed";
  }
}

export interface WorkerClientOptions {
  command: string;
  args: string[];
  cwd: string;
  env: Record<string, string | undefined>;
  /** 请求令牌。每次请求都带。 */
  token?: string;
  /** 单个请求的超时。默认 180 秒（长回复要留足时间）。 */
  requestTimeoutMs?: number;
  /** stderr 的每一行都往这儿送。日志不混进 stdout。 */
  onLog?: (line: string) => void;
  /** 进程意外退出时调用。 */
  onExit?: (code: number | null, signal: NodeJS.Signals | null) => void;
}

interface Pending {
  resolve: (value: unknown) => void;
  reject: (err: Error) => void;
  timer: NodeJS.Timeout | null;
  /** 流式事件的回调。普通请求是 undefined。 */
  onEvent?: (event: unknown) => void;
}

export class WorkerClient {
  #proc: ChildProcessWithoutNullStreams;
  #pending = new Map<string, Pending>();
  #options: WorkerClientOptions;
  #closed = false;
  #exitInfo: string | null = null;

  constructor(options: WorkerClientOptions) {
    this.#options = options;
    this.#proc = this.#spawn();

    const rl = createInterface({ input: this.#proc.stdout });
    rl.on("line", (line: string) => this.#onLine(line));

    // stderr 只是日志。它写坏了不该影响协议。
    const errRl = createInterface({ input: this.#proc.stderr });
    errRl.on("line", (line: string) => {
      this.#options.onLog?.(line);
    });

    this.#proc.on("exit", (code, signal) => {
      this.#exitInfo = `worker 退出了（code=${code} signal=${signal}）`;
      const err = new WorkerCrashed(this.#exitInfo);
      for (const [, p] of this.#pending) {
        if (p.timer) clearTimeout(p.timer);
        p.reject(err);
      }
      this.#pending.clear();
      this.#options.onExit?.(code, signal);
    });
  }

  #spawn(): ChildProcessWithoutNullStreams {
    // PYTHONIOENCODING 兜底：Windows 上 Python 的管道默认是 GBK，
    // 中文协议会乱码。worker 内部也会自己 reconfigure，双保险。
    const env: Record<string, string> = {};
    for (const [k, v] of Object.entries(this.#options.env)) {
      if (v !== undefined) env[k] = v;
    }
    env["PYTHONIOENCODING"] = "utf-8";
    env["PYTHONUNBUFFERED"] = "1";

    return spawn(this.#options.command, this.#options.args, {
      cwd: this.#options.cwd,
      env,
      stdio: ["pipe", "pipe", "pipe"],
      windowsHide: true,
    }) as ChildProcessWithoutNullStreams;
  }

  get alive(): boolean {
    return !this.#closed && this.#proc.exitCode === null;
  }

  #onLine(line: string): void {
    const text = line.trim();
    if (!text) return;
    let msg: WorkerMessage;
    try {
      msg = JSON.parse(text) as WorkerMessage;
    } catch {
      // 协议里混进了非 JSON —— 说明 worker 那边出事了。
      this.#options.onLog?.(`[worker] 收到非 JSON 行: ${text.slice(0, 200)}`);
      return;
    }
    const p = this.#pending.get(msg.id);
    if (!p) return;
    if (msg.type === "result") {
      if (p.timer) clearTimeout(p.timer);
      this.#pending.delete(msg.id);
      p.resolve(msg.result);
    } else if (msg.type === "error") {
      if (p.timer) clearTimeout(p.timer);
      this.#pending.delete(msg.id);
      p.reject(new WorkerError(msg.code, msg.detail));
    }
    // "event"：流式事件，交给这个请求自己的 onEvent。
    else if (msg.type === "event") {
      try {
        p.onEvent?.(msg.event);
      } catch (err) {
        // 宿主处理事件时崩了，不该把整条流带崩——
        // 但要留下痕迹，否则「流到一半停了」会变成灵异事件。
        this.#options.onLog?.(
          `[worker] 事件处理出错: ${(err as Error).message}`,
        );
      }
    }
  }

  /**
   * 发一个请求，等结果。
   *
   * onEvent 用来接流式事件。流式的时候，
   * 引擎会先发一串 event，最后才是 result。
   */
  call<T = unknown>(
    method: string,
    params: unknown = {},
    opts: {
      timeoutMs?: number;
      onEvent?: (event: unknown) => void;
    } = {},
  ): Promise<T> {
    if (!this.alive) {
      return Promise.reject(
        new WorkerCrashed(this.#exitInfo ?? "worker 不在运行"),
      );
    }
    const id = randomUUID();
    const timeoutMs = opts.timeoutMs ?? this.#options.requestTimeoutMs ?? 180_000;

    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.#pending.delete(id);
        reject(new WorkerError("timeout", `请求超时（${timeoutMs}ms）`));
        // 超时的活儿还在引擎里跑着，得让它停下。
        void this.cancel(id);
      }, timeoutMs);

      this.#pending.set(id, {
        resolve: resolve as (v: unknown) => void,
        reject,
        timer,
        ...(opts.onEvent ? { onEvent: opts.onEvent } : {}),
      });

      const req: WorkerRequest = {
        id,
        method,
        params,
      };
      if (this.#options.token) req.token = this.#options.token;

      const payload = JSON.stringify(req) + "\n";
      this.#proc.stdin.write(payload, "utf8", (err) => {
        if (err) {
          this.#pending.delete(id);
          if (timer) clearTimeout(timer);
          reject(new WorkerCrashed(`写请求失败: ${err.message}`));
        }
      });
    });
  }

  /** 取消一个在飞的请求。 */
  async cancel(targetId: string): Promise<void> {
    if (!this.alive) return;
    try {
      await this.call("cancel", { target: targetId }, { timeoutMs: 5_000 });
    } catch {
      // 取消失败不是错误——目标可能已经结束了。
    }
  }

  async close(): Promise<void> {
    if (this.#closed) return;
    this.#closed = true;
    try {
      this.#proc.stdin.end();
    } catch {
      // 已经关了。
    }
    await new Promise<void>((resolve) => {
      if (this.#proc.exitCode !== null) {
        resolve();
        return;
      }
      const timer = setTimeout(() => {
        try {
          this.#proc.kill("SIGKILL");
        } catch {
          // 已经死了。
        }
        resolve();
      }, 5_000);
      this.#proc.on("exit", () => {
        clearTimeout(timer);
        resolve();
      });
    });
  }
}
