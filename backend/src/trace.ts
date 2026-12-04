// -*- coding: utf-8 -*-
// trace_id：一轮对话的唯一标识。
//
// 契约硬规矩第 4 条：每轮一个 trace_id，两边日志靠它对上。
// 两个进程最典型的故障就是「用户说有问题，两边日志对不上」——
// 没有这个 id，宿主报「这一轮很慢」，开发者看着两屏日志不知道是不是同一轮。

import { randomUUID } from "node:crypto";

/** 宿主传了就沿用，没传就生成。 */
export function resolveTraceId(incoming: unknown): string {
  if (typeof incoming === "string" && incoming.trim()) {
    // 只收可打印的短串，别把日志撑爆，也别被人塞控制字符。
    const trimmed = incoming.trim();
    if (trimmed.length <= 128 && /^[\w.:-]+$/.test(trimmed)) {
      return trimmed;
    }
  }
  return randomUUID();
}
