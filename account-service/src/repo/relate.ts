// -*- coding: utf-8 -*-
// 配对与拉黑的存储层。
//
// 三个表：
//   bind_request     配对请求（会合点）。匹配码只存摘要
//   binding          绑定关系。保留历史，「当前唯一」由生成列管
//   blocked_account  拉黑名单。单向记录、双向生效
//
// **这一层的每个查询都要能回答一个问题**：
//     「这个人现在能不能发起匹配？」
//     答：没有生效中的 binding（binding.released_at IS NULL）、
//         且双方都没有互相拉黑。
//
// 所有写操作都接受 `Pool | PoolConnection`——
// 需要跟别的写**放在一个事务里**时，调用方传连接。

import type { Pool, PoolConnection, RowDataPacket } from "mysql2/promise";
import { newId, ID } from "../ids.ts";

export type Conn = Pool | PoolConnection;

export interface BindRequestRow {
  id: string;
  issuer_account_id: string;
  issuer_member_id: string;
  code_digest: string;
  state: "issued" | "redeemed" | "accepted" | "declined" | "expired";
  issued_at: string;
  expires_at: string;
  attempts: number;
  redeemer_account_id: string | null;
  redeemer_member_id: string | null;
  redeemer_device_id: string | null;
  redeemed_at: string | null;
  peer_name: string | null;
  decided_at: string | null;
}

export interface BindingRow {
  id: string;
  account_id: string;
  peer_account_id: string;
  peer_member_id: string;
  relation_id: string;
  bound_at: string;
  released_at: string | null;
}

export interface BlockedRow {
  account_id: string;
  blocked_account_id: string;
  created_at: string;
  /** 对方的昵称（联表查出来的，可能为空）。 */
  display_name: string | null;
}

// ---------------------------------------------------------------- 配对请求

/**
 * 找「**可以拿来 redeem**」的配对请求。
 *
 * 只认 `state='issued'` —— 已经被人 redeem 过的码**不能再被第二个人 redeem**，
 * 否则后来的人会把先来的那个覆盖掉，那个人就静默地丢了请求。
 */
export async function findRedeemableBindRequestByDigest(
  conn: Conn,
  codeDigest: string,
): Promise<BindRequestRow | null> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT * FROM bind_request
      WHERE code_digest = ?
        AND state = 'issued'
        AND expires_at > NOW(3)`,
    [codeDigest],
  );
  return rows.length > 0 ? (rows[0] as unknown as BindRequestRow) : null;
}

/**
 * 找「**我已经用这个码 redeem 过**」的请求。
 *
 * 用来做**幂等**：移动端网络重试很常见，
 * 重试一次不该报错、也不该产生第二个请求。
 */
export async function findRedeemedByDigestAndRedeemer(
  conn: Conn,
  codeDigest: string,
  redeemerAccountId: string,
): Promise<BindRequestRow | null> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT * FROM bind_request
      WHERE code_digest = ?
        AND state IN ('redeemed','accepted')
        AND redeemer_account_id = ?
      ORDER BY redeemed_at DESC`,
    [codeDigest, redeemerAccountId],
  );
  return rows.length > 0 ? (rows[0] as unknown as BindRequestRow) : null;
}

/**
 * **我发起的**那些匹配请求（我是拿对方码来换的那个人）。
 *
 * 用途：发起方要知道结果——
 * 对方点了接受还是拒绝。这件事不能只靠发起方自己轮询
 * （要一直轮询），服务器推过去更好（见 routes/stream.ts 的 bind_result）。
 *
 * 只取还没定论的（redeemed）和已经有结果的（accepted / declined）：
 * - redeemed  = 还在等对方拍板
 * - accepted  = 对方同意了
 * - declined  = 对方拒绝了
 *
 * expired 的不用推——它自己会过期，发了也没意义。
 */
export async function listMyRedeemedRequests(
   conn: Conn,
   redeemerAccountId: string,
): Promise<BindRequestRow[]> {
   const [rows] = await conn.execute<RowDataPacket[]>(
      `SELECT * FROM bind_request
        WHERE redeemer_account_id = ?
        AND state IN ('redeemed','accepted','declined')
        ORDER BY redeemed_at DESC`,
      [redeemerAccountId],
   );
   return rows as unknown as BindRequestRow[];
}

export async function findBindRequestById(
  conn: Conn,
  id: string,
): Promise<BindRequestRow | null> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    "SELECT * FROM bind_request WHERE id = ?",
    [id],
  );
  return rows.length > 0 ? (rows[0] as unknown as BindRequestRow) : null;
}

/**
 * 记一次「用码来」。
 *
 * 同时记下**对方的昵称**（`peer_name`）——
 * 发起方确认时要看到「是谁来换了」，
 * 这是整个流程里**唯一能识破冒充**的地方。
 */
export async function markBindRequestRedeemed(
  conn: Conn,
  id: string,
  redeemerAccountId: string,
  redeemerMemberId: string,
  redeemerDeviceId: string,
  peerName: string | null = null,
): Promise<void> {
  await conn.execute(
    `UPDATE bind_request
        SET state = 'redeemed',
            attempts = attempts + 1,
            redeemer_account_id = ?,
            redeemer_member_id = ?,
            redeemer_device_id = ?,
            peer_name = COALESCE(?, peer_name),
            redeemed_at = NOW(3)
      WHERE id = ?`,
    [redeemerAccountId, redeemerMemberId, redeemerDeviceId, peerName, id],
  );
}

/** 发起方拍板：接受 / 拒绝。 */
export async function decideBindRequest(
  conn: Conn,
  id: string,
  accept: boolean,
): Promise<void> {
  await conn.execute(
    "UPDATE bind_request SET state = ?, decided_at = NOW(3) WHERE id = ?",
    [accept ? "accepted" : "declined", id],
  );
}

/**
 * 签发一个匹配码。
 *
 * `code_active` 生成列保证**全用户唯一**：
 * 同摘要在「在用」状态下撞库会被唯一索引直接拒。
 */
export async function insertBindRequest(
  conn: Conn,
  issuerAccountId: string,
  issuerMemberId: string,
  codeDigest: string,
  ttlSec: number,
): Promise<BindRequestRow> {
  const id = newId(ID.bindRequest);
  await conn.execute(
    `INSERT INTO bind_request
       (id, issuer_account_id, issuer_member_id, code_digest, state, issued_at, expires_at)
     VALUES (?, ?, ?, ?, 'issued', NOW(3), DATE_ADD(NOW(3), INTERVAL ? SECOND))`,
    [id, issuerAccountId, issuerMemberId, codeDigest, ttlSec],
  );
  const row = await findBindRequestById(conn, id);
  if (!row) throw new Error("刚插的配对请求读不回来");
  return row;
}

/**
 * 作废我之前签发的、**还没人用**的码。
 *
 * 只作废 `state='issued'` 的——
 * `redeemed` 的（有人在等我确认）**不能动**，
 * 动了就等于把人家的请求丢了。
 *
 * 这就是「码会定期轮换，旧码立刻失效」：
 *     换码 = 用户主动重签；到期 = TTL 自然失效。
 */
export async function expireIssuedBindRequests(
  conn: Conn,
  issuerAccountId: string,
): Promise<number> {
  const [res] = await conn.execute<RowDataPacket[]>(
    `UPDATE bind_request
        SET state = 'expired'
      WHERE issuer_account_id = ? AND state = 'issued'`,
    [issuerAccountId],
  );
  return (res as unknown as { affectedRows?: number }).affectedRows ?? 0;
}

/**
 * 作废「某人发来的、还在等我确认」的请求。
 *
 * 拉黑的时候用：拉黑之后，那个人**不能**再匹配上。
 */
export async function declinePendingBindRequests(
  conn: Conn,
  issuerAccountId: string,
  redeemerAccountId: string,
): Promise<number> {
  const [res] = await conn.execute<RowDataPacket[]>(
    `UPDATE bind_request
        SET state = 'declined', decided_at = NOW(3)
      WHERE issuer_account_id = ? AND redeemer_account_id = ? AND state = 'redeemed'`,
    [issuerAccountId, redeemerAccountId],
  );
  return (res as unknown as { affectedRows?: number }).affectedRows ?? 0;
}

/** 待我确认的（有人用我的码来换，但还没拍板）。 */
export async function listPendingBindRequests(
  conn: Conn,
  issuerAccountId: string,
): Promise<BindRequestRow[]> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT * FROM bind_request
      WHERE issuer_account_id = ? AND state = 'redeemed'
      ORDER BY redeemed_at ASC`,
    [issuerAccountId],
  );
  return rows as unknown as BindRequestRow[];
}

// ---------------------------------------------------------------- 绑定

export async function findCurrentBinding(
  conn: Conn,
  accountId: string,
): Promise<BindingRow | null> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    "SELECT * FROM binding WHERE account_id = ? AND released_at IS NULL",
    [accountId],
  );
  return rows.length > 0 ? (rows[0] as unknown as BindingRow) : null;
}

/**
 * 建立绑定。
 *
 * **一行一个方向**：A 绑 B 会插两行（A->B、B->A），
 * 这样「我跟谁绑着」不用 union，索引也直。
 *
 * 两行必须在**同一个事务**里插——
 * 插了一行没插另一行 = 单边绑定，比没有更糟。
 */
export async function insertBinding(
  conn: Conn,
  accountId: string,
  peerAccountId: string,
  peerMemberId: string,
  relationId: string,
): Promise<void> {
  await conn.execute(
    `INSERT INTO binding
       (id, account_id, peer_account_id, peer_member_id, relation_id, bound_at)
     VALUES (?, ?, ?, ?, ?, NOW(3))`,
    [newId(ID.binding), accountId, peerAccountId, peerMemberId, relationId],
  );
}

/**
 * 解除绑定。**标记，不是删行**——历史留着。
 *
 * 双方都要解：绑定是两行，只解一边就是单边状态。
 */
export async function releaseBinding(
  conn: Conn,
  accountId: string,
): Promise<void> {
  await conn.execute(
    "UPDATE binding SET released_at = NOW(3) WHERE account_id = ? AND released_at IS NULL",
    [accountId],
  );
}

// ---------------------------------------------------------------- 拉黑

/**
 * 是不是被拉黑了。
 *
 * **两个方向都查**——拉黑是单向记录、双向生效：
 * A 拉黑 B 之后，A 和 B 互相都不能再发起匹配。
 */
export async function isBlockedEitherWay(
  conn: Conn,
  a: string,
  b: string,
): Promise<boolean> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT COUNT(*) AS n FROM blocked_account
      WHERE (account_id = ? AND blocked_account_id = ?)
         OR (account_id = ? AND blocked_account_id = ?)`,
    [a, b, b, a],
  );
  return Number((rows[0] as { n?: number } | undefined)?.n ?? 0) > 0;
}

/** 拉黑。**幂等**——重复拉黑不报错。 */
export async function insertBlocked(
  conn: Conn,
  accountId: string,
  blockedAccountId: string,
): Promise<void> {
  await conn.execute(
    `INSERT INTO blocked_account (account_id, blocked_account_id, created_at)
     VALUES (?, ?, NOW(3))
     ON DUPLICATE KEY UPDATE created_at = created_at`,
    [accountId, blockedAccountId],
  );
}

export async function removeBlocked(
  conn: Conn,
  accountId: string,
  blockedAccountId: string,
): Promise<void> {
  await conn.execute(
    "DELETE FROM blocked_account WHERE account_id = ? AND blocked_account_id = ?",
    [accountId, blockedAccountId],
  );
}

export async function listBlocked(
  conn: Conn,
  accountId: string,
): Promise<BlockedRow[]> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    `SELECT b.*, d.display_name
       FROM blocked_account b
       LEFT JOIN device d ON d.account_id = b.blocked_account_id
      WHERE b.account_id = ?
      ORDER BY b.created_at DESC`,
    [accountId],
  );
  return rows as unknown as BlockedRow[];
}
