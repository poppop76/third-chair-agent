// -*- coding: utf-8 -*-
// 结构化日志。**一行一个 JSON**，方便机器读。
//
// 两条硬规矩（沿用设备域 src/infra/logging.py 的 FORBIDDEN_ATTR_KEYS）：
//   1. **不记正文**——不记提示词、不记对话、不记记忆；
//   2. **不记凭据**——密码、令牌、哈希一律不进日志。
//
// 为什么第 2 条要单列：
//     日志会被抄走、被备份、被贴到工单里。
//     一个 access_token 出现在日志里，等于把它交给所有能看到日志的人。

export type LogLevel = "debug" | "info" | "warn" | "error" | "silent";

const ORDER: Record<LogLevel, number> = {
  debug: 10,
  info: 20,
  warn: 30,
  error: 40,
  silent: 100,
};

/** 这些键不许进日志。 */
const FORBIDDEN_KEYS = new Set([
  "password",
  "password_hash",
  "new_password",
  "access_token",
  "refresh_token",
  "refresh_hash",
  "prev_refresh_hash",
  "token",
  "secret",
  "jwt_secret",
  "code",
  "passphrase",
  "content",
  "text",
  "message",
]);

function scrub(fields: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(fields)) {
    if (FORBIDDEN_KEYS.has(k.toLowerCase())) continue;
    out[k] = v;
  }
  return out;
}

export class Logger {
  #min: number;

  constructor(level: LogLevel = "info") {
    this.#min = ORDER[level];
  }

  #write(level: Exclude<LogLevel, "silent">, event: string, fields: Record<string, unknown>): void {
    if (ORDER[level] < this.#min) return;
    const line = JSON.stringify({
      ts: new Date().toISOString(),
      level,
      event,
      ...scrub(fields),
    });
    // 写 stderr：stdout 留给别的东西（比如容器里跑健康检查）。
    process.stderr.write(line + "\n");
  }

  debug(event: string, fields: Record<string, unknown> = {}): void {
    this.#write("debug", event, fields);
  }

  info(event: string, fields: Record<string, unknown> = {}): void {
    this.#write("info", event, fields);
  }

  warn(event: string, fields: Record<string, unknown> = {}): void {
    this.#write("warn", event, fields);
  }

  error(event: string, fields: Record<string, unknown> = {}): void {
    this.#write("error", event, fields);
  }
}
