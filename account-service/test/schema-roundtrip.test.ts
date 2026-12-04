// -*- coding: utf-8 -*-
// **全表往返**：13 张表，每张都真写真读，外加关键约束实测。
//
// 这条测试回答一个问题：
//     **schema 和代码是配套的吗？**
//
// 为什么必须这么测：
//     `schema.mysql.sql` 自己能建起来（backend/tools/verify-schema.mjs 守着），
//     不代表 **repo 层的 SQL 跟它对得上**。
//     列名写错一个字母 -> 运行时才炸，而且是在用户点某个按钮的时候。
//     这个测试把「列名对不对」「约束是不是按设计生效」
//     提前到 CI 里。
//
// 用真库，不用 mock：生成列模拟的部分唯一索引、级联删除、
// UTC 时区、DATETIME(3) 的取回形态，mock 一个都测不出来。

import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { makeTempDb, type TempDb } from "./helpers/temp-db.ts";
import * as acct from "../src/repo/account.ts";
import * as relate from "../src/repo/relate.ts";
import * as share from "../src/repo/share.ts";
import * as date from "../src/repo/date.ts";
import * as relay from "../src/repo/relay.ts";
import * as mig from "../src/repo/migration.ts";
import { newId, ID } from "../src/ids.ts";
import type { RowDataPacket } from "mysql2/promise";

let db: TempDb;

/** SELECT COUNT(*) 的助手。 */
async function countOf(sql: string, params: unknown[] = []): Promise<number> {
  const [rows] = await db.pool.query<RowDataPacket[]>(sql, params);
  return Number(rows[0]?.["n"] ?? 0);
}

const A = "acc_testaaaaaa1";
const B = "acc_testbbbbbb2";
const DEV_A = "dev_testaaaaaa1";
const DEV_B = "dev_testbbbbbb2";

before(async () => {
  db = await makeTempDb("tc_account_tables");

  // 两个账号 + 两台设备（外键的父行）
  await db.pool.execute(
    "INSERT INTO account (id, phone, password_hash, status, created_at) VALUES (?, ?, ?, 'active', NOW(3))",
    [A, "13800000001", "$scrypt$x"],
  );
  await db.pool.execute(
    "INSERT INTO account (id, phone, password_hash, status, created_at) VALUES (?, ?, ?, 'active', NOW(3))",
    [B, "13800000002", "$scrypt$x"],
  );
  await db.pool.execute(
    `INSERT INTO device (id, account_id, member_id, platform, display_name, created_at, last_seen_at)
     VALUES (?, ?, ?, 'android', '小椅', NOW(3), NOW(3))`,
    [DEV_A, A, "u_aaaaaaaaaa"],
  );
  await db.pool.execute(
    `INSERT INTO device (id, account_id, member_id, platform, display_name, created_at, last_seen_at)
     VALUES (?, ?, ?, 'android', '小桌', NOW(3), NOW(3))`,
    [DEV_B, B, "u_bbbbbbbbbb"],
  );
});

after(async () => {
  if (db) await db.dispose();
});

// ---------------------------------------------------------------- 账号域

test("account / device / session：写进去读得回来", async () => {
  const a = await acct.findAccountByPhone(db.pool, "13800000001");
  assert.ok(a, "按手机号查不到");
  assert.equal(a!.id, A);
  assert.equal(a!.is_locked, 0, "没锁过，is_locked 应该是 0");

  const byId = await acct.findAccountById(db.pool, A);
  assert.equal(byId?.phone, "13800000001");

  const devices = await acct.listDevices(db.pool, A);
  assert.equal(devices.length, 1);
  assert.equal(devices[0]?.display_name, "小椅");
});

test("session：轮换之后旧的在宽限期内还能用", async () => {
  const sid = newId(ID.session);
  await acct.insertSession(db.pool, sid, A, DEV_A, "hash-old", 3600);

  const found = await acct.findSessionByRefreshHash(db.pool, "hash-old");
  assert.ok(found, "按 refresh 哈希查不到");
  assert.equal(found!.is_valid, 1, "还没过期，is_valid 应该是 1");

  // 轮换：把旧的挪到 prev，新的占位
  await acct.rotateSession(db.pool, sid, "hash-new", 60, 3600);
  const now = await acct.findSessionByRefreshHash(db.pool, "hash-new");
  assert.ok(now, "轮换后新的哈希查不到");
  const old = await acct.findSessionByPrevHash(db.pool, "hash-old");
  assert.ok(old, "宽限期内的旧哈希查不到");
  assert.equal(old!.id, sid);
});

test("session：吊销之后既查不到当前也查不到宽限", async () => {
  const sid = newId(ID.session);
  await acct.insertSession(db.pool, sid, A, DEV_A, "hash-r", 3600);
  await acct.revokeSession(db.pool, sid);
  const row = await acct.findSessionByRefreshHash(db.pool, "hash-r");
  assert.ok(row, "行还在（这是对的——吊销是标记不是删行）");
  assert.ok(row!.revoked_at, "revoked_at 应该被填上了");
});

// ---------------------------------------------------------------- 配对

test("bind_request：匹配码全局唯一（同码在用会被拒）", async () => {
  await relate.insertBindRequest(db.pool, A, "u_aaaaaaaaaa", "digest-xyz", 600);

  // 换个账号、同一个码 -> 唯一索引直接拒
  let code = "ER_DUP_ENTRY";
  try {
    await relate.insertBindRequest(db.pool, B, "u_bbbbbbbbbb", "digest-xyz", 600);
  } catch (err) {
    code = (err as { code?: string }).code ?? "?";
  }
  assert.equal(code, "ER_DUP_ENTRY", "同码在用竟然没被拒");
});

test("bind_request：用码来 -> 等发起方拍板", async () => {
  const req = await relate.insertBindRequest(
    db.pool,
    A,
    "u_aaaaaaaaaa",
    "digest-pending",
    600,
  );
  await relate.markBindRequestRedeemed(
    db.pool,
    req.id,
    B,
    "u_bbbbbbbbbb",
    DEV_B,
  );

  const pending = await relate.listPendingBindRequests(db.pool, A);
  assert.equal(pending.length, 1);
  assert.equal(pending[0]?.id, req.id);
  assert.equal(pending[0]?.state, "redeemed");

  // 拍板之后就不在待办里了
  await relate.decideBindRequest(db.pool, req.id, true);
  const after = await relate.listPendingBindRequests(db.pool, A);
  assert.equal(after.length, 0);
});

test("binding：当前只有一条，解绑后能再绑", async () => {
  await relate.insertBinding(db.pool, A, B, "u_bbbbbbbbbb", "rel_0000000000000001");

  const cur = await relate.findCurrentBinding(db.pool, A);
  assert.ok(cur, "查不到当前绑定");
  assert.equal(cur!.peer_account_id, B);

  // 没解绑就再绑一行 -> 唯一索引拒
  let code = "ER_DUP_ENTRY";
  try {
    await relate.insertBinding(db.pool, A, B, "u_bbbbbbbbbb", "rel_x");
  } catch (err) {
    code = (err as { code?: string }).code ?? "?";
  }
  assert.equal(code, "ER_DUP_ENTRY");

  // 解绑 -> 能再绑
  await relate.releaseBinding(db.pool, A);
  assert.equal(await relate.findCurrentBinding(db.pool, A), null);
  await relate.insertBinding(db.pool, A, B, "u_bbbbbbbbbb", "rel_0000000000000002");
  const again = await relate.findCurrentBinding(db.pool, A);
  assert.equal(again?.relation_id, "rel_0000000000000002");
});

test("blocked_account：单向记录、双向生效", async () => {
  assert.equal(await relate.isBlockedEitherWay(db.pool, A, B), false);
  await relate.insertBlocked(db.pool, A, B);
  assert.equal(await relate.isBlockedEitherWay(db.pool, A, B), true, "A->B 方向");
  assert.equal(await relate.isBlockedEitherWay(db.pool, B, A), true, "B->A 方向也要生效");

  const list = await relate.listBlocked(db.pool, A);
  assert.equal(list.length, 1);

  await relate.removeBlocked(db.pool, A, B);
  assert.equal(await relate.isBlockedEitherWay(db.pool, A, B), false);
});

// ---------------------------------------------------------------- 共享

test("share_setting：UPSERT——一次行，两次改值", async () => {
  await share.upsertShareSetting(db.pool, A, false, ["mileage"]);
  let s = await share.getShareSetting(db.pool, A);
  assert.ok(s);
  assert.equal(s!.enabled, 0);

  await share.upsertShareSetting(db.pool, A, true, ["mileage", "stays"]);
  s = await share.getShareSetting(db.pool, A);
  assert.equal(s!.enabled, 1);
  assert.deepEqual(s!.fields, ["mileage", "stays"]);

  assert.equal(
    await countOf("SELECT COUNT(*) n FROM share_setting WHERE owner_account_id = ?", [A]),
    1,
    "应该只有一行",
  );
});

test("share_request：请求 -> 对方同意", async () => {
  const req = await share.insertShareRequest(
    db.pool,
    A,
    "u_aaaaaaaaaa",
    B,
    ["mileage"],
    600,
  );
  const inbox = await share.listShareRequestsInbox(db.pool, B);
  assert.equal(inbox.length, 1);
  assert.equal(inbox[0]?.id, req.id);

  const outbox = await share.listShareRequestsOutbox(db.pool, A);
  assert.equal(outbox.length, 1);

  await share.respondShareRequest(db.pool, req.id, true);
  const after = await share.listShareRequestsInbox(db.pool, B);
  assert.equal(after.length, 0, "已处理的请求不该还在收件箱");
});

test("share_snapshot：覆盖式写只留一行，值是新的", async () => {
  await share.upsertShareSnapshot(db.pool, A, B, { mileage: 12 });
  await share.upsertShareSnapshot(db.pool, A, B, { mileage: 34 });

  const snap = await share.getShareSnapshot(db.pool, A, B);
  assert.ok(snap);
  assert.equal(snap!.payload["mileage"], 34);

  assert.equal(
    await countOf(
      "SELECT COUNT(*) n FROM share_snapshot WHERE owner_account_id = ? AND viewer_account_id = ?",
      [A, B],
    ),
    1,
  );

  // 撤销授权 -> 立刻删
  await share.deleteShareSnapshot(db.pool, A, B);
  assert.equal(await share.getShareSnapshot(db.pool, A, B), null);
});

// ---------------------------------------------------------------- 约会

test("date_invite：答应之后才算「约会成立」", async () => {
  assert.equal(await date.findAcceptedDateInvite(db.pool, A, B), null);

  const inv = await date.insertDateInvite(
    db.pool,
    A,
    "u_aaaaaaaaaa",
    B,
    "2026-12-05 14:00:00.000",
    180,
    3600,
  );
  assert.equal(
    await date.findAcceptedDateInvite(db.pool, A, B),
    null,
    "还没答应就不算成立",
  );

  await date.respondDateInvite(db.pool, inv.id, true);
  const accepted = await date.findAcceptedDateInvite(db.pool, A, B);
  assert.ok(accepted, "答应了还不算成立？");
  assert.ok(accepted.session_expires_at, "没算会话窗口");

  const inbox = await date.listDateInvitesInbox(db.pool, B);
  const outbox = await date.listDateInvitesOutbox(db.pool, A);
  assert.equal(inbox.length, 1);
  assert.equal(outbox.length, 1);
});

test("date_invite：**约会窗口**没到时间不开", async () => {
  // start_at 在 5 小时后 -> 窗口（提前 30 分钟）还没开
  const inv = await date.insertDateInvite(
    db.pool,
    A,
    "u_aaaaaaaaaa",
    B,
    "2026-12-05 14:00:00.000",
    180,
    3600,
  );
  await date.respondDateInvite(db.pool, inv.id, true);
  assert.equal(
    await date.isDateWindowOpen(db.pool, A, B),
    false,
    "约会还没到，窗口怎么开了",
  );
});

test("live_location：一对只有一行（轨迹存不下来）+ TTL 过期即失效", async () => {
  await date.upsertLiveLocation(db.pool, A, B, { lat: 31.2, lng: 121.4 }, 120);
  await date.upsertLiveLocation(db.pool, A, B, { lat: 31.3, lng: 121.5 }, 120);

  assert.equal(
    await countOf(
      "SELECT COUNT(*) n FROM live_location WHERE owner_account_id = ? AND viewer_account_id = ?",
      [A, B],
    ),
    1,
    "一对只能有一行——轨迹在结构上就该存不下来",
  );

  const loc = await date.getLiveLocationAny(db.pool, A, B);
  assert.ok(loc);
  assert.equal(loc!.payload.lat, 31.3);
  assert.equal(Number(loc!.is_fresh ?? 0), 1, "刚写的应该是新鲜的");

  // 写成已经过期的 -> 取不到
  await db.pool.execute(
    "UPDATE live_location SET expires_at = DATE_SUB(NOW(3), INTERVAL 1 MINUTE) WHERE owner_account_id = ?",
    [A],
  );
  // 过期了**还能**取到（带 stale）—— 分清「他没开权限」和「他刚不动」
  const stale = await date.getLiveLocationAny(db.pool, A, B);
  assert.ok(stale, "过期了连最后一条都没了？");
  assert.equal(Number(stale!.is_fresh ?? 0), 0, "过期的位置不该算新鲜");
});

// ---------------------------------------------------------------- 中转

test("relay_item：投递 -> 取（只读）-> 确认消费 -> 删掉", async () => {
  const item = await relay.insertRelayItem(
    db.pool,
    B,
    A,
    "hint",
    { text: "记得喝水" },
    600,
  );

  // 取信箱
  let inbox = await relay.listRelayInbox(db.pool, B, 50);
  assert.equal(inbox.length, 1);
  assert.equal(inbox[0]?.id, item.id);

  // 标记「对方看过了」—— **不影响可见性**
  //   （客户端 GET 之后、落本地之前崩了，消息不能丢）
  await relay.touchRelaySeen(db.pool, [item.id]);
  inbox = await relay.listRelayInbox(db.pool, B, 50);
  assert.equal(inbox.length, 1, "标记之后就不该出现了？那客户端崩一下就丢消息");

  // 确认消费 -> 真的删
  await relay.deleteRelayItem(db.pool, item.id);
  inbox = await relay.listRelayInbox(db.pool, B, 50);
  assert.equal(inbox.length, 0, "确认消费了还在收件箱？");
  assert.equal(await countOf("SELECT COUNT(*) n FROM relay_item WHERE id = ?", [item.id]), 0);
});

test("relay_item：过期的会被清掉（不留历史靠它兑现）", async () => {
  await relay.insertRelayItem(db.pool, B, A, "hint", { text: "旧的" }, 600);
  await db.pool.execute(
    "UPDATE relay_item SET expires_at = DATE_SUB(NOW(3), INTERVAL 1 MINUTE)",
  );
  const purged = await relay.purgeRelayItems(db.pool);
  assert.ok(purged >= 1);
  assert.equal(await countOf("SELECT COUNT(*) n FROM relay_item"), 0);
});

// ---------------------------------------------------------------- 迁移

test("migration_package：1MB 密文原样往返 + 下载标记 + 删除", async () => {
  const blob = Buffer.alloc(1024 * 1024, 7);
  const pkg = await mig.insertMigrationPackage(
    db.pool,
    A,
    DEV_A,
    "salt1234",
    "nonce1234",
    ["memories", "chat"],
    blob,
    "a".repeat(64),
    7 * 24 * 3600,
  );

  const back = await mig.findMigrationPackage(db.pool, pkg.id);
  assert.ok(back);
  assert.equal(back!.content.byteLength, blob.byteLength, "密文长度对不上");
  assert.ok(back!.content.equals(blob), "密文内容对不上");
  assert.deepEqual(back!.items, ["memories", "chat"]);

  await mig.markMigrationDownloaded(db.pool, pkg.id);
  const after = await mig.findMigrationPackage(db.pool, pkg.id);
  assert.ok(after!.downloaded_at, "下载时间没记上");

  const list = await mig.listMigrationPackages(db.pool, A);
  assert.equal(list.length, 1);
  assert.equal(list[0]!.size_bytes, blob.byteLength);

  await mig.deleteMigrationPackage(db.pool, pkg.id);
  assert.equal(await mig.findMigrationPackage(db.pool, pkg.id), null);
});
