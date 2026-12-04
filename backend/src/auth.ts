// -*- coding: utf-8 -*-
// 鉴权。
//
// 为什么本地也要令牌：
//     本机端口是**任何本机进程**都能连的，而这个进程握着用户的全部记忆。
//     没有令牌，同机的任何程序都能读你的私密层。
//     —— plugin-api.md 11.5 第 3 条，不是可选项。
//
// 令牌从哪来：宿主（App）生成，经环境变量或启动参数交给服务。
// 服务这边是「比对」，不是「校验格式」——它就是个随机串。

import { timingSafeEqual } from "node:crypto";

/** 定长比较，避免时间侧信道。 */
function safeEqual(a: string, b: string): boolean {
  const ab = Buffer.from(a, "utf8");
  const bb = Buffer.from(b, "utf8");
  if (ab.length !== bb.length) {
    // 长度不同也要走一次比较，免得用返回时间猜长度。
    timingSafeEqual(ab, ab);
    return false;
  }
  return timingSafeEqual(ab, bb);
}

export function extractToken(header: string | undefined): string {
  if (!header) return "";
  const m = /^Bearer\s+(.+)$/i.exec(header.trim());
  return m?.[1]?.trim() ?? "";
}

export function checkToken(expected: string, got: string): boolean {
  if (!expected) return true; // 没配令牌 = 不校验（仅限开发）
  return safeEqual(expected, got);
}
