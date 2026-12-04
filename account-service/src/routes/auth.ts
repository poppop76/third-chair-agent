// -*- coding: utf-8 -*-
// 认证组：注册 / 登录 / 刷新 / 注销 / 我 / 改资料。
//
// 这一组是**登录页的阻塞项**，所以先做它。
//
// 三条贯穿全组的规矩：
//   1. 口令只存哈希，明文只在这一刻出现在内存里；
//   2. refresh 令牌只存哈希，**每次刷新都轮换**；
//   3. 任何「用户不存在」和「密码不对」都回**同一句话**。

import { randomBytes } from "node:crypto";
import type { Pool } from "mysql2/promise";
import type { Config } from "../config.ts";
import type { Logger } from "../log.ts";
import type { ServiceKeys } from "../keys.ts";
import { ID, newId } from "../ids.ts";
import {
  hashPassword,
  verifyPassword,
  hashRefreshToken,
} from "../password.ts";
import { newRefreshToken, signAccessToken, type AccessClaims } from "../jwt.ts";
import {
  conflict,
  expired,
  internal,
  notFound,
  protocol,
  unauthorized,
} from "../errors.ts";
import { tx, toIso } from "../db.ts";
import type { Handler, RouteContext } from "../router.ts";
import * as repo from "../repo/account.ts";

export interface AuthDeps {
  pool: Pool;
  config: Config;
  keys: ServiceKeys;
  logger: Logger;
}

interface RegisterBody {
  phone: string;
  password: string;
  member_id: string;
  platform: string;
  push_token?: string;
}

/**
 * 手机号规范化：**只留数字**。
 *
 * 为什么把 + 和横线都去掉：
 *     同一个号码写成 `138-0013-8000` 和 `13800138000` 应该是**同一个账号**，
 *     不然用户注册一次就再也登不上（因为库里存的是带横线的那个）。
 *     去掉非数字之后，两个写法归一。
 */
export function normalizePhone(raw: string): string | null {
  const s = String(raw ?? "").replace(/[^0-9]/g, "");
  if (s.length < 6 || s.length > 20) return null;
  return s;
}

function viewAccount(row: repo.AccountRow): Record<string, unknown> {
  return {
    id: row.id,
    phone: row.phone,
    created_at: toIso(row.created_at),
  };
}

function viewDevice(row: repo.DeviceRow): Record<string, unknown> {
  const out: Record<string, unknown> = {
    id: row.id,
    member_id: row.member_id,
    platform: row.platform,
    created_at: toIso(row.created_at),
    last_seen_at: toIso(row.last_seen_at),
  };
  // display_name 可以是 null —— 契约里它是 string，
  //   塞个 null 过去会没过契约校验，所以没名字就**不带这个键**。
  if (row.display_name !== null && row.display_name !== undefined) {
    out["display_name"] = row.display_name;
  }
  return out;
}

export function createAuthHandlers(deps: AuthDeps): Map<string, Handler> {
  const { pool, config, keys, logger } = deps;

  /** 签一对令牌。refresh 明文只在这里出现一次。 */
  function issueTokens(accountId: string, deviceId: string, sessionId: string) {
    const refresh = newRefreshToken();
    const now = Math.floor(Date.now() / 1000);
    const claims: AccessClaims = {
      sub: accountId,
      did: deviceId,
      sid: sessionId,
      iat: now,
      exp: now + config.accessTtlSec,
      jti: randomBytes(8).toString("hex"),
    };
    return {
      access_token: signAccessToken(claims, keys.jwt),
      refresh_token: refresh,
      refresh_hash: hashRefreshToken(refresh, keys.refreshPepper),
      expires_in: config.accessTtlSec,
      claims,
    };
  }

  const register: Handler = async (ctx: RouteContext) => {
    const b = ctx.body as RegisterBody;
    const phone = normalizePhone(b.phone);
    if (!phone) throw protocol("手机号格式不对");
    if (typeof b.password !== "string" || b.password.length < 8) {
      throw protocol("密码至少 8 位");
    }

    const existing = await repo.findAccountByPhone(pool, phone);
    if (existing) throw conflict("这个手机号已经注册过了");

    const memberId = b.member_id;
    const taken = await repo.findDeviceByMemberId(pool, memberId);
    if (taken) {
      // member_id 是「账号 × 安装」一个（见契约 MemberId 的说明）：
      //   同一个安装换账号时，客户端要给它一个新的 member_id。
      throw conflict("这个设备标识已经绑到别的账号了");
    }

    const passwordHash = await hashPassword(b.password, config.scrypt);
    const accountId = newId(ID.account);
    const deviceId = newId(ID.device);
    const sessionId = newId(ID.session);
    const refresh = newRefreshToken();
    const refreshHash = hashRefreshToken(refresh, keys.refreshPepper);
    const now = Math.floor(Date.now() / 1000);
    const claims: AccessClaims = {
      sub: accountId,
      did: deviceId,
      sid: sessionId,
      iat: now,
      exp: now + config.accessTtlSec,
      jti: randomBytes(8).toString("hex"),
    };

    try {
      await tx(pool, async (conn) => {
        await repo.insertAccount(conn, accountId, phone, passwordHash);
        await repo.insertDevice(
          conn,
          deviceId,
          accountId,
          memberId,
          b.platform,
          b.push_token ?? null,
        );
        await repo.insertSession(
          conn,
          sessionId,
          accountId,
          deviceId,
          refreshHash,
          config.refreshTtlSec,
        );
      });
    } catch (err) {
      // 唯一键冲突 = 有人同时注册了同一个号码。
      if (isDuplicate(err)) throw conflict("这个手机号已经注册过了");
      throw err;
    }

    const account = await repo.findAccountById(pool, accountId);
    const device = await repo.findDeviceByMemberId(pool, memberId);
    if (!account || !device) throw internal("注册完读不回来");

    logger.info("auth.registered", { account_id: accountId, device_id: deviceId });
    return {
      access_token: signAccessToken(claims, keys.jwt),
      refresh_token: refresh,
      expires_in: config.accessTtlSec,
      account: viewAccount(account),
      device: viewDevice(device),
    };
  };

  const login: Handler = async (ctx: RouteContext) => {
    const b = ctx.body as RegisterBody;
    const phone = normalizePhone(b.phone);
    if (!phone) throw protocol("手机号格式不对");

    const account = await repo.findAccountByPhone(pool, phone);
    if (!account) {
      // 跟「密码不对」回**同一句**——不然就成了「查手机号在不在」的工具。
      throw unauthorized("手机号或密码不对");
    }
    if (account.status !== "active") {
      throw unauthorized("账号已被停用");
    }
    if (account.is_locked) {
      // 这里跟上面那句**不一样**，是个取舍：
      //   说清楚「锁了，等会儿再试」，对正常用户友好得多；
      //   代价是能看出「这个号存在」。
      //   这个产品里手机号是伴侣之间互相知道的，枚举价值低 —— 留友好。
      throw unauthorized("尝试次数过多，请稍后再试");
    }

    const ok = await verifyPassword(b.password, account.password_hash);
    if (!ok) {
      await repo.markLoginFailure(
        pool,
        account.id,
        config.maxFailedLogins,
        config.lockMinutes,
      );
      logger.warn("auth.login_failed", { account_id: account.id });
      throw unauthorized("手机号或密码不对");
    }
    await repo.markLoginSuccess(pool, account.id);

    const memberId = b.member_id;
    const found = await repo.findDeviceByMemberId(pool, memberId);
    let device: repo.DeviceRow;
    if (found) {
      if (found.account_id !== account.id) {
        throw conflict("这个设备标识已经绑到别的账号了");
      }
      await repo.touchDevice(pool, found.id, b.platform, b.push_token ?? null);
      device = found;
    } else {
      const deviceId = newId(ID.device);
      await repo.insertDevice(
        pool,
        deviceId,
        account.id,
        memberId,
        b.platform,
        b.push_token ?? null,
      );
      device = {
        id: deviceId,
        account_id: account.id,
        member_id: memberId,
        platform: b.platform,
        display_name: null,
        push_token: b.push_token ?? null,
        created_at: toIso(new Date().toISOString()) ?? "",
        last_seen_at: toIso(new Date().toISOString()),
      };
    }

    const sessionId = newId(ID.session);
    const refresh = newRefreshToken();
    await repo.insertSession(
      pool,
      sessionId,
      account.id,
      device.id,
      hashRefreshToken(refresh, keys.refreshPepper),
      config.refreshTtlSec,
    );

    const now = Math.floor(Date.now() / 1000);
    const claims: AccessClaims = {
      sub: account.id,
      did: device.id,
      sid: sessionId,
      iat: now,
      exp: now + config.accessTtlSec,
      jti: randomBytes(8).toString("hex"),
    };

    logger.info("auth.logged_in", { account_id: account.id, device_id: device.id });
    return {
      access_token: signAccessToken(claims, keys.jwt),
      refresh_token: refresh,
      expires_in: config.accessTtlSec,
      account: viewAccount(account),
      device: viewDevice(device),
    };
  };

  const refresh: Handler = async (ctx: RouteContext) => {
    const b = ctx.body as { refresh_token: string };
    const hash = hashRefreshToken(b.refresh_token ?? "", keys.refreshPepper);

    let session = await repo.findSessionByRefreshHash(pool, hash);
    let viaGrace = false;
    if (!session) {
      // 宽限期：上一枚令牌还能用一次。
      //   典型场景是「服务已经把新令牌发出去了，响应丢在半路」。
      session = await repo.findSessionByPrevHash(pool, hash);
      viaGrace = session !== null;
    }
    if (!session) throw unauthorized("刷新令牌无效");
    if (session.revoked_at) throw unauthorized("会话已注销");
    if (session.is_valid === 0) throw expired("刷新令牌已过期");

    if (viaGrace) {
      logger.warn("auth.refresh_rotated_reused", {
        account_id: session.account_id,
      });
    }

    const newRefresh = newRefreshToken();
    await repo.rotateSession(
      pool,
      session.id,
      hashRefreshToken(newRefresh, keys.refreshPepper),
      config.refreshGraceSec,
      config.refreshTtlSec,
    );

    const now = Math.floor(Date.now() / 1000);
    const claims: AccessClaims = {
      sub: session.account_id,
      did: session.device_id,
      sid: session.id,
      iat: now,
      exp: now + config.accessTtlSec,
      jti: randomBytes(8).toString("hex"),
    };
    return {
      access_token: signAccessToken(claims, keys.jwt),
      refresh_token: newRefresh,
      expires_in: config.accessTtlSec,
    };
  };

  const logout: Handler = async (ctx: RouteContext) => {
    const b = ctx.body as { refresh_token: string };
    const hash = hashRefreshToken(b.refresh_token ?? "", keys.refreshPepper);
    const session = await repo.findSessionByRefreshHash(pool, hash);
    if (session) {
      // 吊销**这个设备的全部**会话（契约就是这么写的）。
      await repo.revokeDeviceSessions(pool, session.device_id);
      logger.info("auth.logged_out", { account_id: session.account_id });
    }
    // 幂等：令牌本来就没了，也回 ok —— 注销不该报错。
    return { ok: true };
  };

  const me: Handler = async (ctx: RouteContext) => {
    const claims = ctx.claims;
    if (!claims) throw unauthorized();
    const account = await repo.findAccountById(pool, claims.sub);
    if (!account) throw unauthorized();

    const devices = await repo.listDevices(pool, account.id);
    const binding = await repo.findCurrentBinding(pool, account.id);
    const share = await repo.getShareSettings(pool, account.id);

    let bindingView: Record<string, unknown> = { bound: false };
    if (binding) {
      const peerDevice = await repo.findDeviceByMemberId(
        pool,
        binding.peer_member_id,
      );
      const peer: Record<string, unknown> = {
        account_id: binding.peer_account_id,
        member_id: binding.peer_member_id,
      };
      if (peerDevice?.display_name) peer["name"] = peerDevice.display_name;
      bindingView = {
        bound: true,
        peer,
        relation_id: binding.relation_id,
        bound_at: toIso(binding.bound_at),
      };
    }

    return {
      account: viewAccount(account),
      devices: devices.map(viewDevice),
      binding: bindingView,
      share_settings: {
        enabled: share ? Boolean(share.enabled) : false,
        // share.fields 是 JSON 列，mysql2 已经解析好了 —— 直接用。
        fields: share ? share.fields : [],
      },
    };
  };

  const profile: Handler = async (ctx: RouteContext) => {
    const claims = ctx.claims;
    if (!claims) throw unauthorized();
    const b = ctx.body as { display_name: string };
    const name = String(b.display_name ?? "").trim();
    if (!name) throw protocol("昵称不能为空");
    if (name.length > 64) throw protocol("昵称太长了");

    const device = await repo.findDeviceById(pool, claims.did);
    if (!device) throw notFound("设备不在了");
    await repo.setDisplayName(pool, device.id, name);
    const updated = await repo.findDeviceById(pool, device.id);
    if (!updated) throw internal("改完读不回来");
    return viewDevice(updated);
  };

  return new Map<string, Handler>([
    ["POST /v1/auth/register", register],
    ["POST /v1/auth/login", login],
    ["POST /v1/auth/refresh", refresh],
    ["POST /v1/auth/logout", logout],
    ["GET /v1/me", me],
    ["PUT /v1/me/profile", profile],
  ]);
}

/** MySQL 唯一键冲突。 */
export function isDuplicate(err: unknown): boolean {
  const e = err as { code?: string } | null;
  return e?.code === "ER_DUP_ENTRY";
}
