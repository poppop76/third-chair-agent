// -*- coding: utf-8 -*-
// 账号域的存储层：账号 / 设备 / 会话 / 绑定 / 共享设置。
//
// 这一层只认 SQL，**不懂业务**。
// 业务规则写在 routes/ 里——
//     这样换存储（比如以后要换 PostgreSQL）只需要改这一层。
//
// 全部用**参数化查询**（`execute`）：
//     手机号、昵称这些是用户输入，拼进 SQL 就是注入。
//     一处都不拼。

import type { Pool, PoolConnection, RowDataPacket } from "mysql2/promise";

export interface AccountRow {
  id: string;
  phone: string;
  password_hash: string;
  status: string;
  failed_logins: number;
  locked_until: string | null;
  created_at: string;
  last_login_at: string | null;
  /** 当前是不是被锁着（算出来的，不入库）。 */
  is_locked?: number;
}

export interface DeviceRow {
  id: string;
  account_id: string;
  member_id: string;
  platform: string;
  display_name: string | null;
  push_token: string | null;
  created_at: string;
  last_seen_at: string | null;
}

export interface SessionRow {
  id: string;
  account_id: string;
  device_id: string;
  refresh_hash: string;
  prev_refresh_hash: string | null;
  prev_until: string | null;
  issued_at: string;
  expires_at: string;
  revoked_at: string | null;
  /** 还没过期（算出来的，不入库）。 */
  is_valid?: number;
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

export interface ShareSettingRow {
  owner_account_id: string;
  enabled: number;
  /** JSON 列，运行时已经是数组（mysql2 自动解析）。 */
  fields: string[];
  updated_at: string;
}

// ---------------------------------------------------------------- 账号

export async function findAccountByPhone(
  pool: Pool,
  phone: string,
): Promise<AccountRow | null> {
  const [rows] = await pool.execute<RowDataPacket[]>(
    `SELECT *, (locked_until IS NOT NULL AND locked_until > NOW(3)) AS is_locked
       FROM account WHERE phone = ?`,
    [phone],
  );
  return rows.length > 0 ? (rows[0] as unknown as AccountRow) : null;
}

export async function findAccountById(
  pool: Pool,
  id: string,
): Promise<AccountRow | null> {
  const [rows] = await pool.execute<RowDataPacket[]>(
    "SELECT * FROM account WHERE id = ?",
    [id],
  );
  return rows.length > 0 ? (rows[0] as unknown as AccountRow) : null;
}

export async function insertAccount(
  conn: Pool | PoolConnection,
  id: string,
  phone: string,
  passwordHash: string,
): Promise<void> {
  await conn.execute(
    `INSERT INTO account (id, phone, password_hash, status, created_at, last_login_at)
     VALUES (?, ?, ?, 'active', NOW(3), NOW(3))`,
    [id, phone, passwordHash],
  );
}

/**
 * 记一次登录失败，够数就锁。
 *
 * **一条 SQL 干完**——用 application 层先读再写会有竞态：
 * 并发的十次错误登录会互相覆盖计数。数据库里加减才是原子的。
 */
export async function markLoginFailure(
  pool: Pool,
  id: string,
  maxFailed: number,
  lockMinutes: number,
): Promise<void> {
  await pool.execute(
    `UPDATE account
        SET failed_logins = failed_logins + 1,
            locked_until = CASE
              WHEN failed_logins + 1 >= ? THEN DATE_ADD(NOW(3), INTERVAL ? MINUTE)
              ELSE locked_until
            END
      WHERE id = ?`,
    [maxFailed, lockMinutes, id],
  );
}

/** 登录成功：清零失败计数、解除锁、记登录时间。 */
export async function markLoginSuccess(pool: Pool, id: string): Promise<void> {
  await pool.execute(
    "UPDATE account SET failed_logins = 0, locked_until = NULL, last_login_at = NOW(3) WHERE id = ?",
    [id],
  );
}

// ---------------------------------------------------------------- 设备

export async function findDeviceById(
  pool: Pool,
  id: string,
): Promise<DeviceRow | null> {
  const [rows] = await pool.execute<RowDataPacket[]>(
    "SELECT * FROM device WHERE id = ?",
    [id],
  );
  return rows.length > 0 ? (rows[0] as unknown as DeviceRow) : null;
}

export async function findDeviceByMemberId(
  pool: Pool,
  memberId: string,
): Promise<DeviceRow | null> {
  const [rows] = await pool.execute<RowDataPacket[]>(
    "SELECT * FROM device WHERE member_id = ?",
    [memberId],
  );
  return rows.length > 0 ? (rows[0] as unknown as DeviceRow) : null;
}

export async function insertDevice(
  conn: Pool | PoolConnection,
  id: string,
  accountId: string,
  memberId: string,
  platform: string,
  pushToken: string | null,
): Promise<void> {
  await conn.execute(
    `INSERT INTO device (id, account_id, member_id, platform, display_name, push_token, created_at, last_seen_at)
     VALUES (?, ?, ?, ?, NULL, ?, NOW(3), NOW(3))`,
    [id, accountId, memberId, platform, pushToken],
  );
}

/** 登录时刷新设备信息。 */
export async function touchDevice(
  pool: Pool,
  id: string,
  platform: string,
  pushToken: string | null,
): Promise<void> {
  await pool.execute(
    "UPDATE device SET platform = ?, push_token = COALESCE(?, push_token), last_seen_at = NOW(3) WHERE id = ?",
    [platform, pushToken, id],
  );
}

export async function setDisplayName(
  pool: Pool,
  id: string,
  displayName: string,
): Promise<void> {
  await pool.execute("UPDATE device SET display_name = ? WHERE id = ?", [
    displayName,
    id,
  ]);
}

/**
 * 这个账号**最新**那台设备。
 *
 * 一个账号可能有多台设备，各自昵称不同。
 * 「对方叫什么」这种展示用的名字，统一取**最新注册的那台**——
 * 跟收件箱/发件箱列表里的取法一致（不然同一个名字在不同页面不一样）。
 */
export async function findLatestDeviceByAccount(
  pool: Pool,
  accountId: string,
): Promise<DeviceRow | null> {
  const [rows] = await pool.execute<RowDataPacket[]>(
    "SELECT * FROM device WHERE account_id = ? ORDER BY created_at DESC LIMIT 1",
    [accountId],
  );
  return rows.length > 0 ? (rows[0] as unknown as DeviceRow) : null;
}

export async function listDevices(
  pool: Pool,
  accountId: string,
): Promise<DeviceRow[]> {
  const [rows] = await pool.execute<RowDataPacket[]>(
    "SELECT * FROM device WHERE account_id = ? ORDER BY created_at ASC",
    [accountId],
  );
  return rows as unknown as DeviceRow[];
}

// ---------------------------------------------------------------- 会话

export async function insertSession(
  conn: Pool | PoolConnection,
  id: string,
  accountId: string,
  deviceId: string,
  refreshHash: string,
  ttlSec: number,
): Promise<void> {
  await conn.execute(
    `INSERT INTO session (id, account_id, device_id, refresh_hash, issued_at, expires_at)
     VALUES (?, ?, ?, ?, NOW(3), DATE_ADD(NOW(3), INTERVAL ? SECOND))`,
    [id, accountId, deviceId, refreshHash, ttlSec],
  );
}

/** 按当前 refresh 哈希找会话。 */
export async function findSessionByRefreshHash(
  pool: Pool,
  hash: string,
): Promise<SessionRow | null> {
  const [rows] = await pool.execute<RowDataPacket[]>(
    "SELECT *, (expires_at > NOW(3)) AS is_valid FROM session WHERE refresh_hash = ?",
    [hash],
  );
  return rows.length > 0 ? (rows[0] as unknown as SessionRow) : null;
}

/**
 * 按「上一枚」哈希找会话——**宽限期**用。
 *
 * 见 schema.mysql.sql 里 session 的注释：
 * 轮换之后响应丢在半路时，App 手里的旧令牌还能用一次。
 */
export async function findSessionByPrevHash(
  pool: Pool,
  hash: string,
): Promise<SessionRow | null> {
  const [rows] = await pool.execute<RowDataPacket[]>(
    `SELECT *, (expires_at > NOW(3)) AS is_valid FROM session
      WHERE prev_refresh_hash = ? AND prev_until IS NOT NULL AND prev_until > NOW(3)`,
    [hash],
  );
  return rows.length > 0 ? (rows[0] as unknown as SessionRow) : null;
}

/**
 * 轮换 refresh：**原地**换，不新增行。
 *
 * 换的时候把旧的挪到 prev_refresh_hash，宽限期 60 秒。
 */
export async function rotateSession(
  pool: Pool,
  id: string,
  newHash: string,
  graceSec: number,
  ttlSec: number,
): Promise<void> {
  await pool.execute(
    `UPDATE session
        SET prev_refresh_hash = refresh_hash,
            prev_until = DATE_ADD(NOW(3), INTERVAL ? SECOND),
            refresh_hash = ?,
            issued_at = NOW(3),
            expires_at = DATE_ADD(NOW(3), INTERVAL ? SECOND)
      WHERE id = ?`,
    [graceSec, newHash, ttlSec, id],
  );
}

/** 吊销一个会话。 */
export async function revokeSession(pool: Pool, id: string): Promise<void> {
  await pool.execute(
    "UPDATE session SET revoked_at = NOW(3) WHERE id = ? AND revoked_at IS NULL",
    [id],
  );
}

/** 吊销某个设备的**全部**会话（注销用）。 */
export async function revokeDeviceSessions(
  pool: Pool,
  deviceId: string,
): Promise<void> {
  await pool.execute(
    "UPDATE session SET revoked_at = NOW(3) WHERE device_id = ? AND revoked_at IS NULL",
    [deviceId],
  );
}

// ---------------------------------------------------------------- 绑定 / 共享设置

export async function findCurrentBinding(
  pool: Pool,
  accountId: string,
): Promise<BindingRow | null> {
  const [rows] = await pool.execute<RowDataPacket[]>(
    "SELECT * FROM binding WHERE account_id = ? AND released_at IS NULL",
    [accountId],
  );
  return rows.length > 0 ? (rows[0] as unknown as BindingRow) : null;
}

export async function getShareSettings(
  pool: Pool,
  accountId: string,
): Promise<ShareSettingRow | null> {
  const [rows] = await pool.execute<RowDataPacket[]>(
    "SELECT * FROM share_setting WHERE owner_account_id = ?",
    [accountId],
  );
  return rows.length > 0 ? (rows[0] as unknown as ShareSettingRow) : null;
}
