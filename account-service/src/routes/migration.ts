// -*- coding: utf-8 -*-
// 数据迁移组（4 个端点）。
//
// ## 这个组的第一原则：服务器只见密文
//
//     · 不解密
//     · **不存口令**（所以也没有口令哈希——存了就等于给离线爆破的靶子）
//     · 验证完全在客户端做：解密失败就是口令错
//
// 所以这一层能做的校验很有限，但有几条**必须**做：
//
//   1. **size_bytes 要跟实际密文长度对得上** —— 对不上说明客户端在说谎
//      或者中间被截断了，存进去等于存了个坏包
//   2. **base64 要合法** —— 不合法就是垃圾
//   3. **大小上限** —— 防滥用，也别把库撑爆
//
// ## 谁能下载
//
//     **只有 owner。** 迁移包 id 不可枚举（16 位十六进制），
//     但不可枚举不等于不能猜 —— 身份校验必须有。
//
// ## 幂等
//
//     网络重试会把同一个包上传两次 -> 按内容哈希去重，
//     服务器上只留一份，重复上传返回同一个 id。

import { createHash } from "node:crypto";
import type { Pool } from "mysql2/promise";
import type { Config } from "../config.ts";
import type { Logger } from "../log.ts";
import type { Handler, RouteContext } from "../router.ts";
import { notFound, protocol, unauthorized } from "../errors.ts";
import { toIso } from "../db.ts";
import * as acct from "../repo/account.ts";
import * as mig from "../repo/migration.ts";

export interface MigrationDeps {
  pool: Pool;
  config: Config;
  logger: Logger;
}

/** 迁移包里可以有的东西（客户端自报，服务端只记，不解读）。 */
export const MIGRATION_ITEMS = [
  "memories",
  "chat",
  "diary",
  "observations",
  "persona",
  "permissions",
  "hints",
] as const;

export function createMigrationHandlers(
  deps: MigrationDeps,
): Map<string, Handler> {
  const { pool, config, logger } = deps;

  async function me(ctx: RouteContext): Promise<acct.DeviceRow> {
    const claims = ctx.claims;
    if (!claims) throw unauthorized();
    const dev = await acct.findDeviceById(pool, claims.did);
    if (!dev) throw notFound("这个设备不在了，请重新登录");
    return dev;
  }

  /** 只有 owner 能碰这个包。**不泄露存不存在。** */
  async function ownPackage(
    ctx: RouteContext,
  ): Promise<{ pkg: mig.MigrationRow; dev: acct.DeviceRow }> {
    const dev = await me(ctx);
    const id = String(ctx.params["id"] ?? "").trim();
    if (!id) throw protocol("缺少 id");
    const pkg = await mig.findMigrationPackage(pool, id);
    // 不存在 / 不是我的 -> 同一句话
    if (!pkg || pkg.owner_account_id !== dev.account_id) {
      throw notFound("没有这个迁移包");
    }
    return { pkg, dev };
  }

  // ------------------------------------------------------------ 上传

  const upload: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const body = ctx.body as {
      items?: string[];
      salt?: string;
      nonce?: string;
      size_bytes?: number;
      content_base64?: string;
    };

    const items = Array.isArray(body.items) ? body.items.map(String) : [];
    const salt = String(body.salt ?? "");
    const nonce = String(body.nonce ?? "");
    const sizeBytes = Number(body.size_bytes ?? 0);
    const b64 = String(body.content_base64 ?? "");

    if (!salt) throw protocol("缺少 salt");
    if (!nonce) throw protocol("缺少 nonce");
    if (!b64) throw protocol("缺少 content_base64");
    if (!Number.isFinite(sizeBytes) || sizeBytes <= 0) {
      throw protocol("size_bytes 不合法");
    }
    if (sizeBytes > config.migrationMaxBytes) {
      throw protocol(
        `迁移包太大了（${sizeBytes} 字节，上限 ${config.migrationMaxBytes}）`,
      );
    }

    // base64 合法性 + 实际长度
    const content = Buffer.from(b64, "base64");
    // Node 的 base64 解码**很宽松**：非法字符会被丢掉而不是报错。
    // 所以要拿「重新编码后的长度」跟原串比，对不上就是有非法字符。
    if (content.toString("base64").replace(/=+$/, "") !== b64.replace(/=+$/, "")) {
      throw protocol("content_base64 不是合法的 base64");
    }
    if (content.byteLength !== sizeBytes) {
      throw protocol(
        `size_bytes 对不上（声明 ${sizeBytes}，实际 ${content.byteLength}）`,
      );
    }

    // 内容哈希：去重 + 「内容没被篡改」的旁证
    const contentHash = createHash("sha256").update(content).digest("hex");

    const pkg = await mig.insertMigrationPackage(
      pool,
      dev.account_id,
      dev.id,
      salt,
      nonce,
      items,
      content,
      contentHash,
      config.migrationTtlSec,
    );

    logger.info("migration.uploaded", {
      account_id: dev.account_id,
      package_id: pkg.id,
      bytes: content.byteLength,
      items: items.length,
    });
    return {
      package_id: pkg.id,
      expires_at: toIso(pkg.expires_at),
    };
  };

  // ------------------------------------------------------------ 信息

  const info: Handler = async (ctx: RouteContext) => {
    const { pkg } = await ownPackage(ctx);
    const out: Record<string, unknown> = {
      id: pkg.id,
      items: pkg.items,
      size_bytes: pkg.size_bytes,
      expires_at: toIso(pkg.expires_at),
    };
    const created = toIso(pkg.created_at);
    if (created) out["created_at"] = created;
    return out;
  };

  // ------------------------------------------------------------ 下载

  const download: Handler = async (ctx: RouteContext) => {
    const { pkg } = await ownPackage(ctx);
    await mig.markMigrationDownloaded(pool, pkg.id);
    logger.info("migration.downloaded", {
      account_id: pkg.owner_account_id,
      package_id: pkg.id,
    });
    return {
      salt: pkg.salt,
      nonce: pkg.nonce,
      items: pkg.items,
      content_base64: pkg.content.toString("base64"),
    };
  };

  // ------------------------------------------------------------ 删掉

  const remove: Handler = async (ctx: RouteContext) => {
    const { pkg } = await ownPackage(ctx);
    await mig.deleteMigrationPackage(pool, pkg.id);
    logger.info("migration.deleted", {
      account_id: pkg.owner_account_id,
      package_id: pkg.id,
    });
    return { ok: true };
  };

  return new Map<string, Handler>([
    ["POST /v1/migration/upload", upload],
    ["GET /v1/migration/{id}", info],
    ["GET /v1/migration/{id}/download", download],
    ["DELETE /v1/migration/{id}", remove],
  ]);
}
