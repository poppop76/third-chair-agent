// -*- coding: utf-8 -*-
// 通知对方（走中转信箱）。
//
// **通知是尽力而为的。**
//
// 为什么不把通知放进业务事务：
//     绑定的成立不应该因为「信箱写不进去」而失败——
//     那是两件事。而且信箱是「只投递不存储」的设计，
//     它挂了不该拖垮绑定。
//
//     所以：**通知失败只记日志，不影响返回结果**。

import type { Pool } from "mysql2/promise";
import * as relay from "./repo/relay.ts";
import type { Logger } from "./log.ts";

/**
 * 信箱的 kind。**五种，够覆盖所有场景**。
 *
 * 与契约的枚举一一对应：
 *   hint          AI 生成的隐蔽提示（**用户内容**，最敏感）
 *   notice        状态变化通知（具体看 payload.event）
 *   match_request 有人用我的匹配码（等我确认）
 *   share_request 共享请求（等我同意）
 *   date_invite   约会邀请（等我答应）
 */
export const KIND = {
  hint: "hint",
  notice: "notice",
  matchRequest: "match_request",
  shareRequest: "share_request",
  dateInvite: "date_invite",
} as const;

/** notice 的 event（说明是什么事）。 */
export const EVENT = {
  bindAccepted: "bind_accepted",
  bindDeclined: "bind_declined",
  unbind: "unbind",
  shareApproved: "share_approved",
  shareDeclined: "share_declined",
  dateAccepted: "date_accepted",
  dateDeclined: "date_declined",
} as const;

export interface NotifyDeps {
  pool: Pool;
  logger: Logger;
  /** 通知在信箱里活多久（秒）。 */
  ttlSec: number;
}

/**
 * 投递一条通知。
 *
 * **失败不抛**——返回 false，让调用方决定要不要记一笔。
 */
export async function notify(
  deps: NotifyDeps,
  toAccountId: string,
  kind: string,
  payload: Record<string, unknown>,
): Promise<boolean> {
  try {
    await relay.insertRelayItem(
      deps.pool,
      toAccountId,
      null,
      kind,
      payload,
      deps.ttlSec,
    );
    return true;
  } catch (err) {
    deps.logger.warn("notify.failed", {
      kind,
      to_account_id: toAccountId,
      error: String(err),
    });
    return false;
  }
}
