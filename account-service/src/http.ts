// -*- coding: utf-8 -*-
// HTTP 的边角：读体、答体、答错。

import type { IncomingMessage, ServerResponse } from "node:http";
import { protocol, type AccountError } from "./errors.ts";

/**
 * 请求体上限。
 *
 * 32MB 是给「数据迁移包」留的口子——
 * 迁移包是**密文**的 base64，比原文大 4/3。
 * 本机 MySQL 的 max_allowed_packet 实测 64MB，
 * 所以 32MB 请求体 -> 24MB 密文 -> 32MB base64，够用。
 * 再大的包要走分块上传（见 docs/data-model.md 的已知边界）。
 */
export const MAX_BODY_BYTES = 32 * 1024 * 1024;

/**
 * 读 JSON 请求体。没 body 就给 undefined。
 *
 * ## 超限时**必须把流读完**
 *
 *     直接抛错会出问题：
 *     请求体还没读完就回响应，连接上的**剩余字节没人消费**，
 *     keep-alive 的连接状态就烂了 ——
 *     客户端的**下一个**请求直接 "fetch failed"。
 *     （这个坑本轮真踩了一次：一个 32MB 的上传把后面所有请求带崩了。）
 *
 *     所以：超限之后**继续把流读完但不再攒**，
 *     读完再报错，连接还是好的。
 *     攒到两倍上限还超 -> 直接毁掉连接（防「往死里灌」）。
 */
export async function readJsonBody(
  req: IncomingMessage,
): Promise<unknown> {
  const chunks: Buffer[] = [];
  let size = 0;
  let tooBig = false;
  for await (const chunk of req) {
    const buf = chunk as Buffer;
    size += buf.length;
    if (size > MAX_BODY_BYTES) {
      tooBig = true;
      chunks.length = 0; // 别再攒了
      if (size > MAX_BODY_BYTES * 2) {
        // 灌得太过分 -> 连连接一起毁掉
        req.destroy();
        throw protocol("请求体太大");
      }
      continue; // 但**继续把流读完**
    }
    chunks.push(buf);
  }
  if (tooBig) throw protocol("请求体太大");
  if (size === 0) return undefined;
  const text = Buffer.concat(chunks).toString("utf8");
  try {
    return JSON.parse(text) as unknown;
  } catch {
    throw protocol("请求体不是合法 JSON");
  }
}

/**
 * CORS 头。
 *
 * ## 为什么需要
 *
 * App 的页面来自 WebView（`http://localhost`），
 * 账号域在**另一台机器**的 `http://服务器:端口`——
 * 一定是跨域的。开发时也一样：前端跑在 vite dev server（5180），
 * 账号域在 8099。
 *
 * 不给 CORS 头，浏览器直接 `Failed to fetch`——**请求根本没发出去**，
 * 连服务器都收不到。
 *
 * ## 放开 Origin 安全吗
 *
 * 安全。真正的门是 **Bearer 令牌**：
 * 它只存在这台设备上（App 的本地存储），别的网页读不到。
 * 就算别人从自己的网页调这个接口，没有令牌也是 401。
 *
 * 所以这里放 `*` 是安全的——**前提是每个接口都要验令牌**。
 */
export const CORS_HEADERS: Record<string, string> = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "authorization, content-type, x-trace-id",
  "access-control-allow-methods": "GET, POST, PUT, DELETE, PATCH, OPTIONS",
  "access-control-max-age": "86400",
};

/** 答一个 JSON。 */
export function sendJson(
  res: ServerResponse,
  status: number,
  body: unknown,
  headers: Record<string, string> = {},
): void {
  const text = JSON.stringify(body ?? null);
  res.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    ...CORS_HEADERS,
    ...headers,
  });
  res.end(text);
}

/**
 * 答一个错误。
 *
 * 形状就是契约里的 `ErrorReply`：
 *   error_code   —— 固定枚举，宿主照着分支显示
 *   error_detail —— 一句给用户看的话，**不含内部细节**
 *   trace_id     —— 用户报障时能直接报出来的那个 id
 */
export function sendError(
  res: ServerResponse,
  err: AccountError,
  traceId: string,
  headers: Record<string, string> = {},
): void {
  sendJson(
    res,
    err.status,
    {
      error_code: err.code,
      error_detail: err.message,
      trace_id: traceId,
    },
    headers,
  );
}
