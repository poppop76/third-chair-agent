// -*- coding: utf-8 -*-
// 服务入口。
//
// 装配顺序有讲究：
//   1. 先把 AI 侧拉起来并等它能应答——
//      「进程在了」不等于「能用了」，要真的问一句 health。
//   2. 再开 HTTP 端口——
//      反过来的话，宿主连上来会收到「AI 还没起来」，
//      而不是「服务没开」。前者能重试，后者像是网络坏了。
//
// 端口：默认 0（让系统分配一个随机端口）。
// 固定端口会撞、会被别的程序占住。
//
// 绑定：只绑 127.0.0.1。绑 0.0.0.0 的话，局域网里谁都能调你的 AI。

import { createServer } from "node:http";
import { pathToFileURL } from "node:url";
import { loadConfig } from "./config.ts";
import { Logger } from "./log.ts";
import { Router } from "./router.ts";
import { Supervisor } from "./worker/supervisor.ts";
import { contractVersion, loadSchema } from "../../shared/contract/schema.ts";

export interface ServerHandle {
  port: number;
  token: string;
  url: string;
  close: () => Promise<void>;
}

export async function startServer(): Promise<ServerHandle> {
  const config = loadConfig();
  const logger = new Logger(config.logLevel);

  // 契约版本握手：worker 的版本必须和这边一致。
  const expected = contractVersion(loadSchema(config.contractPath));
  if (expected !== config.contractVersion) {
    throw new Error(
      `契约版本对不上：本地契约是 ${expected}，配置写的是 ${config.contractVersion}`,
    );
  }

  const supervisor = new Supervisor({
    command: config.python,
    args: [
      "-m",
      "tc.plugin.worker",
      "--root",
      config.root,
      "--token",
      config.token,
      "--concurrency",
      String(config.concurrency),
      // mock 一定要传下去——
      // 不传的话 TC_MOCK=1 是个摆设，端到端测试会去打真实的模型 API
      // （慢、烧额度、行为还取决于线上模型今天的心情）。
      ...(config.mock ? ["--mock"] : []),
    ],
    cwd: config.root,
    env: {
      ...process.env,
      // PYTHONPATH 指的是**代码**在哪，不是数据根。
      PYTHONPATH: config.pythonPath || `${config.root}/src`,
    },
    token: config.token,
    requestTimeoutMs: config.requestTimeoutMs,
    onLog: (line) => logger.debug("worker", { line }),
  });

  // 先起 AI 侧。起不来也要把 HTTP 开起来——
  // 宿主需要一个能问出「AI 暂时没起来」的地方，
  // 而不是对着一个连不上的端口发呆。
  try {
    await supervisor.start();
  } catch (err) {
    logger.error("AI 侧没起来", {
      error: (err as Error).message,
      code: (err as { code?: string }).code,
    });
  }

  const router = new Router({ config, logger, supervisor });

  const server = createServer((req, res) => {
    void router.handle(req, res).catch((err) => {
      logger.error("路由层未捕获异常", { error: (err as Error)?.message });
      if (!res.headersSent) {
        res.writeHead(500, { "content-type": "application/json" });
      }
      res.end(
        JSON.stringify({
          error_code: "internal",
          error_detail: "这一轮出了点问题",
        }),
      );
    });
  });

  const port = await new Promise<number>((resolve, reject) => {
    server.once("error", reject);
    server.listen(config.port, config.host, () => {
      const addr = server.address();
      resolve(typeof addr === "object" && addr ? addr.port : config.port);
    });
  });

  logger.info("服务就绪", {
    host: config.host,
    port,
    contract_version: config.contractVersion,
    ai_ready: supervisor.ready,
    mock: config.mock,
  });

  return {
    port,
    token: config.token,
    url: `http://${config.host}:${port}`,
    close: async () => {
      await new Promise<void>((resolve) => server.close(() => resolve()));
      await supervisor.stop();
    },
  };
}

// 直接跑：node src/server.ts
// 用 pathToFileURL 比字符串拼 file:// 靠谱——
// Windows 上 argv[1] 是反斜杠路径，import.meta.url 是正斜杠。
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  startServer().catch((err) => {
    process.stderr.write(`启动失败: ${(err as Error).message}\n`);
    process.exit(1);
  });
}
