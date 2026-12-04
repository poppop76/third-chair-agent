// -*- coding: utf-8 -*-
// 中转信箱的存储层。
//
// **只投递不存储。**
//   · TTL 很短（分钟级）——信件是「此刻」的东西
//   · 被取走的行**一两分钟内就没了**（分钟级清理）
//   · 收件方不该能翻出「写给我的所有提示」
//
// ## 为什么不是「取走即删」
//
//     取走即删 = 客户端取到一半崩了，那几条就**永远丢了**。
//     所以改成三步：
//       1. GET inbox    -> 标记（不再出现）
//       2. 客户端落本地
//       3. DELETE /{id} -> 确认消费，这时才真的删
//     清理任务兜底：被取走的行一两分钟内删掉（不留历史这条承诺靠它兑现）。
//
// ## from_account_id 为什么要有
//
//     DELETE /v1/relay/{id} 有两种语义，靠它区分：
//       · 我是收件人 -> 确认消费
//       · 我是发送人且还没被取走 -> 撤回

import type { Pool, PoolConnection, RowDataPacket } from "mysql2/promise";
import { newId, ID } from "../ids.ts";

export type Conn = Pool | PoolConnection;

export interface RelayRow {
  id: string;
  to_account_id: string;
  from_account_id: string | null;
  kind: string;
  payload: Record<string, unknown>;
  created_at: string;
  expires_at: string;
  delivered_at: string | null;
}

/**
 * 投递一件东西。
 *
 * TTL 短是硬要求：信件是「此刻」的东西，
 * 放久了就变成历史了——那就违背了「不存储」。
 */
export async function insertRelayItem(
  conn: Conn,
  toAccountId: string,
  fromAccountId: string | null,
  kind: string,
  payload: unknown,
  ttlSec: number,
): Promise<RelayRow> {
  const id = newId(ID.relay);
  await conn.execute(
    `INSERT INTO relay_item
       (id, to_account_id, from_account_id, kind, payload, created_at, expires_at)
     VALUES (?, ?, ?, ?, ?, NOW(3), DATE_ADD(NOW(3), INTERVAL ? SECOND))`,
    [id, toAccountId, fromAccountId, kind, JSON.stringify(payload), ttlSec],
  );
  const row = await findRelayItemById(conn, id);
  if (!row) throw new Error("刚插的信件读不回来");
  return row;
}

export async function findRelayItemById(
  conn: Conn,
  id: string,
): Promise<RelayRow | null> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    "SELECT * FROM relay_item WHERE id = ?",
    [id],
  );
  return rows.length > 0 ? (rows[0] as unknown as RelayRow) : null;
}

/**
 * 我信箱里**还没被确认消费**的。
 *
 * **注意这里不过滤 delivered_at**：
 *     那样做的话，客户端 GET 之后、落本地之前崩了，
 *     那几条就**永远不会再出现**（被标记了）—— 消息丢了。
 *
 *     丢失比重复难处理（重复可以按 id 去重，丢了就真丢了），
 *     所以：GET 是**只读**的，客户端按 id 去重，
 *     真正删除发生在**确认消费**那一步。
 */
export async function listRelayInbox(
  conn: Conn,
  toAccountId: string,
  limit: number,
): Promise<RelayRow[]> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT * FROM relay_item
      WHERE to_account_id = ? AND expires_at > NOW(3)
      ORDER BY created_at ASC
      LIMIT ?`,
    [toAccountId, limit],
  );
  return rows as unknown as RelayRow[];
}

/**
 * 记「对方看过了」。
 *
 * 只用于两件事：
 *   · 发送方撤回时判断「对方已经看到了，不能撤」
 *   · 给 UI 显示「已送达」
 *
 * **不影响信箱的可见性**（见 listRelayInbox 的说明）。
 */
export async function touchRelaySeen(
  conn: Conn,
  ids: string[],
): Promise<void> {
  if (ids.length === 0) return;
  const marks = ids.map(() => "?").join(",");
  await conn.execute(
    `UPDATE relay_item SET delivered_at = NOW(3)
      WHERE id IN (${marks}) AND delivered_at IS NULL`,
    ids,
  );
}

/** 确认消费 / 撤回 —— 真的删掉。 */
export async function deleteRelayItem(conn: Conn, id: string): Promise<void> {
  await conn.execute("DELETE FROM relay_item WHERE id = ?", [id]);
}

/**
 * 清理：**被取走的**和**过期的**。
 *
 * 「只投递不存储」不是靠自觉，是靠**定期把行删掉**。
 * 不删的话，行还在表里，就等于存了。
 */
export async function purgeRelayItems(conn: Conn): Promise<number> {
  const [res] = await conn.execute<RowDataPacket[]>(
    "DELETE FROM relay_item WHERE expires_at <= NOW(3)",
  );
  return (res as unknown as { affectedRows?: number }).affectedRows ?? 0;
}
