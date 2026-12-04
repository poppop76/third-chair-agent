// -*- coding: utf-8 -*-
// 共享定位组（8 个端点）。
//
// **这个组的核心是「授权」**——共享行程数据是**必须对方同意**的，
// 不是单方面开关。而且同意之后能共享**哪些项**，也是算出来的。
//
// ## 授权怎么算
//
//     实际共享的项 = 我的设置(share_setting) ∩ 对方请求的项(share_request)
//
// 三层，缺一不可：
//
//   1. **对方批准过**（share_request.state='approved'）——否则没有授权
//   2. **我的大开关开着**（share_setting.enabled）——否则我不共享
//   3. **交集非空**——我开的项里，得有对方要的
//
// **服务端裁剪，不指望客户端。**
//     客户端（或者一个被攻陷的客户端）完全可能把不该传的项传上来。
//     所以写入前服务端**再裁一遍**——只保留授权交集里的项。
//     契约那边还加了 additionalProperties:false 当第一道护栏
//     （多一个 lat/lng 字段就整条被拒）。
//
// ## 为什么「撤销授权 = 立刻删快照」
//
//     留着不给了 vs 删掉，看起来一样，但**留下的数据还在我们服务器上**。
//     既然用户撤了，那些聚合值就该从服务器上消失。

import type { Pool } from "mysql2/promise";
import type { Config } from "../config.ts";
import type { Logger } from "../log.ts";
import type { Handler, RouteContext } from "../router.ts";
import {
  AccountError,
  conflict,
  notFound,
  privacy,
  protocol,
  unauthorized,
} from "../errors.ts";
import { toIso } from "../db.ts";
import { hitRateLimit } from "../repo/ratelimit.ts";
import * as acct from "../repo/account.ts";
import * as share from "../repo/share.ts";
import * as relate from "../repo/relate.ts";
import { EVENT, KIND, notify } from "../notify.ts";

export interface ShareDeps {
  pool: Pool;
  config: Config;
  logger: Logger;
}

/** 可共享的项。跟契约的枚举保持一致。 */
export const SHARE_FIELDS = ["mileage", "stays", "schedule", "places"] as const;
export type ShareField = (typeof SHARE_FIELDS)[number];

/** 交集。 */
export function intersectFields(a: string[], b: string[]): string[] {
  const set = new Set(b);
  return a.filter((x) => set.has(x));
}

/** 并集（去重、保持顺序）。 */
export function unionFields(a: string[], b: string[]): string[] {
  const out: string[] = [];
  for (const x of [...a, ...b]) {
    if (!out.includes(x)) out.push(x);
  }
  return out;
}

/**
 * 从 payload 里**只挑出**允许的项。
 *
 * 不在白名单里的键**直接丢掉**——不是报错，是丢掉。
 * 为什么不是报错：payload 的形状是设备域算出来的，
 * 设备域多算了一项（比如临时加了 schedule）不该让整个上传失败。
 * 坐标那种东西由**契约**挡（additionalProperties:false）。
 */
export function pickFields(
  payload: Record<string, unknown>,
  allowed: string[],
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const key of allowed) {
    if (Object.prototype.hasOwnProperty.call(payload, key)) {
      out[key] = payload[key];
    }
  }
  return out;
}

/** 只留合法的项（去掉不在枚举里的）。 */
export function sanitizeFields(fields: unknown): string[] {
  if (!Array.isArray(fields)) return [];
  const out: string[] = [];
  for (const f of fields) {
    const s = String(f);
    if ((SHARE_FIELDS as readonly string[]).includes(s) && !out.includes(s)) {
      out.push(s);
    }
  }
  return out;
}

export function createShareHandlers(deps: ShareDeps): Map<string, Handler> {
  const { pool, config, logger } = deps;
  const notifyDeps = { pool, logger, ttlSec: config.relayTtlSec };

  async function me(ctx: RouteContext): Promise<acct.DeviceRow> {
    const claims = ctx.claims;
    if (!claims) throw unauthorized();
    const dev = await acct.findDeviceById(pool, claims.did);
    if (!dev) throw notFound("这个设备不在了，请重新登录");
    return dev;
  }

  /** 我的共享设置（没有就是默认：全关）。 */
  async function mySettings(accountId: string): Promise<share.ShareSettingRow | null> {
    return share.getShareSetting(pool, accountId);
  }

  /**
   * 改设置之后，把我**已经共享出去**的数据裁一遍。
   *
   * 为什么不能只改设置：
   *     撤掉「地点锚点」这一项之后，之前共享出去的那份 places
   *     要是还留着，那就等于「我说了不给，但还是给了」。
   */
  async function trimSharedSnapshots(
    ownerAccountId: string,
    myFields: string[],
  ): Promise<void> {
    const snaps = await share.listSnapshotsByOwner(pool, ownerAccountId);
    for (const s of snaps) {
      // 这份快照的授权来自「viewer 向 owner 要的项」
      const approved = await share.findApprovedShareRequest(
        pool,
        s.viewer_account_id,
        ownerAccountId,
      );
      const allowed = intersectFields(myFields, approved?.fields ?? []);
      const filtered = pickFields(s.payload, allowed);
      if (Object.keys(filtered).length === 0) {
        await share.deleteShareSnapshot(pool, ownerAccountId, s.viewer_account_id);
      } else {
        await share.upsertShareSnapshot(
          pool,
          ownerAccountId,
          s.viewer_account_id,
          filtered,
        );
      }
    }
  }

  // ------------------------------------------------------------ 设置

  const getSettings: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const s = await mySettings(dev.account_id);
    return {
      enabled: s ? Boolean(s.enabled) : false,
      fields: s ? s.fields : [],
    };
  };

  const putSettings: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const body = ctx.body as { enabled?: boolean; fields?: string[] };
    const enabled = body.enabled === true;
    const fields = sanitizeFields(body.fields);

    const cur = await mySettings(dev.account_id);
    // 没给 fields 就**保持原样**（部分更新，不是整份替换）
    const nextFields =
      body.fields === undefined ? (cur?.fields ?? []) : fields;

    await share.upsertShareSetting(pool, dev.account_id, enabled, nextFields);

    if (!enabled) {
      // **撤销授权 = 我共享出去的数据立刻删**
      const n = await share.deleteShareSnapshotsByOwner(pool, dev.account_id);
      logger.info("share.revoked", { account_id: dev.account_id, removed: n });
    } else {
      await trimSharedSnapshots(dev.account_id, nextFields);
    }

    logger.info("share.settings_changed", {
      account_id: dev.account_id,
      enabled,
      fields: nextFields,
    });
    return { enabled, fields: nextFields };
  };

  // ------------------------------------------------------------ 请求

  const request: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const body = ctx.body as { target_account_id?: string; fields?: string[] };
    const target = String(body.target_account_id ?? "").trim();
    if (!target) throw protocol("缺少 target_account_id");
    if (target === dev.account_id) throw protocol("不能向自己请求共享");

    const fields = sanitizeFields(body.fields);
    if (fields.length === 0) throw protocol("至少要请求一项");

    // 目标必须存在
    const targetAccount = await acct.findAccountById(pool, target);
    if (!targetAccount) throw notFound("找不到这个人");

    // 拉黑：任一方向拉黑，都不能发起
    if (await relate.isBlockedEitherWay(pool, dev.account_id, target)) {
      throw privacy("对方不能跟你共享");
    }

    // 幂等：同一个人对同一个对象的待处理请求不该有两条
    const pending = await share.findPendingShareRequest(
      pool,
      dev.account_id,
      target,
    );
    if (pending) return { ok: true, request_id: pending.id };

    const req = await share.insertShareRequest(
      pool,
      dev.account_id,
      dev.member_id,
      target,
      fields,
      config.shareRequestTtlSec,
    );

    await notify(notifyDeps, target, KIND.shareRequest, {
      request_id: req.id,
      fields,
      from_name: dev.display_name ?? "",
    });

    logger.info("share.requested", {
      account_id: dev.account_id,
      target_account_id: target,
      fields,
    });
    return { ok: true, request_id: req.id };
  };

  const inbox: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const list = await share.listShareRequestsInbox(pool, dev.account_id);
    return { requests: list.map(viewOf) };
  };

  const outbox: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const list = await share.listShareRequestsOutbox(pool, dev.account_id);
    return { requests: list.map(viewOf) };
  };

  // ------------------------------------------------------------ 拍板

  const respond: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const body = ctx.body as { request_id?: string; accept?: boolean };
    if (!body.request_id) throw protocol("缺少 request_id");
    if (typeof body.accept !== "boolean") throw protocol("缺少 accept");

    const req = await share.findShareRequestById(pool, body.request_id);
    // 不是被请求方 -> 说「没有」，不泄露「存在但不是你的」
    if (!req || req.target_account_id !== dev.account_id) {
      throw notFound("没有这个共享请求");
    }

    // 幂等
    if (req.state === "approved") return { ok: true, state: "approved" };
    if (req.state === "declined") return { ok: true, state: "declined" };
    if (req.state !== "pending") {
      throw conflict("这个共享请求已经处理过了");
    }

    if (!body.accept) {
      await share.respondShareRequest(pool, req.id, false);
      await notify(notifyDeps, req.requester_account_id, KIND.notice, {
        event: EVENT.shareDeclined,
        message: "对方没有同意共享行程",
      });
      return { ok: true, state: "declined" };
    }

    // 同意 = 打开我的大开关，并把**这次请求的项**并进我的可共享项。
    //
    // 为什么是「并」不是「替换」：
    //     用户自己之前开的项不能因为这次同意被关掉。
    // 为什么请求的项要并进来：
    //     用户点了「同意 TA 要的这几项」——
    //     界面上写明了对方要什么，那就是同意了这些。
    const cur = await mySettings(dev.account_id);
    const nextFields = unionFields(cur?.fields ?? [], req.fields);
    await share.upsertShareSetting(pool, dev.account_id, true, nextFields);
    await share.respondShareRequest(pool, req.id, true);

    await notify(notifyDeps, req.requester_account_id, KIND.notice, {
      event: EVENT.shareApproved,
      fields: nextFields,
    });

    logger.info("share.approved", {
      account_id: dev.account_id,
      requester_account_id: req.requester_account_id,
      fields: nextFields,
    });
    return { ok: true, state: "approved" };
  };

  // ------------------------------------------------------------ 快照

  const getSnapshot: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const peer = String(ctx.query.get("peer_account_id") ?? "").trim();
    if (!peer) throw protocol("缺少 peer_account_id");

    // 授权：**我请求过他的数据、而且他批准了**。
    //
    // 注意方向：share_request(requester=想看的人, target=数据的主人)。
    // 我要看 peer 的数据 -> 授权是「我(requester) 请求了他(target)」——
    // 所以查询是 (requester=我, target=peer)。
    // （PUT 那边的方向是反的：peer 想看我的 -> (requester=peer, target=我)。）
    // 这两处方向不同，写反了不会报错，只会一直 403。
    const approved = await share.findApprovedShareRequest(
      pool,
      dev.account_id,
      peer,
    );
    if (!approved) throw privacy("对方还没有批准共享行程");

    // 他的大开关
    const ownerSettings = await mySettings(peer);
    if (!ownerSettings?.enabled) {
      // 大开关关了 -> 他的快照应该已经被删了。保险起见也回空。
      return { payload: {} };
    }

    const snap = await share.getShareSnapshot(pool, peer, dev.account_id);
    if (!snap) return { payload: {} };

    // 再按交集裁一遍——不指望写的时候裁干净了
    const allowed = intersectFields(ownerSettings.fields, approved.fields);
    const filtered = pickFields(snap.payload, allowed);

    const out: Record<string, unknown> = { payload: filtered };
    const updated = toIso(snap.updated_at);
    if (updated) out["updated_at"] = updated;
    return out;
  };

  const putSnapshot: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const body = ctx.body as {
      peer_account_id?: string;
      payload?: Record<string, unknown>;
    };
    const peer = String(body.peer_account_id ?? "").trim();
    if (!peer) throw protocol("缺少 peer_account_id");
    const payload = body.payload ?? {};

    // 限流：一个客户端跑飞了，别把库打爆。
    // 正常频率是分钟级，这个上限宽松得离谱。
    const within = await hitRateLimit(
      pool,
      `snapshot:${dev.account_id}`,
      config.snapshotRateMax,
      config.snapshotRateWindowSec,
    );
    if (!within) {
      throw new AccountError("degraded", 429, "上传太频繁了，过一会儿再来");
    }

    // 授权一：对方批准过我的请求
    const approved = await share.findApprovedShareRequest(pool, peer, dev.account_id);
    if (!approved) throw privacy("对方还没有批准共享行程");

    // 授权二：我的大开关
    const mine = await mySettings(dev.account_id);
    if (!mine?.enabled) throw privacy("你还没开启共享行程");

    // 授权三：交集。**服务端裁剪，不指望客户端只传该传的。**
    const allowed = intersectFields(mine.fields, approved.fields);
    const filtered = pickFields(payload, allowed);

    if (Object.keys(filtered).length === 0) {
      // 交集为空 -> 没什么可共享的。
      // 把旧的那份也删掉（否则会留着上一轮的数据）。
      await share.deleteShareSnapshot(pool, dev.account_id, peer);
      return { ok: true };
    }

    await share.upsertShareSnapshot(pool, dev.account_id, peer, filtered);
    logger.info("share.snapshot_uploaded", {
      account_id: dev.account_id,
      peer_account_id: peer,
      fields: Object.keys(filtered),
    });
    return { ok: true };
  };

  /** 一个共享请求的视图。 */
  function viewOf(r: share.ShareRequestRow): Record<string, unknown> {
    const out: Record<string, unknown> = { id: r.id, state: r.state };
    const name = (r as { from_name?: string | null; to_name?: string | null })
      .from_name;
    if (name) out["from_name"] = name;
    const toName = (r as { to_name?: string | null }).to_name;
    if (toName) out["to_name"] = toName;
    out["fields"] = r.fields;
    const created = toIso(r.created_at);
    if (created) out["created_at"] = created;
    const expires = toIso(r.expires_at);
    if (expires) out["expires_at"] = expires;
    return out;
  }

  return new Map<string, Handler>([
    ["GET /v1/share/settings", getSettings],
    ["PUT /v1/share/settings", putSettings],
    ["POST /v1/share/request", request],
    ["GET /v1/share/inbox", inbox],
    ["GET /v1/share/outbox", outbox],
    ["POST /v1/share/respond", respond],
    ["GET /v1/share/snapshot", getSnapshot],
    ["PUT /v1/share/snapshot", putSnapshot],
  ]);
}
