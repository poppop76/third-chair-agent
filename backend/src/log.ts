// -*- coding: utf-8 -*-
// 结构化日志。
//
// 一条硬规矩：**不记对话正文**。
// AI 陪伴存的是最私密的东西，日志会被人复制、粘贴、发到群里。
// 所以这里只记元数据：trace_id、端点、耗时、错误码。
//
// 输出走 stdout（worker 的 stderr 走 onLog 转过来，也进这里）。

export type LogLevel = "debug" | "info" | "warn" | "error" | "silent";

const ORDER: Record<LogLevel, number> = {
  debug: 10,
  info: 20,
  warn: 30,
  error: 40,
  silent: 100,
};

export class Logger {
  #level: LogLevel;

  constructor(level: LogLevel = "info") {
    this.#level = level;
  }

  setLevel(level: LogLevel): void {
    this.#level = level;
  }

  #write(level: LogLevel, msg: string, fields?: Record<string, unknown>): void {
    if (ORDER[level] < ORDER[this.#level]) return;
    const rec: Record<string, unknown> = {
      ts: new Date().toISOString(),
      level,
      msg,
    };
    if (fields) {
      for (const [k, v] of Object.entries(fields)) {
        if (v === undefined) continue;
        rec[k] = v;
      }
    }
    // 单行 JSON：好 grep，也好被日志系统收。
    process.stdout.write(JSON.stringify(rec) + "\n");
  }

  debug(msg: string, fields?: Record<string, unknown>): void {
    this.#write("debug", msg, fields);
  }

  info(msg: string, fields?: Record<string, unknown>): void {
    this.#write("info", msg, fields);
  }

  warn(msg: string, fields?: Record<string, unknown>): void {
    this.#write("warn", msg, fields);
  }

  error(msg: string, fields?: Record<string, unknown>): void {
    this.#write("error", msg, fields);
  }
}
