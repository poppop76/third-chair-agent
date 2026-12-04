// -*- coding: utf-8 -*-
// 数据迁移包的存储层。
//
// **服务器只见密文。**
//   · content 是 AES-256-GCM 的密文
//   · **没有口令哈希**——存了就等于给离线爆破的靶子
//     （所以验证完全在客户端做：解密失败就是口令错）
//   · salt / nonce 存着，因为客户端要用它们解密
//
// 一个包建议 ≤16MB（受 max_allowed_packet 限制），
// 更大的要改走分块上传——**已知边界，未实现**。

import type { Pool, RowDataPacket } from "mysql2/promise";
import { newId, ID } from "../ids.ts";

export interface MigrationRow {
  id: string;
  owner_account_id: string;
  device_id: string;
  salt: string;
  nonce: string;
  /** JSON 列，运行时已经是数组（mysql2 自动解析）。 */
  items: string[];
  size_bytes: number;
  content: Buffer;
  created_at: string;
  expires_at: string;
  downloaded_at: string | null;
  /** 密文的 sha256（去重 + 旁证）。 */
  content_hash?: string | null;
}

/**
 * 上传一个迁移包。
 *
 * id 用 8 字节随机（16 位十六进制）而不是 6 字节——
 * 这个 id 出现在下载链接里，**必须不可枚举**。
 */
export async function insertMigrationPackage(
  pool: Pool,
  ownerAccountId: string,
  deviceId: string,
  salt: string,
  nonce: string,
  items: string[],
  content: Buffer,
  contentHash: string,
  ttlSec: number,
): Promise<MigrationRow> {
  const id = newId(ID.migration, 8);
  // **幂等**：同一个内容只留一份。
  //
  // 网络重试会把同一个包上传两次 —— 没有去重的话服务器上会留下
  // 两个一模一样的包，用户还得分不清该用哪个。
  await pool.execute(
    `INSERT INTO migration_package
       (id, owner_account_id, device_id, salt, nonce, items, size_bytes,
        content_hash, content, created_at, expires_at)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NOW(3), DATE_ADD(NOW(3), INTERVAL ? SECOND))
     ON DUPLICATE KEY UPDATE id = id`,
    [
      id,
      ownerAccountId,
      deviceId,
      salt,
      nonce,
      JSON.stringify(items),
      content.byteLength,
      contentHash,
      content,
      ttlSec,
    ],
  );
  // 冲突时 insert 什么都没做，得按 hash 把那一份找出来。
  const row =
    (await findMigrationPackageByHash(pool, ownerAccountId, contentHash)) ??
    (await findMigrationPackage(pool, id));
  if (!row) throw new Error("刚插的迁移包读不回来");
  return row;
}

/** 按内容哈希找（去重用）。 */
export async function findMigrationPackageByHash(
  pool: Pool,
  ownerAccountId: string,
  contentHash: string,
): Promise<MigrationRow | null> {
  const [rows] = await pool.execute<RowDataPacket[]>(
    `SELECT * FROM migration_package
      WHERE owner_account_id = ? AND content_hash = ?`,
    [ownerAccountId, contentHash],
  );
  return rows.length > 0 ? (rows[0] as unknown as MigrationRow) : null;
}

export async function findMigrationPackage(
  pool: Pool,
  id: string,
): Promise<MigrationRow | null> {
  const [rows] = await pool.execute<RowDataPacket[]>(
    "SELECT * FROM migration_package WHERE id = ?",
    [id],
  );
  return rows.length > 0 ? (rows[0] as unknown as MigrationRow) : null;
}

/** 我上传过的包（不含内容，只看元信息）。 */
export async function listMigrationPackages(
  pool: Pool,
  ownerAccountId: string,
): Promise<MigrationRow[]> {
  const [rows] = await pool.execute<RowDataPacket[]>(
    `SELECT id, owner_account_id, device_id, salt, nonce, items, size_bytes,
            created_at, expires_at, downloaded_at
       FROM migration_package
      WHERE owner_account_id = ?
      ORDER BY created_at DESC`,
    [ownerAccountId],
  );
  return rows as unknown as MigrationRow[];
}

/** 下载后可以立刻删。 */
export async function deleteMigrationPackage(
  pool: Pool,
  id: string,
): Promise<void> {
  await pool.execute("DELETE FROM migration_package WHERE id = ?", [id]);
}

/** 记一下「这个包被拉走了」。 */
export async function markMigrationDownloaded(
  pool: Pool,
  id: string,
): Promise<void> {
  await pool.execute(
    "UPDATE migration_package SET downloaded_at = NOW(3) WHERE id = ?",
    [id],
  );
}

/** 清掉过期包。 */
export async function purgeExpiredMigrationPackages(
  pool: Pool,
): Promise<number> {
  const [res] = await pool.execute<RowDataPacket[]>(
    "DELETE FROM migration_package WHERE expires_at <= NOW(3)",
  );
  return (res as unknown as { affectedRows?: number }).affectedRows ?? 0;
}
