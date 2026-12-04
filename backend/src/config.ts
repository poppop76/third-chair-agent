// -*- coding: utf-8 -*-
// 配置：只从环境变量读。
//
// 仓库的既有规矩（docs/secret-handling.md）：
// 密钥只从环境变量或系统保管库来，**不进配置文件、不进日志**。
// 这里照办——配置文件里只有「变量名」，没有值。

import { randomBytes } from "node:crypto";
import { fileURLToPath } from "node:url";

export interface Config {
  /** 只绑回环，不绑 0.0.0.0。 */
  host: string;
  /** 0 = 让系统分配一个随机端口。 */
  port: number;
  /** 请求令牌。没给就现生成一个。 */
  token: string;
  /** Python 可执行文件。 */
  python: string;
  /** 数据根目录（Python 侧按它解析 memories/ state/ logs/ 等）。 */
  root: string;
  /**
   * **代码**根目录（Python 侧按它 import tc 包）。
   *
   * 它跟 root 是**两回事**：
   *   root      数据落哪（memories/ state/ logs/）
   *   pythonPath 代码在哪（tc 包的父目录）
   * 混为一谈的后果：数据根一换，import 就找不到包了。
   * 默认 <root>/src（本地开发最常见），要分开时用 TC_PYTHONPATH 指定。
   */
  pythonPath: string;
  /** 是否用 mock 端点。 */
  mock: boolean;
  /** 引擎并发上限。 */
  concurrency: number;
  /** 单请求超时（毫秒）。 */
  requestTimeoutMs: number;
  /** 契约版本。 */
  contractVersion: string;
  /**
   * 契约文件路径（设备域**自己那份副本**）。
   *
   * 为什么用副本不用仓库里的真相源：
   *     这个服务要能单独打包进 App，不能拖着整个仓库走。
   *     副本跟真相源是否一致，由 test/contract-sync.test.ts 断言。
   */
  contractPath: string;
  /** 写日志。 */
  logLevel: "debug" | "info" | "warn" | "error" | "silent";
}

function envStr(name: string, fallback: string): string {
  const v = process.env[name];
  return v === undefined || v === "" ? fallback : v;
}

function envInt(name: string, fallback: number): number {
  const v = process.env[name];
  if (v === undefined || v === "") return fallback;
  const n = Number.parseInt(v, 10);
  return Number.isFinite(n) ? n : fallback;
}

function envBool(name: string, fallback: boolean): boolean {
  const v = process.env[name];
  if (v === undefined || v === "") return fallback;
  return v === "1" || v.toLowerCase() === "true";
}

export function loadConfig(): Config {
  const token =
    process.env["TC_API_TOKEN"] ?? randomBytes(32).toString("hex");
  return {
    host: envStr("TC_HOST", "127.0.0.1"),
    port: envInt("TC_PORT", 0),
    token,
    python: envStr("TC_PYTHON", "python"),
    root: envStr("TC_ROOT", process.cwd()),
    pythonPath: envStr("TC_PYTHONPATH", ""),
    mock: envBool("TC_MOCK", false),
    concurrency: envInt("TC_CONCURRENCY", 4),
    requestTimeoutMs: envInt("TC_REQUEST_TIMEOUT_MS", 180_000),
    contractVersion: envStr("TC_CONTRACT_VERSION", "v1"),
    contractPath: envStr(
      "TC_CONTRACT_FILE",
      fileURLToPath(
        new URL("../contract/tc-api-v1.schema.json", import.meta.url),
      ),
    ),
    logLevel: envStr("TC_LOG_LEVEL", "info") as Config["logLevel"],
  };
}
