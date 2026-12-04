// -*- coding: utf-8 -*-
// 中转信箱组（3 个端点）。
//
// **服务器只是过手。** 提示、通知走这里，对方取走就没了，不留历史。
//
// ## 三步协议
//
//   1. App 投递        POST  /v1/relay/push
//   2. 对方拉取        GET   /v1/relay/inbox      （只读，客户端按 id 去重）
//   3. 对方确认消费    DELETE /v1/relay/{id}      （这时才真的删）
//
// ## 为什么不是「取走即删」
//
//     取走即删 = 客户端取到一半崩了，那几条**永远丢了**。
//     丢失比重复难处理（重复可以按 id 去重，丢了就真丢了）。
//     所以 GET 是只读的，删除发生在确认消费那一步；
//     「不留历史」靠**分钟级清理**兑现（过期即删）。
//
// ## 只准投给绑定对象
//
//     不然这个端点就是个「陌生人传消息」的入口。
//     提示只对伴侣有意义 —— 这条限制比别的都重要。

import type { Pool } from "mysql2/promise";
import type { Config } from "../config.ts";
import type { Logger } from "../log.ts";
import type { Handler, RouteContext } from "../router.ts";
import { conflict, notFound, privacy, protocol, unauthorized } from "../errors.ts";
import * as acct from "../repo/account.ts";
import * as relay from "../repo/relay.ts";
import * as relate from "../repo/relate.ts";

export interface RelayDeps {
  pool: Pool;
  config: Config;
  logger: Logger;
}

export function createRelayHandlers(deps: RelayDeps): Map<string, Handler> {
  const { pool, config, logger } = deps;

  async function me(ctx: RouteContext): Promise<acct.DeviceRow> {
    const claims = ctx.claims;
    if (!claims) throw unauthorized();
    const dev = await acct.findDeviceById(pool, claims.did);
    if (!dev) throw notFound("这个设备不在了，请重新登录");
    return dev;
  }

  // ------------------------------------------------------------ 投递

  const push: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const body = ctx.body as {
      to_account_id?: string;
      kind?: string;
      payload?: Record<string, unknown>;
    };
    const to = String(body.to_account_id ?? "").trim();
    if (!to) throw protocol("缺少 to_account_id");
    if (to === dev.account_id) throw protocol("不能往自己的信箱里投");

    const kind = String(body.kind ?? "");
    const payload = body.payload ?? {};

    // **只准投给你的绑定对象。**
    //
    // 不限制的话，这个端点就是个陌生人传消息的入口——
    // 而这个产品的信箱里装的是「AI 生成的私密提示」，那更不能。
    const binding = await relate.findCurrentBinding(pool, dev.account_id);
    if (!binding || binding.peer_account_id !== to) {
      throw privacy("只能往你的绑定对象的信箱里投递");
    }

    // 大小上限：防滥用（也防把整个记忆库塞进来）
    const size = Buffer.byteLength(JSON.stringify(payload), "utf8");
    if (size > config.relayMaxPayloadBytes) {
      throw protocol(`内容太大了（${size} 字节，上限 ${config.relayMaxPayloadBytes}）`);
    }

    const item = await relay.insertRelayItem(
      pool,
      to,
      dev.account_id,
      kind,
      payload,
      config.relayTtlSec,
    );

    logger.info("relay.pushed", {
      account_id: dev.account_id,
      to_account_id: to,
      kind,
      bytes: size,
    });
    return { delivered: true, id: item.id };
  };

  // ------------------------------------------------------------ 取信箱

  const inbox: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const list = await relay.listRelayInbox(
      pool,
      dev.account_id,
      config.relayInboxLimit,
    );

    // 记「对方看过了」——只影响撤回判断，不影响可见性。
    await relay.touchRelaySeen(
      pool,
      list.map((i) => i.id),
    );

    return {
      items: list.map((i) => ({
        id: i.id,
        kind: i.kind,
        payload: i.payload,
        created_at: i.created_at,
      })),
    };
  };

  // ------------------------------------------------------------ 确认消费 / 撤回

  const remove: Handler = async (ctx: RouteContext) => {
    const dev = await me(ctx);
    const id = String(ctx.params["id"] ?? "").trim();
    if (!id) throw protocol("缺少 id");

    const item = await relay.findRelayItemById(pool, id);
    // 不是我的 -> 说「没有」，不泄露「存在但不是你的」
    if (!item) throw notFound("没有这一件");
    if (item.to_account_id !== dev.account_id) {
      // 发送方可以撤回自己投的
      if (item.from_account_id !== dev.account_id) {
        throw notFound("没有这一件");
      }
      // 对方**已经看过了** -> 撤不回（给出去的东西要不回来）
      if (item.delivered_at) {
        throw conflict("对方已经取走了，撤不回");
      }
      await relay.deleteRelayItem(pool, id);
      logger.info("relay.recalled", {
        account_id: dev.account_id,
        item_id: id,
      });
      return { ok: true };
    }

    // 我是收件人 -> 确认消费，真的删掉
    await relay.deleteRelayItem(pool, id);
    logger.info("relay.consumed", { account_id: dev.account_id, item_id: id });
    return { ok: true };
  };

  return new Map<string, Handler>([
    ["POST /v1/relay/push", push],
    ["GET /v1/relay/inbox", inbox],
    ["DELETE /v1/relay/{id}", remove],
  ]);
}
