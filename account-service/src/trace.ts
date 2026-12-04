// -*- coding: utf-8 -*-
// trace_id：一轮一个，贯穿客户端 -> 服务端 -> 日志 -> 响应。
//
// 为什么每轮一个：
//     用户报「刚才那条消息出错了」，你得能从**一条** id
//     把这次请求的日志全捞出来。没有 trace_id 就只能靠时间猜。

import { randomBytes } from "node:crypto";

export const TRACE_HEADER = "x-trace-id";

/** 从请求头拿；没有就现生成一个。 */
export function resolveTraceId(header: string | undefined): string {
  const v = header?.trim();
  if (v && /^[A-Za-z0-9_-]{8,64}$/.test(v)) return v;
  return randomBytes(12).toString("hex");
}
