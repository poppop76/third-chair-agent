// -*- coding: utf-8 -*-
// 配置：**只从环境变量读**。
//
// 仓库的既有规矩（docs/secret-handling.md）：密钥只从环境变量或系统保管库来，
// **不进配置文件、不进日志**。这里照办——代码里只有「变量名」，没有值。
//
// 为什么这个服务跟设备域用同一套规矩：
//     设备域那套已经定了，账号域再来一套「有的进配置文件有的不进」，
//     半年后没人记得哪个是哪个。

import { randomBytes } from "node:crypto";
import { fileURLToPath } from "node:url";

export interface MySqlConfig {
  host: string;
  port: number;
  user: string;
  password: string;
  database: string;
  /** 连接池大小。 */
  poolSize: number;
  connectTimeoutMs: number;
}

export interface Config {
  /** 监听地址。默认只绑回环——对外暴露要靠反向代理。 */
  host: string;
  port: number;
  /** JWT 签名密钥。 */
  jwtSecret: string;
  /**
   * 密钥是不是「这次启动现生成的」。
   *
   * 为什麼要单独记：
   *     没配密钥时**绝不能**拿空串去派生——
   *     HMAC-SHA256("", "tc-account-v1/jwt-access") 是个**公开可预测**的常量，
   *     谁都能拿它伪造 access token。
   *     所以要么随机生成一把，要么拒绝启动。
   */
  jwtSecretEphemeral: boolean;
  /** access token 有效期（秒）。 */
  accessTtlSec: number;
  /** refresh token 有效期（秒）。90 天。 */
  refreshTtlSec: number;
  /** refresh 轮换的宽限期（秒）。 */
  refreshGraceSec: number;
  /** 契约文件路径。 */
  contractPath: string;
  logLevel: "debug" | "info" | "warn" | "error" | "silent";
  mysql: MySqlConfig;
  /** scrypt 参数。写在哈希串里，将来换算法不用改表结构。 */
  scrypt: { N: number; r: number; p: number; keylen: number };
  /** 连续登录失败多少次就锁。 */
  maxFailedLogins: number;
  /** 锁多久（分钟）。 */
  lockMinutes: number;
  /** 匹配码有效期（秒）。默认 24 小时。 */
  inviteTtlSec: number;
  /** redeem 限流：窗口内最多试几次。 */
  redeemRateMax: number;
  /** redeem 限流窗口（秒）。 */
  redeemRateWindowSec: number;
  /** 中转信箱里一条通知活多久（秒）。 */
  relayTtlSec: number;
  /** 共享请求的有效期（秒）。 */
  shareRequestTtlSec: number;
  /** 上传快照的限流：窗口内最多几次。 */
  snapshotRateMax: number;
  /** 上传快照的限流窗口（秒）。 */
  snapshotRateWindowSec: number;
  /** 约会邀请的有效期（等对方答复用，秒）。 */
  dateInviteTtlSec: number;
  /** 信箱里一件东西的 payload 上限（字节）。 */
  relayMaxPayloadBytes: number;
  /** 一次最多取几件。 */
  relayInboxLimit: number;
  /** 清理任务的间隔（秒）。0 = 不自动跑。 */
  cleanupIntervalSec: number;
  /** 迁移包的有效期（秒）。 */
  migrationTtlSec: number;
  /** 迁移包密文的字节上限。 */
  migrationMaxBytes: number;
  /** 实时位置的有效期（秒）。分钟级。 */
  liveLocationTtlSec: number;
  /** 实时位置保留几位小数。3 位约等于 100 米。 */
  liveLocationPrecision: number;
  /** 实时位置上传限流：窗口内最多几次。 */
  liveLocationRateMax: number;
  /** 实时位置上传限流窗口（秒）。 */
  liveLocationRateWindowSec: number;
}

function envStr(name: string, fallback: string): string {
  const v = process.env[name];
  return v === undefined || v === "" ? fallback : v;
}

function envInt(name: string, fallback: number): number {
  const v = process.env[name];
  if (v === undefined || v === "") return fallback;
  const n = Number.parseInt(v, 10);
  return Number.isFinite(n) ? n : fallback;
}

export function loadConfig(): Config {
  const given = process.env["TC_JWT_SECRET"] ?? "";
  if (!given && envStr("TC_ENV", "development") === "production") {
    // 生产环境没有密钥就直接不启动——**不能静默生成**：
    //     静默生成的后果是「重启一次，所有人的 access token 全废」。
    throw new Error("缺 TC_JWT_SECRET（生产环境不许兜底生成）");
  }
  // 没配就现生成一把随机的。
  //
  // **不能用空串派生**——HMAC-SHA256("", label) 是个公开常量，
  // 谁都能拿它伪造 access token（实测已修，见 test/unit.test.ts）。
  // 随机的代价是「重启后所有 access token 失效」，
  // 而这本来就只发生在开发环境（生产环境上面已经抛异常了）。
  const secret = given || randomBytes(32).toString("hex");
  return {
    host: envStr("TC_ACC_HOST", "127.0.0.1"),
    port: envInt("TC_ACC_PORT", 8080),
    jwtSecret: secret,
    jwtSecretEphemeral: !given,
    accessTtlSec: envInt("TC_ACCESS_TTL_SEC", 900),
    refreshTtlSec: envInt("TC_REFRESH_TTL_SEC", 90 * 24 * 3600),
    refreshGraceSec: envInt("TC_REFRESH_GRACE_SEC", 60),
    contractPath: envStr(
      "TC_CONTRACT_FILE",
      fileURLToPath(
        new URL(
          "../../docs/contract/tc-account-v1.schema.json",
          import.meta.url,
        ),
      ),
    ),
    logLevel: envStr("TC_LOG_LEVEL", "info") as Config["logLevel"],
    mysql: {
      host: envStr("MYSQL_HOST", "127.0.0.1"),
      port: envInt("MYSQL_PORT", 3306),
      user: envStr("MYSQL_USER", "root"),
      password: process.env["MYSQL_PASSWORD"] ?? "",
      database: envStr("MYSQL_DATABASE", "third_chair"),
      poolSize: envInt("MYSQL_POOL_SIZE", 10),
      connectTimeoutMs: envInt("MYSQL_CONNECT_TIMEOUT_MS", 10_000),
    },
    scrypt: { N: 16384, r: 8, p: 1, keylen: 32 },
    maxFailedLogins: envInt("TC_MAX_FAILED_LOGINS", 5),
    lockMinutes: envInt("TC_LOCK_MINUTES", 15),
    inviteTtlSec: envInt("TC_INVITE_TTL_SEC", 24 * 3600),
    redeemRateMax: envInt("TC_REDEEM_RATE_MAX", 10),
    redeemRateWindowSec: envInt("TC_REDEEM_RATE_WINDOW_SEC", 600),
    relayTtlSec: envInt("TC_RELAY_TTL_SEC", 1800),
    shareRequestTtlSec: envInt("TC_SHARE_REQUEST_TTL_SEC", 7 * 24 * 3600),
    snapshotRateMax: envInt("TC_SNAPSHOT_RATE_MAX", 60),
    snapshotRateWindowSec: envInt("TC_SNAPSHOT_RATE_WINDOW_SEC", 60),
    dateInviteTtlSec: envInt("TC_DATE_INVITE_TTL_SEC", 24 * 3600),
    relayMaxPayloadBytes: envInt("TC_RELAY_MAX_PAYLOAD_BYTES", 4096),
    relayInboxLimit: envInt("TC_RELAY_INBOX_LIMIT", 50),
    cleanupIntervalSec: envInt("TC_CLEANUP_INTERVAL_SEC", 60),
    migrationTtlSec: envInt("TC_MIGRATION_TTL_SEC", 7 * 24 * 3600),
    migrationMaxBytes: envInt("TC_MIGRATION_MAX_BYTES", 18 * 1024 * 1024),
    liveLocationTtlSec: envInt("TC_LIVE_TTL_SEC", 120),
    liveLocationPrecision: envInt("TC_LIVE_PRECISION", 3),
    liveLocationRateMax: envInt("TC_LIVE_RATE_MAX", 30),
    liveLocationRateWindowSec: envInt("TC_LIVE_RATE_WINDOW_SEC", 60),
  };
}
