// -*- coding: utf-8 -*-
// 配对请求的实时推送（SSE）。
//
// ## 为什么要有这条
//
// 契约里只有 `GET /v1/bind/pending`——轮询。
// 轮询的问题是：**A 一旦离开配对页，就收不到「有人来连你」**。
// 而「对方收到提醒、点确认」正是这个流程的核心体验。
//
// ## 为什么用 SSE 而不是 WebSocket
//
// 单向就够（服务器 -> App），SSE 更简单：
//   - 普通 HTTP + `text/event-stream`，不用额外协议
//   - 自带断线重连
//   - **能用 fetch + ReadableStream 读** ->
//     能带 `Authorization` 头。
//     EventSource 不行，只能把令牌塞进 URL——那会让令牌出现在
//     代理和 WebView 的日志里。
//
// ## 为什么不是 FCM
//
// 要多一个 Firebase 项目、多一份 google-services.json，
// 而且国内访问 FCM 不稳。这个阶段 SSE 够用。
//
// ## 这个端点不在契约里
//
// 它返回的不是 JSON，是 `text/event-stream`。
// 契约（JSON Schema）描述的是「请求/响应的 JSON 形状」，
// 加一个非 JSON 的端点会让校验器无所适从。
// 所以它不进契约，在 server.ts 里**在路由之前**拦截。
//
// ## 怎么知道「有新的」
//
// 每条连接自己按固定间隔查一次数据库。
//
// 不用「redeem 时广播」那种事件驱动：多实例部署时，
// 广播不跨实例（要引入 Redis），而**查数据库天然跨实例正确**。
// 代价是每个连接 2 秒一次查询——用户量小的时候完全不是问题。

import type { IncomingMessage, ServerResponse } from "node:http";
import type { Pool } from "mysql2/promise";
import type { Logger } from "../log.ts";
import type { AccessClaims } from "../jwt.ts";
import { CORS_HEADERS } from "../http.ts";
import { toIso } from "../db.ts";
import * as relate from "../repo/relate.ts";

export interface BindStreamDeps {
  pool: Pool;
  logger: Logger;
  /** 验 access token。返回 null = 令牌不对。 */
  verify: (token: string) => AccessClaims | null;
  /** 查一次「待我确认的匹配请求」（我是发码的那一方）。 */
  pending: (accountId: string) => Promise<
    { id: string; state: string; peer_name?: string; created_at?: string }[]
  >;
  /** 查一次「我发起的匹配及其结果」（我是拿对方码来换的那一方）。 */
  mine: (accountId: string) => Promise<
    { id: string; state: string; decided_at?: string }[]
  >;
}

/** 多久查一次数据库（毫秒）。 */
const POLL_MS = 2000;
/** 心跳间隔（毫秒）。防止中间层把闲置连接掐掉。 */
const HEARTBEAT_MS = 15_000;

/** 从请求头里取 Bearer 令牌。 */
function bearer(req: IncomingMessage): string {
  const raw = req.headers["authorization"];
  const s = Array.isArray(raw) ? raw[0] : raw;
  if (!s) return "";
  return s.slice(7).trim();
}

/**
 * 处理 SSE 连接。
 *
 * 一直挂着，直到客户端断开。
 */
export function handleBindStream(
  req: IncomingMessage,
  res: ServerResponse,
  deps: BindStreamDeps,
): void {
  const token = bearer(req);
  const claims = deps.verify(token);
  if (!claims) {
    res.writeHead(401, {
      "content-type": "application/json; charset=utf-8",
      // **401 也要带 CORS 头**——不带的话浏览器报的是
      // 「Failed to fetch」（CORS 错误），把「令牌过期」这个真实原因藏起来了，
      // 排查时会被带偏很久。
      ...CORS_HEADERS,
    });
    res.end(JSON.stringify({ error_code: "unauthorized", error_detail: "令牌无效" }));
    return;
  }
  const accountId = claims.sub;

  res.writeHead(200, {
    "content-type": "text/event-stream; charset=utf-8",
    "cache-control": "no-cache, no-transform",
    connection: "keep-alive",
    // 关掉 nginx 之类的缓冲，不然事件会被攒着一起发。
    "x-accel-buffering": "no",
    // **实际响应也必须带 CORS 头**。
    // 预检（OPTIONS）带了还不够——浏览器还要看**这一条**响应。
    // 漏了它的表现是：Node 直连测试全过，浏览器却「Failed to fetch」。
    ...CORS_HEADERS,
  });

  // 已经推过的键——同一个状态不重复推。
  // 分两组：「我来连的」（发给码方）和「我发起的」（发给发起方）。
  //
  // **键是 id + state，不只是 id。**
  // 发起方那边，同一个请求会先出现 'redeemed'（等对方）、
  // 再变成 'accepted' 或 'declined'（对方拍板了）——
  // 只按 id 去重的话，最后那个结果就永远推不出去，
  // 发起方会一直卡在「等待对方确认」。
  const sentIncoming = new Set<string>();
  const sentMine = new Set<string>();
  let closed = false;

  const push = (event: string, data: unknown) => {
    if (closed) return;
    res.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
  };

  const poll = setInterval(() => {
    void (async () => {
      // 两个方向**各自 try**：一边挂了不影响另一边。
      // 之前是包在一个 try 里，`mine` 那边一抛异常，
      // 连 `pending` 都推不出去了。
      try {
        // 「有人来连我」——推给发码的那一方。
        const list = await deps.pending(accountId);
        for (const r of list) {
          if (sentIncoming.has(r.id)) continue;
          sentIncoming.add(r.id);
          push("bind_request", r);
        }
      } catch (err) {
        deps.logger.warn("bind.stream.poll_failed", {
          error: (err as Error).message,
        });
      }

      try {
        // 「我发起的匹配，结果出来了」——推给发起的那一方。
        // 对方点了接受还是拒绝，只有这一方需要知道。
        //
        // 'redeemed' 是「还在等对方」——发起方自己知道，不用推。
        // 只推有结论的（accepted / declined）。
        const mine = await deps.mine(accountId);
        for (const r of mine) {
          if (r.state === "redeemed") continue;
          const key = `${r.id}:${r.state}`;
          if (sentMine.has(key)) continue;
          sentMine.add(key);
          push("bind_result", r);
        }
      } catch (err) {
        // 查库失败就下轮再试——**不要因为一次失败就断开连接**，
        // 那会让 App 以为服务挂了，然后疯狂重连。
        deps.logger.warn("bind.stream.poll_failed", {
          error: (err as Error).message,
        });
      }
    })();
  }, POLL_MS);

  const heartbeat = setInterval(() => {
    if (!closed) res.write(": keepalive\n\n");
  }, HEARTBEAT_MS);

  const finish = () => {
    if (closed) return;
    closed = true;
    clearInterval(poll);
    clearInterval(heartbeat);
    try {
      res.end();
    } catch {
      /* 已经断了。 */
    }
  };

  req.on("close", finish);
  req.on("error", finish);
  res.on("error", finish);

  // 开连接先发一条，让客户端知道「通了」。
  res.write(`event: ready\ndata: {"ok":true}\n\n`);
  // 立刻查一次，别让用户等 2 秒。
  void (async () => {
    try {
      const list = await deps.pending(accountId);
      for (const r of list) {
        if (sentIncoming.has(r.id)) continue;
        sentIncoming.add(r.id);
        push("bind_request", r);
      }
      const mine = await deps.mine(accountId);
      for (const r of mine) {
        if (r.state === "redeemed") continue;
        const key = `${r.id}:${r.state}`;
        if (sentMine.has(key)) continue;
        sentMine.add(key);
        push("bind_result", r);
      }
    } catch {
      /* 下一轮再试。 */
    }
  })();

  deps.logger.info("bind.stream.opened", { account_id: accountId });
}

/** 给 server.ts 用的便捷封装：从 pool 直接查 pending。 */
export function makePendingLookup(pool: Pool) {
  return async (accountId: string) => {
    const rows = await relate.listPendingBindRequests(pool, accountId);
    return rows.map((r) => {
      const view: Record<string, unknown> = { id: r.id, state: r.state };
      if (r.peer_name) view["peer_name"] = r.peer_name;
      return view;
    }) as { id: string; state: string; peer_name?: string }[];
  };
}

/** 给 server.ts 用的便捷封装：查「我发起的匹配及其结果」。 */
export function makeMineLookup(pool: Pool) {
  return async (accountId: string) => {
    const rows = await relate.listMyRedeemedRequests(pool, accountId);
    return rows.map((r) => {
      const view: Record<string, unknown> = { id: r.id, state: r.state };
      // **用 toIso，不要直接 toISOString()**——
      // MySQL 驱动不保证把这个字段读成 Date 对象，
      // 直接调 toISOString 会在推送的关键路径上抛异常。
      const decided = toIso(r.decided_at);
      if (decided) view["decided_at"] = decided;
      return view;
    }) as { id: string; state: string; decided_at?: string }[];
  };
}
