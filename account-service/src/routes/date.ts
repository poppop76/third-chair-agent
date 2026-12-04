// -*- coding: utf-8 -*-
// 约会邀请组（3 个端点）。
//
// **约会模式的地基。** 这一组只管「约会成立没、窗口开没开」，
// 真正传位置的是后面那组（live-location）。
//
// ## 三个时间
//
//   start_at            约会**开始**时刻（发起时给的）
//   minutes             约会**持续**多久（默认 180 分钟）
//   expires_at          邀请**本身**的有效期（等对方答复，24 小时）
//
// ## 约会窗口
//
//     窗口 = [start_at 提前 30 分钟, start_at + minutes]
//
// 窗口没开 -> 共享实时位置一律拒绝。
// 为什么提前 30 分钟：约会开始前大家都在路上，
// 那时候就该能看到对方到哪了，不然这个功能没什么用。
//
// ## 三条规则
//
//   1. **只有被邀请方能拍板**（不然单方面成立，跟绑定一样）
//   2. **答复的时候约会时间已经过去了 -> 过期**，不能答应
//   3. **幂等**：同一个人对同一个对象的待处理邀请不会产生第二条

import type { Pool, RowDataPacket } from "mysql2/promise";
import type { Config } from "../config.ts";
import type { Logger } from "../log.ts";
import type { Handler, RouteContext } from "../router.ts";
import {
  conflict,
  expired,
  notFound,
  privacy,
  protocol,
  unauthorized,
} from "../errors.ts";
import { isoToMysql, toIso } from "../db.ts";
import * as acct from "../repo/account.ts";
import * as date from "../repo/date.ts";
import * as relate from "../repo/relate.ts";
import { EVENT, KIND, notify } from "../notify.ts";

export interface DateDeps {
  pool: Pool;
  config: Config;
  logger: Logger;
}

/** 约会默认时长（分钟）。 */
export const DEFAULT_MINUTES = 180;
/** 约会最长能约到多久（分钟）。24 小时。 */
export const MAX_MINUTES = 1440;
/** 最多能约到多少天之后。 */
const MAX_AHEAD_DAYS = 90;

export function createDateHandlers(deps: DateDeps): Map<string, Handler> {
  const { pool, config, logger } = deps;
  const notifyDeps = { pool, logger, ttlSec: config.relayTtlSec };

  async function me(ctx: RouteContext): Promise<acct.DeviceRow> {
    const claims = ctx.claims;
    if (!claims) throw unauthorized();
    const dev = await acct.findDeviceById(pool, claims.did);
    if (!dev) throw notFound("这个设备不在了，请重新登录");
    return dev;
  }

  // ------------------------------------------------------------ 发起

  const invite: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const body = ctx.body as {
      target_account_id?: string;
      start_at?: string;
      minutes?: number;
    };
    const target = String(body.target_account_id ?? "").trim();
    if (!target) throw protocol("缺少 target_account_id");
    if (target === dev.account_id) throw protocol("不能约自己");

    const startAt = isoToMysql(String(body.start_at ?? ""));
    if (!startAt) throw protocol("start_at 不是合法的时间");

    // 必须还在未来。
    //
    // 为什么用「数据库的 NOW」而不是「JS 的 Date.now」：
    //     两台机器的时钟可能有差，判在数据库这一侧才准。
    const [nowRows] = await pool.execute<RowDataPacket[]>(
      "SELECT DATE_FORMAT(NOW(3), '%Y-%m-%d %H:%i:%s.%f') AS now",
    );
    const nowStr = String(nowRows[0]?.["now"] ?? "");
    if (startAt <= nowStr) throw protocol("约会时间已经过去了");

    // 也不能约到太远（一年后？那是日历不是约会）
    const [aheadRows] = await pool.execute<RowDataPacket[]>(
      "SELECT TIMESTAMPDIFF(DAY, NOW(3), ?) AS d",
      [startAt],
    );
    if (Number(aheadRows[0]?.["d"] ?? 0) > MAX_AHEAD_DAYS) {
      throw protocol(`最多只能约到 ${MAX_AHEAD_DAYS} 天之后`);
    }

    const minutes = clampMinutes(body.minutes);

    // 目标必须存在
    const targetAccount = await acct.findAccountById(pool, target);
    if (!targetAccount) throw notFound("找不到这个人");

    // 拉黑：任一方向拉黑，都不能约
    if (await relate.isBlockedEitherWay(pool, dev.account_id, target)) {
      throw privacy("对方不能跟你约");
    }

    // 幂等
    const pending = await date.findPendingDateInvite(pool, dev.account_id, target);
    if (pending) return { ok: true, invite_id: pending.id };

    const row = await date.insertDateInvite(
      pool,
      dev.account_id,
      dev.member_id,
      target,
      startAt,
      minutes,
      config.dateInviteTtlSec,
    );

    await notify(notifyDeps, target, KIND.dateInvite, {
      invite_id: row.id,
      start_at: toIso(row.start_at),
      minutes,
      from_name: dev.display_name ?? "",
    });

    logger.info("date.invited", {
      account_id: dev.account_id,
      target_account_id: target,
      start_at: row.start_at,
      minutes,
    });
    return { ok: true, invite_id: row.id };
  };

  // ------------------------------------------------------------ 收 / 发

  const list: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const inbox = await date.listDateInvitesInbox(pool, dev.account_id);
    const outbox = await date.listDateInvitesOutbox(pool, dev.account_id);
    return { inbox: inbox.map(viewOf), outbox: outbox.map(viewOf) };
  };

  // ------------------------------------------------------------ 拍板

  const respond: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const body = ctx.body as { invite_id?: string; accept?: boolean };
    if (!body.invite_id) throw protocol("缺少 invite_id");
    if (typeof body.accept !== "boolean") throw protocol("缺少 accept");

    const inv = await date.findDateInviteById(pool, body.invite_id);
    // 不是被邀请方 -> 说「没有」，不泄露「存在但不是你的」
    if (!inv || inv.invitee_account_id !== dev.account_id) {
      throw notFound("没有这个约会邀请");
    }

    // 幂等
    if (inv.state === "accepted") return { ok: true, state: "accepted" };
    if (inv.state === "declined") return { ok: true, state: "declined" };
    if (inv.state === "expired") throw expired("这个约会邀请已经过期了");
    if (inv.state !== "pending") throw conflict("这个约会邀请已经处理过了");

    if (!body.accept) {
      await date.respondDateInvite(pool, inv.id, false);
      await notify(notifyDeps, inv.inviter_account_id, KIND.notice, {
        event: EVENT.dateDeclined,
        message: "对方没答应这次约会",
      });
      return { ok: true, state: "declined" };
    }

    // 答应之前先看一眼：**约会时间过去了吗**？
    // 不能答应一个已经过去的约会。
    const [nowRows] = await pool.execute<RowDataPacket[]>(
      "SELECT DATE_FORMAT(NOW(3), '%Y-%m-%d %H:%i:%s.%f') AS now",
    );
    if (inv.start_at <= String(nowRows[0]?.["now"] ?? "")) {
      await date.expireDateInvite(pool, inv.id);
      throw expired("约会时间已经过去了");
    }

    await date.respondDateInvite(pool, inv.id, true);

    await notify(notifyDeps, inv.inviter_account_id, KIND.notice, {
      event: EVENT.dateAccepted,
      start_at: toIso(inv.start_at),
      minutes: inv.minutes,
    });

    logger.info("date.accepted", {
      account_id: dev.account_id,
      inviter_account_id: inv.inviter_account_id,
      start_at: inv.start_at,
    });
    return { ok: true, state: "accepted" };
  };

  /** 一个约会邀请的视图。 */
  function viewOf(r: date.DateInviteRow): Record<string, unknown> {
    const out: Record<string, unknown> = { id: r.id, state: r.state };
    if (r.from_name) out["from_name"] = r.from_name;
    if (r.to_name) out["to_name"] = r.to_name;
    out["minutes"] = r.minutes;
    const start = toIso(r.start_at);
    if (start) out["start_at"] = start;
    const accepted = toIso(r.accepted_at);
    if (accepted) out["accepted_at"] = accepted;
    const sessionEnd = toIso(r.session_expires_at);
    if (sessionEnd) out["session_expires_at"] = sessionEnd;
    const created = toIso(r.created_at);
    if (created) out["created_at"] = created;
    const expires = toIso(r.expires_at);
    if (expires) out["expires_at"] = expires;
    return out;
  }

  return new Map<string, Handler>([
    ["POST /v1/date-invite", invite],
    ["GET /v1/date-invites", list],
    ["POST /v1/date-invite/respond", respond],
  ]);
}

/** 时长：不合法就用默认值。 */
function clampMinutes(v: unknown): number {
  const n = typeof v === "number" ? Math.floor(v) : DEFAULT_MINUTES;
  if (!Number.isFinite(n) || n <= 0) return DEFAULT_MINUTES;
  if (n < 30) return 30;
  if (n > MAX_MINUTES) return MAX_MINUTES;
  return n;
}
