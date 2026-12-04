// -*- coding: utf-8 -*-
// 约会实时位置（2 个端点）。
//
// **这是整个账号域最敏感的数据** —— 原始坐标。
// 它能上服务器，只因为四件事同时成立：
//
//   1. **双向授权**：必须存在**开着的约会窗口**
//   2. **只对一个人**：只写给那一对
//   3. **只留最新一份**：主键 (owner, viewer) -> 一对永远只有一行
//   4. **短 TTL**：分钟级，过期即失效
//
// ## 为什么还额外做「降精度」
//
//     这是**服务端**做的，不指望客户端。
//     原始坐标上云，别人拿到就能精确定位到「XX 路 23 号 3 单元」。
//     降到 ~100 米之后，对方看到的是「他在公司附近」——
//     约会场景完全够用（知道对方到哪了），但**不能精确定位**。
//
//     顺便把 accuracy 也抬上去：报 5 米但实际只给 100 米，是误导。
//
// ## 轨迹为什么存不下来
//
//     主键是 (owner, viewer)。想存轨迹就得「一个 owner 多个时间点」，
//     主键直接不允许 —— **结构上的保证**，不是靠自觉。

import type { Pool } from "mysql2/promise";
import type { Config } from "../config.ts";
import type { Logger } from "../log.ts";
import type { Handler, RouteContext } from "../router.ts";
import {
  AccountError,
  notFound,
  privacy,
  protocol,
  unauthorized,
} from "../errors.ts";
import { toIso } from "../db.ts";
import { hitRateLimit } from "../repo/ratelimit.ts";
import * as acct from "../repo/account.ts";
import * as date from "../repo/date.ts";

export interface LiveDeps {
  pool: Pool;
  config: Config;
  logger: Logger;
}

/**
 * 坐标降精度：保留几位小数。
 *
 * 3 位小数约等于 100 米。够用（知道对方在哪个街区），
 * 但不能精确定位到门牌号。
 */
export function quantize(v: number, digits: number): number {
  const f = 10 ** digits;
  return Math.round(v * f) / f;
}

export function createLiveHandlers(deps: LiveDeps): Map<string, Handler> {
  const { pool, config, logger } = deps;

  async function me(ctx: RouteContext): Promise<acct.DeviceRow> {
    const claims = ctx.claims;
    if (!claims) throw unauthorized();
    const dev = await acct.findDeviceById(pool, claims.did);
    if (!dev) throw notFound("这个设备不在了，请重新登录");
    return dev;
  }

  /**
   * 约会窗口开着吗？
   *
   * **这是这个端点唯一的、也是最重要的一道门。**
   * 没有它，实时位置就退化成了「随时能看的追踪器」。
   */
  async function requireDateWindow(
    me_: string,
    peer: string,
  ): Promise<void> {
    if (!(await date.isDateWindowOpen(pool, me_, peer))) {
      throw privacy("现在不在约会时间里");
    }
  }

  // ------------------------------------------------------------ 取

  const get: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const peer = String(ctx.query.get("peer_account_id") ?? "").trim();
    if (!peer) throw protocol("缺少 peer_account_id");
    if (peer === dev.account_id) throw protocol("不能看自己的位置");

    await requireDateWindow(dev.account_id, peer);

    // 对方是谁
    //
    // 名字取「对方**最新**那台设备的昵称」——跟收件箱/发件箱列表一致。
    // （date_invite 里没存被邀请方的 member_id，所以不去那儿找。）
    const peerDevice = await acct.findLatestDeviceByAccount(pool, peer);
    const peerInfo: Record<string, unknown> = { account_id: peer };
    if (peerDevice?.display_name) peerInfo["name"] = peerDevice.display_name;

    // 我是 viewer，对方是 owner。
    //
    // **过期的位置也取得到**（带 stale）——
    // 「没有位置」这句话对用户太没信息量：
    // TA 可能是没开定位权限、也可能是手机没动。
    // 给了最后一条（哪怕陈旧）+ stale 标志，UI 才能说清区别。
    const loc = await date.getLiveLocationAny(pool, peer, dev.account_id);
    if (!loc) {
      // 对方**从来没传过**位置 -> 「还没开始共享」
      return { peer: peerInfo };
    }

    const fresh = Number(loc.is_fresh ?? 0) === 1;
    const out: Record<string, unknown> = {
      peer: peerInfo,
      position: loc.payload,
      stale: !fresh,
    };
    const expires = toIso(loc.expires_at);
    if (expires) out["expires_at"] = expires;
    return out;
  };

  // ------------------------------------------------------------ 传

  const put: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const body = ctx.body as {
      peer_account_id?: string;
      position?: { lat?: number; lng?: number; accuracy?: number; at?: string };
    };
    const peer = String(body.peer_account_id ?? "").trim();
    if (!peer) throw protocol("缺少 peer_account_id");
    if (peer === dev.account_id) throw protocol("不能给自己传位置");

    const p = body.position ?? {};
    const lat = Number(p.lat);
    const lng = Number(p.lng);
    if (!Number.isFinite(lat) || !Number.isFinite(lng)) {
      throw protocol("position 不合法");
    }
    if (lat < -90 || lat > 90 || lng < -180 || lng > 180) {
      throw protocol("坐标超出范围");
    }

    // 限流：正常是 30 秒一次，这个上限宽松得离谱。
    const within = await hitRateLimit(
      pool,
      `live:${dev.account_id}`,
      config.liveLocationRateMax,
      config.liveLocationRateWindowSec,
    );
    if (!within) {
      throw new AccountError("degraded", 429, "传得太频繁了，过一会儿再来");
    }

    // 约会窗口
    await requireDateWindow(dev.account_id, peer);

    // **降精度**（服务端做）
    const digits = config.liveLocationPrecision;
    const accuracy = Math.max(
      Math.round(Number(p.accuracy ?? 0) || 0),
      10 ** -digits * 111000,
    );

    const position = {
      lat: quantize(lat, digits),
      lng: quantize(lng, digits),
      accuracy,
      at: String(p.at ?? ""),
    };

    // 我是 owner，对方是 viewer
    const row = await date.upsertLiveLocation(
      pool,
      dev.account_id,
      peer,
      position,
      config.liveLocationTtlSec,
    );

    logger.info("live.uploaded", {
      account_id: dev.account_id,
      peer_account_id: peer,
      expires_at: row.expires_at,
    });
    const expires = toIso(row.expires_at);
    return expires
      ? { ok: true, expires_at: expires }
      : { ok: true };
  };

  return new Map<string, Handler>([
    ["GET /v1/live-location", get],
    ["PUT /v1/live-location", put],
  ]);
}
