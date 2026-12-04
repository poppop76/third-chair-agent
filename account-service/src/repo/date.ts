// -*- coding: utf-8 -*-
// 约会邀请与约会实时位置的存储层。
//
// 两个表，**权限模型完全不同**，所以不能合：
//
//   date_invite    邀请 -> 对方答应 -> 约会窗口打开
//   live_location  原始坐标，只留最新一条，分钟级 TTL
//
// ## 约会窗口
//
//     窗口 = [start_at 提前 30 分钟, start_at + minutes]
//
// **只有窗口开着才允许共享实时位置。**
// 这一条是整个产品里最敏感的门 ——
// 原始坐标比共享行程的聚合值敏感得多，
// 它能上服务器只因为：双向授权、只对一个人、只留最新一份、短 TTL。
//
// 提前 30 分钟是给「双方已经在路上了」留的 ——
// 不留的话，约会开始前大家都在路上却看不到对方位置，很奇怪。

import type { Pool, PoolConnection, RowDataPacket } from "mysql2/promise";
import { newId, ID } from "../ids.ts";

export type Conn = Pool | PoolConnection;

/** 约会窗口提前多久打开（分钟）。 */
export const DATE_LEAD_MIN = 30;

export interface DateInviteRow {
  id: string;
  inviter_account_id: string;
  inviter_member_id: string;
  invitee_account_id: string;
  state: "pending" | "accepted" | "declined" | "expired";
  minutes: number;
  start_at: string;
  accepted_at: string | null;
  session_expires_at: string | null;
  created_at: string;
  responded_at: string | null;
  expires_at: string;
  /** 对方昵称（联表查出来的，可能为空）。 */
  from_name?: string | null;
  to_name?: string | null;
}

export interface LiveLocationRow {
  owner_account_id: string;
  viewer_account_id: string;
  payload: { lat: number; lng: number; accuracy?: number; at?: string };
  updated_at: string;
  expires_at: string;
}

// ---------------------------------------------------------------- 邀请

export async function insertDateInvite(
  conn: Conn,
  inviterAccountId: string,
  inviterMemberId: string,
  inviteeAccountId: string,
  startAtMysql: string,
  minutes: number,
  ttlSec: number,
): Promise<DateInviteRow> {
  const id = newId(ID.dateInvite);
  await conn.execute(
    `INSERT INTO date_invite
       (id, inviter_account_id, inviter_member_id, invitee_account_id,
        state, minutes, start_at, created_at, expires_at)
     VALUES (?, ?, ?, ?, 'pending', ?, ?, NOW(3), DATE_ADD(NOW(3), INTERVAL ? SECOND))`,
    [id, inviterAccountId, inviterMemberId, inviteeAccountId, minutes, startAtMysql, ttlSec],
  );
  const row = await findDateInviteById(conn, id);
  if (!row) throw new Error("刚插的约会邀请读不回来");
  return row;
}

export async function findDateInviteById(
  conn: Conn,
  id: string,
): Promise<DateInviteRow | null> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    "SELECT * FROM date_invite WHERE id = ?",
    [id],
  );
  return rows.length > 0 ? (rows[0] as unknown as DateInviteRow) : null;
}

/**
 * 幂等用：同一个人对同一个对象的**待处理**邀请。
 *
 * 同一条待办出现两次，对方会懵。
 */
export async function findPendingDateInvite(
  conn: Conn,
  inviterAccountId: string,
  inviteeAccountId: string,
): Promise<DateInviteRow | null> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT * FROM date_invite
      WHERE inviter_account_id = ? AND invitee_account_id = ? AND state = 'pending'
      ORDER BY created_at DESC
      LIMIT 1`,
    [inviterAccountId, inviteeAccountId],
  );
  return rows.length > 0 ? (rows[0] as unknown as DateInviteRow) : null;
}

/** 我收到的（对方约我）。 */
export async function listDateInvitesInbox(
  conn: Conn,
  accountId: string,
): Promise<DateInviteRow[]> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT r.*,
            (SELECT d.display_name FROM device d
              WHERE d.account_id = r.inviter_account_id
              ORDER BY d.created_at DESC LIMIT 1) AS from_name
       FROM date_invite r
      WHERE r.invitee_account_id = ?
      ORDER BY r.created_at DESC`,
    [accountId],
  );
  return rows as unknown as DateInviteRow[];
}

/** 我发出的（我约了谁）。 */
export async function listDateInvitesOutbox(
  conn: Conn,
  accountId: string,
): Promise<DateInviteRow[]> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT r.*,
            (SELECT d.display_name FROM device d
              WHERE d.account_id = r.invitee_account_id
              ORDER BY d.created_at DESC LIMIT 1) AS to_name
       FROM date_invite r
      WHERE r.inviter_account_id = ?
      ORDER BY r.created_at DESC`,
    [accountId],
  );
  return rows as unknown as DateInviteRow[];
}

/**
 * 对方拍板：答应 / 拒绝。
 *
 * 答应时记下 `accepted_at` 和 `session_expires_at`——
 * 后者 = start_at + minutes，是**约会窗口的截止**。
 */
export async function respondDateInvite(
  conn: Conn,
  id: string,
  accept: boolean,
): Promise<void> {
  if (accept) {
    await conn.execute(
      `UPDATE date_invite
          SET state = 'accepted',
              accepted_at = NOW(3),
              responded_at = NOW(3),
              session_expires_at = DATE_ADD(start_at, INTERVAL minutes MINUTE)
        WHERE id = ?`,
      [id],
    );
  } else {
    await conn.execute(
      "UPDATE date_invite SET state = 'declined', responded_at = NOW(3) WHERE id = ?",
      [id],
    );
  }
}

/** 过期（对方答复时约会时间已经过去了）。 */
export async function expireDateInvite(conn: Conn, id: string): Promise<void> {
  await conn.execute(
    "UPDATE date_invite SET state = 'expired', responded_at = NOW(3) WHERE id = ?",
    [id],
  );
}

/**
 * 我们俩之间有没有**已接受**的约会。
 *
 * 这是「约会成立了吗」的判据。
 */
export async function findAcceptedDateInvite(
  conn: Conn,
  a: string,
  b: string,
): Promise<DateInviteRow | null> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT * FROM date_invite
      WHERE state = 'accepted'
        AND ((inviter_account_id = ? AND invitee_account_id = ?)
          OR (inviter_account_id = ? AND invitee_account_id = ?))
      ORDER BY start_at DESC
      LIMIT 1`,
    [a, b, b, a],
  );
  return rows.length > 0 ? (rows[0] as unknown as DateInviteRow) : null;
}

/**
 * **约会窗口开着没有** —— 实时位置的准入门。
 *
 * 窗口 = [start_at 提前 30 分钟, start_at + minutes]。
 *
 * 注意它比「已接受」更严：
 *     约会成立 ≠ 现在就能看位置。
 *     得等到了约会那天、提前半小时，才开。
 */
export async function isDateWindowOpen(
  conn: Conn,
  a: string,
  b: string,
): Promise<boolean> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT COUNT(*) AS n FROM date_invite
      WHERE state = 'accepted'
        AND ((inviter_account_id = ? AND invitee_account_id = ?)
          OR (inviter_account_id = ? AND invitee_account_id = ?))
        AND DATE_SUB(start_at, INTERVAL ? MINUTE) <= NOW(3)
        AND session_expires_at > NOW(3)`,
    [a, b, b, a, DATE_LEAD_MIN],
  );
  return Number((rows[0] as { n?: number } | undefined)?.n ?? 0) > 0;
}

// ---------------------------------------------------------------- 实时位置

/**
 * 覆盖式写实时位置。
 *
 * 主键 (owner, viewer) → 这一对**永远只有一行**——
 * 轨迹在结构上就**存不下来**（想存轨迹得一个 owner 多个时间点，
 * 主键直接不允许）。
 */
export async function upsertLiveLocation(
  conn: Conn,
  ownerAccountId: string,
  viewerAccountId: string,
  payload: unknown,
  ttlSec: number,
): Promise<LiveLocationRow> {
  await conn.execute(
    `INSERT INTO live_location
       (owner_account_id, viewer_account_id, payload, updated_at, expires_at)
     VALUES (?, ?, ?, NOW(3), DATE_ADD(NOW(3), INTERVAL ? SECOND))
     ON DUPLICATE KEY UPDATE payload = VALUES(payload),
                             updated_at = VALUES(updated_at),
                             expires_at = VALUES(expires_at)`,
    [ownerAccountId, viewerAccountId, JSON.stringify(payload), ttlSec],
  );
  const row = await getLiveLocationAny(conn, ownerAccountId, viewerAccountId);
  if (!row) throw new Error("刚写的实时位置读不回来");
  return row;
}

/**
 * 取对方的实时位置。
 *
 * **过期即失效**——查的时候必须带上 expires_at 判断，
 * 不能让上层拿到一条过期位置还当成新鲜的。
 */
export async function getLiveLocationAny(
  conn: Conn,
  ownerAccountId: string,
  viewerAccountId: string,
): Promise<(LiveLocationRow & { is_fresh?: number }) | null> {
  // **过期也要能取到**——
  //   对方手机上看到「没有位置」，可能是三种完全不同的事：
  //     · TA 压根没开定位权限
  //     · TA 手机关机了
  //     · TA 静止不动（省电策略）
  //   这三种对用户是**完全不同的消息**。
  //   所以陈旧的位置要留着（带 stale 标志），
  //   让 UI 能说「对方 5 分钟前在 XX，现在没有新位置」，
  //   而不是干巴巴一句「没有位置」。
  //
  // 仍然只有**一行**（最新的一条）—— 不是轨迹。
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT *, (expires_at > NOW(3)) AS is_fresh FROM live_location
      WHERE owner_account_id = ? AND viewer_account_id = ?`,
    [ownerAccountId, viewerAccountId],
  );
  return rows.length > 0
    ? (rows[0] as unknown as LiveLocationRow & { is_fresh?: number })
    : null;
}


/**
 * 作废我们之间**已接受**的约会。
 *
 * 拉黑的时候用：
 *     关系都断了，约会还开着的话，实时位置就还能传 ——
 *     那就等于「拉黑了还能看他在哪」，很别扭。
 */
export async function declineAcceptedDateInvites(
  conn: Conn,
  a: string,
  b: string,
): Promise<number> {
  const [res] = await conn.execute<RowDataPacket[]>(
    `UPDATE date_invite
        SET state = 'declined', responded_at = NOW(3)
      WHERE state = 'accepted'
        AND ((inviter_account_id = ? AND invitee_account_id = ?)
          OR (inviter_account_id = ? AND invitee_account_id = ?))`,
    [a, b, b, a],
  );
  return (res as unknown as { affectedRows?: number }).affectedRows ?? 0;
}

/** 清掉过期位置。跑一次就够，不用常驻。 */
export async function purgeExpiredLiveLocations(conn: Conn): Promise<number> {
  // 过期**一小时**才删（不是立刻删）：
  //   那行是「对方最后一次在哪」，立刻删了对方就只能看到一片空白，
  //   分不清「他没开权限」和「他刚不动」。
  //   留一小时足够说清「五分钟前他还在那」。
  //   留的仍然只有**一行** —— 不构成历史，更不是轨迹。
  const [res] = await conn.execute<RowDataPacket[]>(
    "DELETE FROM live_location WHERE expires_at <= DATE_SUB(NOW(3), INTERVAL 1 HOUR)",
  );
  return (res as unknown as { affectedRows?: number }).affectedRows ?? 0;
}

