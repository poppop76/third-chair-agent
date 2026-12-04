// -*- coding: utf-8 -*-
// MySQL 连接池。
//
// 为什么是池不是单连接：
//     Node 是单线程事件循环，一个连接同一时刻只能跑一条语句。
//     池让「并发请求」真的并发——这正是 MySQL 相对 SQLite 的意义所在。
//
// 三条必须设对的东西：
//   1. **时区**：服务器默认是 SYSTEM（跟着机器时区走），
//      不强制 UTC 的话，同一条记录在不同时区的机器上读出来差几小时。
//      连接建立时一律 `SET time_zone = '+00:00'`。
//   2. **字符集**：utf8mb4，不然 emoji 存不进去。
//   3. **dateStrings**：DATETIME 原样取回字符串，
//      免得驱动按本地时区做一次转换（转换了就对不上原值）。

import {
  createPool,
  type Pool,
  type PoolConnection,
  type ResultSetHeader,
  type RowDataPacket,
} from "mysql2/promise";
import type { MySqlConfig } from "./config.ts";
import type { Logger } from "./log.ts";

export function createDb(cfg: MySqlConfig, logger: Logger): Pool {
  const pool = createPool({
    host: cfg.host,
    port: cfg.port,
    user: cfg.user,
    password: cfg.password,
    database: cfg.database,
    waitForConnections: true,
    connectionLimit: cfg.poolSize,
    queueLimit: 0,
    charset: "utf8mb4",
    timezone: "Z",
    dateStrings: true,
    supportBigNumbers: true,
    connectTimeout: cfg.connectTimeoutMs,
  });

  // 每条连接刚建好就把时区钉死。
  //
  // 注意这里拿到的是**回调式**连接，不是 promise 版的：
  //     mysql2 的 promise 池把底层那条回调连接原样透出来。
  //     所以只能用回调形式，不能 `.catch()`。
  pool.on("connection", (conn: PoolConnection) => {
    const raw = conn as unknown as {
      query: (sql: string, cb: (err: unknown) => void) => void;
    };
    raw.query("SET time_zone = '+00:00'", (err: unknown) => {
      if (err) logger.error("db.session_init_failed", { error: String(err) });
    });
  });

  return pool;
}

/** 取一行。没有就是 null。 */
export async function one<T extends RowDataPacket>(
  pool: Pool,
  sql: string,
  params: unknown[] = [],
): Promise<T | null> {
  const [rows] = await pool.query<T[]>(sql, params);
  return rows.length > 0 ? (rows[0] as T) : null;
}

/** 取多行。 */
export async function many<T extends RowDataPacket>(
  pool: Pool,
  sql: string,
  params: unknown[] = [],
): Promise<T[]> {
  const [rows] = await pool.query<T[]>(sql, params);
  return rows;
}

/** 写。返回影响行数、insert id。 */
export async function run(
  pool: Pool,
  sql: string,
  params: unknown[] = [],
): Promise<ResultSetHeader> {
  const [res] = await pool.query<ResultSetHeader>(sql, params);
  return res;
}

/**
 * 开事务跑一段。
 *
 * 为什么这里手写事务而不是每个 handler 自己写：
 *     「要么都成，要么都不成」这个约束散在各个 handler 里，
 *     迟早有一处忘写。**收在一个地方才有意义**。
 */
export async function tx<T>(
  pool: Pool,
  fn: (conn: PoolConnection) => Promise<T>,
): Promise<T> {
  const conn = await pool.getConnection();
  try {
    await conn.beginTransaction();
    const out = await fn(conn);
    await conn.commit();
    return out;
  } catch (err) {
    try {
      await conn.rollback();
    } catch {
      // 回滚失败就让它去——原始异常更有价值。
    }
    throw err;
  } finally {
    conn.release();
  }
}

/**
 * MySQL 的 DATETIME -> ISO 8601。
 *
 * 因为设了 dateStrings，取回来的是 "2026-12-04 03:04:05.678"。
 * 契约里时间是字符串，宿主那边按 ISO 解析最省事。
 */
export function toIso(v: string | null | undefined): string | null {
  if (!v) return null;
  // "2026-12-04 03:04:05.678" -> "2026-12-04T03:04:05.678Z"
  const s = v.replace(" ", "T");
  return s.endsWith("Z") ? s : s + "Z";
}

/**
 * ISO 8601 -> MySQL DATETIME（**转成 UTC**）。
 *
 * 为什么不能简单地把 T 换成空格、把 Z 去掉：
 *     那样 `"2026-12-05T14:00:00+08:00"` 会变成
 *     `"2026-12-05 14:00:00+08:00"` —— MySQL 不认，
 *     而且时区也被无视了（我们一律存 UTC）。
 *
 * 所以走 Date 解析：任何合法 ISO 都归一到 UTC。
 *
 * 认得的格式：`2026-12-05T14:00:00Z`、`...T14:00:00.123Z`、
 * `...T14:00:00+08:00`。解析不了就返回 null（**不猜**）。
 */
export function isoToMysql(v: string): string | null {
  const t = Date.parse(String(v ?? "").trim());
  if (!Number.isFinite(t)) return null;
  const d = new Date(t);
  const p = (n: number, w = 2) => String(n).padStart(w, "0");
  return (
    `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())} ` +
    `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}:${p(d.getUTCSeconds())}.` +
    `${p(d.getUTCMilliseconds(), 3)}`
  );
}
