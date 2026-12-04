// -*- coding: utf-8 -*-
// 配对组 + 拉黑组。
//
// **整个配对流程的规则，集中在这里**：
//
//   我：POST /v1/bind/request   -> 拿到一个匹配码（明文只此一次）
//   我把码发给 TA（微信/别的 App）
//   TA：POST /v1/bind/redeem    -> 「等待对方确认」——**单向不算匹配**
//   我：GET  /v1/bind/pending   -> 看到有人来换了（弹窗提醒）
//   我：POST /v1/bind/respond   -> 确认 -> 绑定成立
//
// 为什么最后那一步不能省：
//     单向扫码就绑定 = 任何人都能冒充 TA。
//     双向确认是整个流程里**唯一**能识破冒充的地方。
//
// 五条贯穿的规则：
//   1. **码明文只返回一次**，服务器只存摘要；
//   2. **码全用户唯一**（生成列 + 唯一索引兜底）；
//   3. **已有绑定就不能再匹配**（要先解除绑定）；
//   4. **拉黑双向生效**（任一方向拉黑，双方都不能匹配）；
//   5. **一切写操作幂等**（移动端网络重试是常态）。

import type { Pool } from "mysql2/promise";
import type { Config } from "../config.ts";
import type { Logger } from "../log.ts";
import type { Handler, RouteContext } from "../router.ts";
import {
  conflict,
  notFound,
  privacy,
  protocol,
  unauthorized,
  AccountError,
} from "../errors.ts";
import { toIso, tx } from "../db.ts";
import {
  deriveRelationId,
  inviteCodeDigest,
  inviteUri,
  newInviteCode,
  normalizeInviteCode,
} from "../invite.ts";
import { hitRateLimit } from "../repo/ratelimit.ts";
import * as acct from "../repo/account.ts";
import * as relate from "../repo/relate.ts";
import * as date from "../repo/date.ts";
import { EVENT, KIND, notify } from "../notify.ts";

export interface BindDeps {
  pool: Pool;
  config: Config;
  logger: Logger;
}

/** 我自己的设备行（含 member_id）。 */
async function myDevice(
  pool: Pool,
  ctx: RouteContext,
): Promise<acct.DeviceRow> {
  const claims = ctx.claims;
  if (!claims) throw unauthorized();
  const dev = await acct.findDeviceById(pool, claims.did);
  if (!dev) throw notFound("这个设备不在了，请重新登录");
  return dev;
}

/**
 * 对方的信息（给对方看的名字）。
 *
 * 名字从**对方的设备行**上取——
 * 那是对方自己起的昵称。
 */
async function peerView(
  pool: Pool,
  accountId: string,
  memberId: string,
): Promise<Record<string, unknown>> {
  const out: Record<string, unknown> = {
    account_id: accountId,
    member_id: memberId,
  };
  const dev = await acct.findDeviceByMemberId(pool, memberId);
  if (dev?.display_name) out["name"] = dev.display_name;
  return out;
}

export function createBindHandlers(deps: BindDeps): Map<string, Handler> {
  const { pool, config, logger } = deps;
  const notifyDeps = {
    pool,
    logger,
    ttlSec: config.relayTtlSec,
  };

  // ------------------------------------------------------------ 签发匹配码

  const request: Handler = async (ctx: RouteContext) => {
    const dev = await myDevice(pool, ctx);

    // 已有绑定 -> 不能匹配别人（用户定的规则）
    const cur = await relate.findCurrentBinding(pool, dev.account_id);
    if (cur) {
      throw conflict("你已经有匹配对象了，要匹配别人得先解除绑定");
    }

    // 轮换：作废我之前签发的、还没人用的码。
    // **不动 redeemed 的**——有人在等我确认，不能把人家的请求丢了。
    await relate.expireIssuedBindRequests(pool, dev.account_id);

    const code = newInviteCode();
    const row = await relate.insertBindRequest(
      pool,
      dev.account_id,
      dev.member_id,
      inviteCodeDigest(code),
      config.inviteTtlSec,
    );

    logger.info("bind.code_issued", { account_id: dev.account_id });
    return {
      code,
      uri: inviteUri(code),
      expires_at: toIso(row.expires_at),
    };
  };

  // ------------------------------------------------------------ 用码来换

  const redeem: Handler = async (ctx: RouteContext) => {
    const dev = await myDevice(pool, ctx);
    const body = ctx.body as { code?: string };
    const code = normalizeInviteCode(body.code ?? "");
    if (!code) throw protocol("缺少匹配码");

    // 限流：**按账号**。
    //
    // 为什么不是按码：码空间 31^8 ≈ 8.5e11，猜不中；
    // 但攻击者可以拿**一个账号**去批量试别人的匹配码。
    // 所以要挡的是「一个账号短时间内试很多码」。
    const within = await hitRateLimit(
      pool,
      `redeem:${dev.account_id}`,
      config.redeemRateMax,
      config.redeemRateWindowSec,
    );
    if (!within) {
      throw new AccountError("degraded", 429, "试得太频繁了，过一会儿再来");
    }

    // 我已经有绑定 -> 不能匹配
    const cur = await relate.findCurrentBinding(pool, dev.account_id);
    if (cur) throw conflict("你已经有匹配对象了");

    const digest = inviteCodeDigest(code);
    const req = await relate.findRedeemableBindRequestByDigest(pool, digest);

    if (!req) {
      // 幂等：也许是我**已经**用这个码换过了（网络重试）。
      const mine = await relate.findRedeemedByDigestAndRedeemer(
        pool,
        digest,
        dev.account_id,
      );
      if (mine) {
        return { ok: true, status: "pending", message: "等待对方确认" };
      }
      // **不区分「不存在 / 已过期 / 已被用掉」**——
      // 分辨了就成了「哪些码存在」这个枚举器。
      throw notFound("匹配码不对或已失效");
    }

    // 不能用自己的码
    if (req.issuer_account_id === dev.account_id) {
      throw conflict("不能用自己的匹配码");
    }

    // 拉黑：任一方向拉黑，双方都不能匹配
    if (
      await relate.isBlockedEitherWay(
        pool,
        dev.account_id,
        req.issuer_account_id,
      )
    ) {
      throw privacy("对方不能跟你匹配");
    }

    await relate.markBindRequestRedeemed(
      pool,
      req.id,
      dev.account_id,
      dev.member_id,
      dev.id,
      dev.display_name,
    );

    // 通知发起方：有人来换了。
    // **带上对方的名字**——发起方要靠这个认出「是不是 TA」。
    await notify(notifyDeps, req.issuer_account_id, KIND.matchRequest, {
      request_id: req.id,
      peer_name: dev.display_name ?? "",
    });

    logger.info("bind.redeemed", {
      account_id: dev.account_id,
      issuer_account_id: req.issuer_account_id,
    });
    return { ok: true, status: "pending", message: "等待对方确认" };
  };

  // ------------------------------------------------------------ 待我确认的

  const pending: Handler = async (ctx: RouteContext) => {
    const dev = await myDevice(pool, ctx);
    const list = await relate.listPendingBindRequests(pool, dev.account_id);
    return {
      requests: list.map((r) => {
        const view: Record<string, unknown> = {
          id: r.id,
          state: r.state,
        };
        if (r.peer_name) view["peer_name"] = r.peer_name;
        // 「什么时候来的」比「什么时候签发的码」有用 ——
        //   发起方看到的是「3 分钟前有人来换」，不是「我 2 小时前签发的码」。
        const created = toIso(r.redeemed_at ?? r.issued_at);
        if (created) view["created_at"] = created;
        const expires = toIso(r.expires_at);
        if (expires) view["expires_at"] = expires;
        return view;
      }),
    };
  };

  // ------------------------------------------------------------ 确认 / 拒绝

  const respond: Handler = async (ctx: RouteContext) => {
    const dev = await myDevice(pool, ctx);
    const body = ctx.body as { request_id?: string; accept?: boolean };
    if (!body.request_id) throw protocol("缺少 request_id");
    if (typeof body.accept !== "boolean") throw protocol("缺少 accept");

    const req = await relate.findBindRequestById(pool, body.request_id);
    // **不是我的请求 -> 说「没有」**，不泄露「存在但不是你的」
    if (!req || req.issuer_account_id !== dev.account_id) {
      throw notFound("没有这个匹配请求");
    }

    // 幂等：已经拍过板的，直接返回原结果
    if (req.state === "accepted") {
      const peer = await peerView(
        pool,
        req.redeemer_account_id ?? "",
        req.redeemer_member_id ?? "",
      );
      const relationId = deriveRelationId(
        dev.member_id,
        req.redeemer_member_id ?? "",
      );
      return { ok: true, relation_id: relationId, peer, message: "已经绑定了" };
    }
    if (req.state === "declined") {
      return { ok: true, message: "这个请求已经拒绝过了" };
    }
    if (req.state === "expired") {
      throw new AccountError("expired", 410, "这个匹配请求已经过期了");
    }
    if (req.state === "issued") {
      throw conflict("还没有人来用这个匹配码");
    }
    if (!req.redeemer_account_id || !req.redeemer_member_id) {
      throw notFound("这个匹配请求不完整");
    }

    if (!body.accept) {
      await relate.decideBindRequest(pool, req.id, false);
      await notify(notifyDeps, req.redeemer_account_id, KIND.notice, {
        event: EVENT.bindDeclined,
        message: "对方拒绝了这次匹配",
      });
      return { ok: true, message: "已拒绝" };
    }

    // 接受前的三道检查。
    // **都要在这里查**——从 redeem 到 respond 之间，对方可能已经跟别人绑上了。
    if (await relate.findCurrentBinding(pool, dev.account_id)) {
      throw conflict("你已经有匹配对象了");
    }
    if (await relate.findCurrentBinding(pool, req.redeemer_account_id)) {
      throw conflict("对方已经有匹配对象了");
    }
    if (
      await relate.isBlockedEitherWay(
        pool,
        dev.account_id,
        req.redeemer_account_id,
      )
    ) {
      throw privacy("对方不能跟你匹配");
    }

    // 关系 id：**双方各自派生**，这里存一份好查。
    const relationId = deriveRelationId(dev.member_id, req.redeemer_member_id);

    // 两行绑定 + 拍板，**必须在一个事务里**。
    // 只插一行 = 单边绑定，比没有更糟。
    await tx(pool, async (conn) => {
      await relate.insertBinding(
        conn,
        dev.account_id,
        req.redeemer_account_id!,
        req.redeemer_member_id!,
        relationId,
      );
      await relate.insertBinding(
        conn,
        req.redeemer_account_id!,
        dev.account_id,
        dev.member_id,
        relationId,
      );
      await relate.decideBindRequest(conn, req.id, true);
    });

    await notify(notifyDeps, req.redeemer_account_id, KIND.notice, {
      event: EVENT.bindAccepted,
      relation_id: relationId,
      peer_name: dev.display_name ?? "",
    });

    logger.info("bind.accepted", {
      account_id: dev.account_id,
      peer_account_id: req.redeemer_account_id,
      relation_id: relationId,
    });
    return {
      ok: true,
      relation_id: relationId,
      peer: await peerView(pool, req.redeemer_account_id, req.redeemer_member_id),
      message: "绑定成功",
    };
  };

  // ------------------------------------------------------------ 当前绑定

  const current: Handler = async (ctx: RouteContext) => {
    const dev = await myDevice(pool, ctx);
    const cur = await relate.findCurrentBinding(pool, dev.account_id);
    if (!cur) return { bound: false };
    return {
      bound: true,
      peer: await peerView(pool, cur.peer_account_id, cur.peer_member_id),
      relation_id: cur.relation_id,
      bound_at: toIso(cur.bound_at),
    };
  };

  // ------------------------------------------------------------ 解除绑定

  const unbind: Handler = async (ctx: RouteContext) => {
    const dev = await myDevice(pool, ctx);
    const cur = await relate.findCurrentBinding(pool, dev.account_id);
    // 幂等：本来就没绑，也回 ok
    if (!cur) return { ok: true };

    // 双方都解。绑定是两行，只解一边 = 单边状态。
    await tx(pool, async (conn) => {
      await relate.releaseBinding(conn, dev.account_id);
      await relate.releaseBinding(conn, cur.peer_account_id);
    });

    await notify(notifyDeps, cur.peer_account_id, KIND.notice, {
      event: EVENT.unbind,
      message: "对方解除了你们的绑定",
    });

    logger.info("bind.unbound", {
      account_id: dev.account_id,
      peer_account_id: cur.peer_account_id,
    });
    return { ok: true };
  };

  // ------------------------------------------------------------ 拉黑

  const block: Handler = async (ctx: RouteContext) => {
    const dev = await myDevice(pool, ctx);
    const body = ctx.body as { peer_account_id?: string };
    const peerId = String(body.peer_account_id ?? "").trim();
    if (!peerId) throw protocol("缺少 peer_account_id");
    if (peerId === dev.account_id) throw protocol("不能拉黑自己");

    // 拉黑（幂等）
    await relate.insertBlocked(pool, dev.account_id, peerId);

    // 拉黑 = 解绑 + 名单。所以顺带把绑定解掉（双向）。
    const cur = await relate.findCurrentBinding(pool, dev.account_id);
    if (cur) {
      await tx(pool, async (conn) => {
        await relate.releaseBinding(conn, dev.account_id);
        await relate.releaseBinding(conn, cur.peer_account_id);
      });
    }

    // 作废「那人发来的、还在等我确认」的请求——
    // 拉黑了就不能再匹配上。
    await relate.declinePendingBindRequests(pool, dev.account_id, peerId);

    // 作废**已经成立的约会**——
    // 关系都断了，约会还开着的话实时位置就还能传，
    // 那就等于「拉黑了还能看他在哪」，很别扭。
    await date.declineAcceptedDateInvites(pool, dev.account_id, peerId);

    await notify(notifyDeps, peerId, KIND.notice, {
      event: EVENT.unbind,
      message: "对方解除了你们的绑定",
    });

    logger.info("bind.blocked", { account_id: dev.account_id, peer_account_id: peerId });
    return { ok: true };
  };

  const unblock: Handler = async (ctx: RouteContext) => {
    const dev = await myDevice(pool, ctx);
    const body = ctx.body as { peer_account_id?: string };
    const peerId = String(body.peer_account_id ?? "").trim();
    if (!peerId) throw protocol("缺少 peer_account_id");
    // 幂等：本来就没拉黑，也回 ok
    await relate.removeBlocked(pool, dev.account_id, peerId);
    return { ok: true };
  };

  const blockedList: Handler = async (ctx: RouteContext) => {
    const dev = await myDevice(pool, ctx);
    const list = await relate.listBlocked(pool, dev.account_id);
    return {
      blocked: list.map((b) => {
        const view: Record<string, unknown> = {
          account_id: b.blocked_account_id,
        };
        if (b.display_name) view["name"] = b.display_name;
        const created = toIso(b.created_at);
        if (created) view["created_at"] = created;
        return view;
      }),
    };
  };

  return new Map<string, Handler>([
    ["POST /v1/bind/request", request],
    ["POST /v1/bind/redeem", redeem],
    ["GET /v1/bind/pending", pending],
    ["POST /v1/bind/respond", respond],
    ["GET /v1/bind", current],
    ["DELETE /v1/bind", unbind],
    ["POST /v1/bind/block", block],
    ["DELETE /v1/bind/block", unblock],
    ["GET /v1/bind/block", blockedList],
  ]);
}
