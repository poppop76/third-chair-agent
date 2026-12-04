// -*- coding: utf-8 -*-
// 限流。固定窗口计数器。
//
// 为什么自己写而不引 Redis：
//     仓库的既定决定是**不引入 Redis**，而且限流表在 MySQL 里完全够用
//     （写入量是「每账号每分钟几次」这个量级）。
//
// 窗口语义：**固定窗口**，不是滑动窗口。
//     第一个请求定下 window_start，窗口内 hits 递增；
//     窗口过期后**重置**（不是逐个请求滑动）。
//     代价是窗口边界可能放过 2 倍的量 —— 对防滥用来说可以接受，
//     而滑动窗口的实现复杂度高得多。

import type { Pool, PoolConnection, RowDataPacket } from "mysql2/promise";

export type Conn = Pool | PoolConnection;

/**
 * 记一次命中，返回**是否还在额度内**。
 *
 * @param bucket  "<动作>:<主体>"，例如 "redeem:acc_0123456789ab"
 * @param maxHits 窗口内最多几次
 * @param windowSec 窗口长度（秒）
 */
export async function hitRateLimit(
  conn: Conn,
  bucket: string,
  maxHits: number,
  windowSec: number,
): Promise<boolean> {
  // 先把过期的窗口重置，再递增。
  // 两条语句而不是一条：MySQL 的 UPDATE 里没法同时读和写同一列，
  // 拆成两步更清楚，代价是并发下会差 1 次（对限流来说无所谓）。
  await conn.execute(
    `INSERT INTO rate_limit (bucket, window_start, hits)
     VALUES (?, NOW(3), 1)
     ON DUPLICATE KEY UPDATE
       hits = IF(window_start <= DATE_SUB(NOW(3), INTERVAL ? SECOND), 1, hits + 1),
       window_start = IF(window_start <= DATE_SUB(NOW(3), INTERVAL ? SECOND), NOW(3), window_start)`,
    [bucket, windowSec, windowSec],
  );
  const [rows] = await conn.execute<RowDataPacket[]>(
    "SELECT hits FROM rate_limit WHERE bucket = ?",
    [bucket],
  );
  const hits = Number(rows[0]?.["hits"] ?? 0);
  return hits <= maxHits;
}

/** 读当前命中数（不递增）。 */
export async function peekRateLimit(
  conn: Conn,
  bucket: string,
): Promise<number> {
  const [rows] = await conn.execute<RowDataPacket[]>(
    "SELECT hits FROM rate_limit WHERE bucket = ?",
    [bucket],
  );
  return Number(rows[0]?.["hits"] ?? 0);
}

/** 清掉过期的窗口。跑一次就够，不用常驻。 */
export async function purgeRateLimits(conn: Conn): Promise<number> {
  const [res] = await conn.query(
    "DELETE FROM rate_limit WHERE window_start <= DATE_SUB(NOW(3), INTERVAL 1 DAY)",
  );
  return (res as unknown as { affectedRows?: number }).affectedRows ?? 0;
}
