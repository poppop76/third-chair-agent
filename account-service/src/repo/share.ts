// -*- coding: utf-8 -*-
// 共享定位的存储层。
//
// 三个表：
//   share_setting    大开关 + 4 个小权限（跟账号绑定，跨设备一致）
//   share_request    共享请求。**必须对方同意**——不是单方面开关
//   share_snapshot   唯一进服务器的用户内容：只有聚合值，没有坐标
//
// **敏感度分层**（整个账号域最要紧的一条）：
//   设置  -> 能不能看、看哪些      -> 账号域
//   数据  -> 行程、锚点、坐标      -> 设备域，永远不上服务器
//   这里只存「授权状态」+「聚合快照」。
//
// 所有写操作都接受 `Pool | PoolConnection`——
// 需要跟别的写**放在一个事务里**时，调用方传连接。

import type { Pool, PoolConnection, RowDataPacket } from "mysql2/promise";
import { newId, ID } from "../ids.ts";

export type Conn = Pool | PoolConnection;

export interface ShareRequestRow {
  id: string;
  requester_account_id: string;
  requester_member_id: string;
  target_account_id: string;
  fields: string[];
  state: "pending" | "approved" | "declined" | "expired" | "revoked";
  created_at: string;
  responded_at: string | null;
  expires_at: string;
  /** 对方的昵称（联表查出来的，可能为空）。 */
  from_name?: string | null;
}

export interface ShareSettingRow {
  owner_account_id: string;
  enabled: number;
  fields: string[];
  updated_at: string;
}

export interface ShareSnapshotRow {
  owner_account_id: string;
  viewer_account_id: string;
  payload: Record<string, unknown>;
  updated_at: string;
}

// ---------------------------------------------------------------- 设置

export async function getShareSetting(
  conn: Conn,
  ownerAccountId: string,
): Promise<ShareSettingRow | null> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    "SELECT * FROM share_setting WHERE owner_account_id = ?",
    [ownerAccountId],
  );
  return rows.length > 0 ? (rows[0] as unknown as ShareSettingRow) : null;
}

/**
 * 改共享设置。
 *
 * **UPSERT**：没有就建，有就改。
 * 共享设置**必须存在**（哪怕是「全关」），否则「没设置」和「显式关掉」
 * 分不清——前者该由上层决定是关还是开，后者是明确的关。
 */
export async function upsertShareSetting(
  conn: Conn,
  ownerAccountId: string,
  enabled: boolean,
  fields: string[],
): Promise<void> {
  await conn.execute(
    `INSERT INTO share_setting (owner_account_id, enabled, fields, updated_at)
     VALUES (?, ?, ?, NOW(3))
     ON DUPLICATE KEY UPDATE enabled = VALUES(enabled),
                             fields = VALUES(fields),
                             updated_at = VALUES(updated_at)`,
    [ownerAccountId, enabled ? 1 : 0, JSON.stringify(fields)],
  );
}

// ---------------------------------------------------------------- 请求

export async function insertShareRequest(
  conn: Conn,
  requesterAccountId: string,
  requesterMemberId: string,
  targetAccountId: string,
  fields: string[],
  ttlSec: number,
): Promise<ShareRequestRow> {
  const id = newId(ID.shareRequest);
  await conn.execute(
    `INSERT INTO share_request
       (id, requester_account_id, requester_member_id, target_account_id,
        fields, state, created_at, expires_at)
     VALUES (?, ?, ?, ?, ?, 'pending', NOW(3), DATE_ADD(NOW(3), INTERVAL ? SECOND))`,
    [
      id,
      requesterAccountId,
      requesterMemberId,
      targetAccountId,
      JSON.stringify(fields),
      ttlSec,
    ],
  );
  const row = await findShareRequestById(conn, id);
  if (!row) throw new Error("刚插的共享请求读不回来");
  return row;
}

export async function findShareRequestById(
  conn: Conn,
  id: string,
): Promise<ShareRequestRow | null> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    "SELECT * FROM share_request WHERE id = ?",
    [id],
  );
  return rows.length > 0 ? (rows[0] as unknown as ShareRequestRow) : null;
}

/**
 * 我批准过的请求 = **授权**。
 *
 * `requester` 是「想看的人」，`target` 是「数据的主人」。
 *
 * 用它做两件事：
 *   · PUT 快照：对方批准过我 -> 我才能把数据共享给他
 *   · GET 快照：他批准过我 -> 我才能看他的数据
 */
export async function findApprovedShareRequest(
  conn: Conn,
  requesterAccountId: string,
  targetAccountId: string,
): Promise<ShareRequestRow | null> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT * FROM share_request
      WHERE requester_account_id = ? AND target_account_id = ? AND state = 'approved'
      ORDER BY responded_at DESC
      LIMIT 1`,
    [requesterAccountId, targetAccountId],
  );
  return rows.length > 0 ? (rows[0] as unknown as ShareRequestRow) : null;
}

/**
 * 我收到的（别人要我共享）。
 *
 * 昵称用**子查询**取，不 join：
 *     一个账号可能有多台设备，各自的昵称不同，
 *     直接 join 会让同一条请求**出现好几行**。
 *     子查询按创建时间倒序取最新那台。
 */
export async function listShareRequestsInbox(
  conn: Conn,
  accountId: string,
): Promise<ShareRequestRow[]> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT r.*,
            (SELECT d.display_name FROM device d
              WHERE d.account_id = r.requester_account_id
              ORDER BY d.created_at DESC LIMIT 1) AS from_name
       FROM share_request r
      WHERE r.target_account_id = ? AND r.state = 'pending'
      ORDER BY r.created_at DESC`,
    [accountId],
  );
  return rows as unknown as ShareRequestRow[];
}

/** 我发出去的。 */
export async function listShareRequestsOutbox(
  conn: Conn,
  accountId: string,
): Promise<ShareRequestRow[]> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT r.*,
            (SELECT d.display_name FROM device d
              WHERE d.account_id = r.target_account_id
              ORDER BY d.created_at DESC LIMIT 1) AS to_name
       FROM share_request r
      WHERE r.requester_account_id = ?
      ORDER BY r.created_at DESC`,
    [accountId],
  );
  return rows as unknown as ShareRequestRow[];
}

/**
 * 幂等用：同一个人对同一个对象的**待处理**请求。
 *
 * 重复请求不该产生第二个待办——
 * 对方的收件箱里看到两条一样的请求，是很难解释的。
 */
export async function findPendingShareRequest(
  conn: Conn,
  requesterAccountId: string,
  targetAccountId: string,
): Promise<ShareRequestRow | null> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT * FROM share_request
      WHERE requester_account_id = ? AND target_account_id = ? AND state = 'pending'
      ORDER BY created_at DESC
      LIMIT 1`,
    [requesterAccountId, targetAccountId],
  );
  return rows.length > 0 ? (rows[0] as unknown as ShareRequestRow) : null;
}

/** 对方拍板：同意 / 拒绝 / 我撤回。 */
export async function respondShareRequest(
  conn: Conn,
  id: string,
  accept: boolean,
): Promise<void> {
  await conn.execute(
    "UPDATE share_request SET state = ?, responded_at = NOW(3) WHERE id = ?",
    [accept ? "approved" : "declined", id],
  );
}

export async function revokeShareRequest(
  conn: Conn,
  id: string,
): Promise<void> {
  await conn.execute(
    "UPDATE share_request SET state = 'revoked', responded_at = NOW(3) WHERE id = ?",
    [id],
  );
}

// ---------------------------------------------------------------- 快照

/**
 * 取对方共享给我的聚合值。
 *
 * **没有就是 null**——不返回空对象，让上层分得清
 * 「没共享」和「共享了但是空的」。
 */
export async function getShareSnapshot(
  conn: Conn,
  ownerAccountId: string,
  viewerAccountId: string,
): Promise<ShareSnapshotRow | null> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT * FROM share_snapshot
      WHERE owner_account_id = ? AND viewer_account_id = ?`,
    [ownerAccountId, viewerAccountId],
  );
  return rows.length > 0 ? (rows[0] as unknown as ShareSnapshotRow) : null;
}

/**
 * 覆盖式写快照。
 *
 * 主键是 (owner, viewer) → **写 N 次和写 1 次结果一样**。
 * 写失败只是数据陈旧，**不会累积偏差**。
 */
export async function upsertShareSnapshot(
  conn: Conn,
  ownerAccountId: string,
  viewerAccountId: string,
  payload: Record<string, unknown>,
): Promise<void> {
  await conn.execute(
    `INSERT INTO share_snapshot (owner_account_id, viewer_account_id, payload, updated_at)
     VALUES (?, ?, ?, NOW(3))
     ON DUPLICATE KEY UPDATE payload = VALUES(payload),
                             updated_at = VALUES(updated_at)`,
    [ownerAccountId, viewerAccountId, JSON.stringify(payload)],
  );
}

/** 我共享出去的所有快照（改设置时要挨个裁剪）。 */
export async function listSnapshotsByOwner(
  conn: Conn,
  ownerAccountId: string,
): Promise<ShareSnapshotRow[]> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    "SELECT * FROM share_snapshot WHERE owner_account_id = ?",
    [ownerAccountId],
  );
  return rows as unknown as ShareSnapshotRow[];
}

/** 撤销授权 -> 这一行立刻删。 */
export async function deleteShareSnapshot(
  conn: Conn,
  ownerAccountId: string,
  viewerAccountId: string,
): Promise<void> {
  await conn.execute(
    "DELETE FROM share_snapshot WHERE owner_account_id = ? AND viewer_account_id = ?",
    [ownerAccountId, viewerAccountId],
  );
}

/** 撤销授权 -> 我共享出去的全部快照立刻删。 */
export async function deleteShareSnapshotsByOwner(
  conn: Conn,
  ownerAccountId: string,
): Promise<number> {
  const [res] = await conn.execute<RowDataPacket[]>(
    "DELETE FROM share_snapshot WHERE owner_account_id = ?",
    [ownerAccountId],
  );
  return (res as unknown as { affectedRows?: number }).affectedRows ?? 0;
}
