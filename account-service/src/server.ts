// -*- coding: utf-8 -*-
// 账号域服务的入口。
//
// 进程拓扑：
//
//   App ──HTTPS──► 账号域服务（本进程）
//                      │
//                      └──MySQL 池──► MySQL 8.0
//
// 跟设备域服务**完全分开**：那个要打包进 App，这个是服务器。

import { createServer, type Server } from "node:http";
import { pathToFileURL } from "node:url";
import { loadSchema } from "../../shared/contract/schema.ts";
import { loadConfig, type Config } from "./config.ts";
import { Logger } from "./log.ts";
import { createDb } from "./db.ts";
import { deriveKeys } from "./keys.ts";
import { verifyAccessToken } from "./jwt.ts";
import { Router, type Handler } from "./router.ts";
import { createAuthHandlers } from "./routes/auth.ts";
import { createBindHandlers } from "./routes/bind.ts";
import { createShareHandlers } from "./routes/share.ts";
import { createDateHandlers } from "./routes/date.ts";
import { createRelayHandlers } from "./routes/relay.ts";
import { createMigrationHandlers } from "./routes/migration.ts";
import { createLiveHandlers } from "./routes/live.ts";
import { handleBindStream, makeMineLookup, makePendingLookup } from "./routes/stream.ts";
import { startCleanup, type CleanupDeps } from "./cleanup.ts";
import { health } from "./routes/health.ts";
import type { Pool } from "mysql2/promise";

/**
 * 不用 access 令牌的端点。
 *
 * 注销也在里面：它**自带凭证**（请求体里的 refresh_token），
 * 而 refresh_token 就是那个会话的所有凭证。
 * 再要求一遍 Bearer 只会让「access 已经过期、但用户想注销」这条路径失败。
 */
export const PUBLIC_ENDPOINTS = new Set([
  "GET /v1/health",
  "POST /v1/auth/register",
  "POST /v1/auth/login",
  "POST /v1/auth/refresh",
  "POST /v1/auth/logout",
]);

export interface ServerHandle {
  port: number;
  url: string;
  pool: Pool;
  /** 清理任务。测试里可以手动跑一轮。 */
  cleanup: CleanupDeps;
  close: () => Promise<void>;
}

/** 组装路由表。补端点的时候这里加一行就够。 */
export function buildHandlers(
  pool: Pool,
  config: Config,
  logger: Logger,
): Map<string, Handler> {
  const keys = deriveKeys(config.jwtSecret);
  const handlers = new Map<string, Handler>();
  handlers.set("GET /v1/health", health);
  for (const [k, v] of createAuthHandlers({
    pool,
    config,
    keys,
    logger,
  })) {
    handlers.set(k, v);
  }
  for (const [k, v] of createBindHandlers({ pool, config, logger })) {
    handlers.set(k, v);
  }
  for (const [k, v] of createShareHandlers({ pool, config, logger })) {
    handlers.set(k, v);
  }
  for (const [k, v] of createDateHandlers({ pool, config, logger })) {
    handlers.set(k, v);
  }
  for (const [k, v] of createRelayHandlers({ pool, config, logger })) {
    handlers.set(k, v);
  }
  for (const [k, v] of createMigrationHandlers({ pool, config, logger })) {
    handlers.set(k, v);
  }
  for (const [k, v] of createLiveHandlers({ pool, config, logger })) {
    handlers.set(k, v);
  }
  return handlers;
}

export async function startServer(): Promise<ServerHandle> {
  const config = loadConfig();
  const logger = new Logger(config.logLevel);

  const keys = deriveKeys(config.jwtSecret);
  if (config.jwtSecretEphemeral) {
    logger.warn("auth.jwt_secret_ephemeral", {
      hint: "没配 TC_JWT_SECRET，这次启动现生成了一把随机的；重启后所有 access token 会失效",
    });
  }

  const pool = createDb(config.mysql, logger);

  const schema = loadSchema(config.contractPath);
  const router = new Router({
    schema,
    handlers: buildHandlers(pool, config, logger),
    publicEndpoints: PUBLIC_ENDPOINTS,
    verify: (token) => verifyAccessToken(token, keys.jwt),
  });

  const server: Server = createServer((req, res) => {
    // 配对请求的实时推送走 SSE——**在路由之前**拦截。
    // 它返回 text/event-stream 不是 JSON，所以不在契约里。
    const url = new URL(req.url ?? "/", "http://localhost");
    if (req.method === "GET" && url.pathname === "/v1/bind/stream") {
      handleBindStream(req, res, {
        pool,
        logger,
        verify: (token) => verifyAccessToken(token, keys.jwt),
        pending: makePendingLookup(pool),
        mine: makeMineLookup(pool),
      });
      return;
    }
    void router.handle(req, res);
  });

  // 定期清理：「只投递不存储」「不留历史」靠它兑现。
  const cleanup = startCleanup(pool, logger, config.cleanupIntervalSec);

  await new Promise<void>((resolve) => {
    server.listen(config.port, config.host, () => resolve());
  });

  const addr = server.address();
  const port = typeof addr === "object" && addr ? addr.port : config.port;
  const url = `http://${config.host}:${port}`;
  logger.info("server.started", {
    url,
    contract: config.contractPath,
    endpoints: router.endpoints.length,
  });

  return {
    port,
    url,
    pool,
    cleanup,
    close: async () => {
      cleanup.stop();
      await new Promise<void>((resolve) => {
        server.close(() => resolve());
      });
      await pool.end();
    },
  };
}

// 直接跑这个文件时启服务（被 import 时不启）。
const isMain =
  process.argv[1] !== undefined &&
  import.meta.url === pathToFileURL(process.argv[1]).href;
if (isMain) {
  startServer().catch((err: unknown) => {
    process.stderr.write(`启动失败：${String(err)}\n`);
    process.exit(1);
  });
}
