// -*- coding: utf-8 -*-
// 各种 id。**服务端生成**，不是客户端给的。
//
// 为什么不让客户端给：
//     客户端能编 id，就能冒充别人的资源
//     （改个 id 就读到别人的迁移包）。id 必须在服务端生。

import { randomBytes } from "node:crypto";

export const ID = {
  account: "acc_",
  device: "dev_",
  session: "ses_",
  bindRequest: "bnd_",
  binding: "bnd_",
  shareRequest: "shr_",
  dateInvite: "din_",
  relay: "rly_",
  migration: "mig_",
} as const;

/**
 * 生成一个 id：前缀 + 十六进制随机数。
 *
 * 6 字节 = 12 位十六进制 = 48 bit。够用，且不可枚举。
 * 迁移包用 8 字节（16 位）——它要防「猜到别人的包」。
 */
export function newId(prefix: string, bytes = 6): string {
  return prefix + randomBytes(bytes).toString("hex");
}

// 关系 id 的派生在 invite.ts —— 它跟匹配码是同一件事（跨边界要对得上），
// 放在一处免得有两份实现漂掉。
