// -*- coding: utf-8 -*-
// 测试用的**临时库**：建库 → 灌 schema → 用 → 删。
//
// 为什么不 mock：
//     这个服务一半的价值就在**跟 MySQL 的配合**——
//     生成列模拟的部分唯一索引、级联删除、UTC 时区、DATETIME(3) 的取回形态，
//     mock 一个都测不出来。mock 过的服务上线照样炸。
//
// 跑完自动删——**不碰用户自己的库**。

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createConnection, createPool, type Pool } from "mysql2/promise";

export const REPO_ROOT = fileURLToPath(new URL("../../..", import.meta.url));
export const SCHEMA_FILE = join(REPO_ROOT, "docs", "schema.mysql.sql");

export const MYSQL = {
  host: process.env["MYSQL_HOST"] ?? "127.0.0.1",
  port: Number.parseInt(process.env["MYSQL_PORT"] ?? "3306", 10),
  user: process.env["MYSQL_USER"] ?? "root",
  password: process.env["MYSQL_PASSWORD"] ?? "",
};

export interface TempDb {
  db: string;
  pool: Pool;
  dispose: () => Promise<void>;
}

/** 建一个临时库并把 schema 灌进去。 */
export async function makeTempDb(name: string): Promise<TempDb> {
  const db = name;
  const admin = await createConnection({ ...MYSQL, multipleStatements: true });
  await admin.query(`DROP DATABASE IF EXISTS ${db}`);
  await admin.query(`CREATE DATABASE ${db} CHARACTER SET utf8mb4`);
  await admin.query(`USE ${db}`);
  await admin.query(readFileSync(SCHEMA_FILE, "utf8"));
  await admin.end();

  const pool = createPool({
    ...MYSQL,
    database: db,
    waitForConnections: true,
    connectionLimit: 4,
    charset: "utf8mb4",
    timezone: "Z",
    dateStrings: true,
    supportBigNumbers: true,
  });
  // 跟生产一致的时区约定
  pool.on("connection", (conn) => {
    const raw = conn as unknown as {
      query: (sql: string, cb: (err: unknown) => void) => void;
    };
    raw.query("SET time_zone = '+00:00'", () => {});
  });

  return {
    db,
    pool,
    dispose: async () => {
      await pool.end();
      const admin2 = await createConnection(MYSQL);
      await admin2.query(`DROP DATABASE IF EXISTS ${db}`);
      await admin2.end();
    },
  };
}
