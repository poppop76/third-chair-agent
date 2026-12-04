// 第三把椅子 · MySQL schema 验证脚本
//
// 干什么：把 docs/schema.mysql.sql 灌进一个**临时库**，
// 然后实测每条约束是不是真的按设计生效。
//
// 为什么要有这个：DDL 能跑通 ≠ 约束是对的。
//   「部分唯一索引」是用**生成列模拟**的（MySQL 没有这个特性），
//   不实测根本不知道 MySQL 认不认、行为对不对。
//   拉黑的双向生效、级联删除的范围、覆盖式写入的行数 ——
//   这些都是**跑一次才知道**的东西。
//
// 跑法：
//   $env:MYSQL_PWD="<密码>"        # 密码从环境变量拿，**不写进仓库**
//   node tools/verify-schema.mjs
//
// 跑完自动 DROP 临时库 —— 不碰用户自己的库。
// （已有的 mb_migration_check_193924 / mb_monolith 一个字节都不动。）

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..", "..");
const SCHEMA_FILE = path.join(ROOT, "docs", "schema.mysql.sql");

const MYSQL_BIN =
  process.env.TC_MYSQL_BIN ||
  "C:\\Program Files\\MySQL\\MySQL Server 8.0\\bin\\mysql.exe";
const DB = process.env.TC_VERIFY_DB || "tc_schema_verify";
const PASSWORD = process.env.MYSQL_PWD || "";

if (!PASSWORD) {
  console.error("缺 MYSQL_PWD 环境变量（不要把密码写进仓库）");
  process.exit(2);
}
if (!fs.existsSync(MYSQL_BIN)) {
  console.error("找不到 mysql 客户端：" + MYSQL_BIN + "（用 TC_MYSQL_BIN 指定）");
  process.exit(2);
}

// ---------------------------------------------------------------- MySQL 调用

function mysql(args, input) {
  const r = spawnSync(
    MYSQL_BIN,
    ["-u", "root", "--default-character-set=utf8mb4", ...args],
    {
      input: input ?? "",
      encoding: "utf8",
      env: { ...process.env, MYSQL_PWD: PASSWORD },
      maxBuffer: 64 * 1024 * 1024,
    },
  );
  return {
    code: r.status,
    out: (r.stdout || "").trim(),
    err: (r.stderr || "").trim(),
  };
}

function sql(text, database) {
  return mysql(database ? [database] : [], text);
}

function errCode(stderr) {
  const m = /ERROR (\d+)/.exec(stderr || "");
  return m ? Number(m[1]) : 0;
}

function rows(text) {
  // mysql 输出：第一行是表头，后面是数据行。
  // Windows 上是 CRLF —— 不剥掉 \r 的话每个字段末尾都多个看不见的字符。
  const lines = text.split("\n").map((l) => l.replace(/\r$/, "")).filter((l) => l.length > 0);
  return lines.length <= 1 ? [] : lines.slice(1);
}

function scalar(text) {
  const r = rows(text);
  return r.length ? r[0].split("\t")[0] : "";
}

// ---------------------------------------------------------------- 断言

const results = [];
let failed = 0;

function check(name, expect, got, detail) {
  const ok = expect === got;
  if (!ok) failed++;
  results.push({ ok, name, expect, got, detail });
  console.log(
    (ok ? "  PASS  " : "  FAIL  ") + name + (ok ? "" : "  期望 " + expect + "，实得 " + got + (detail ? "  [" + detail + "]" : ""))
  );
}

function expectOk(name, text, database) {
  const r = sql(text, database);
  check(name, 0, r.code, r.code !== 0 ? r.err.split("\n")[0] : "");
  return r;
}

function expectErr(name, text, code, database) {
  const r = sql(text, database);
  const got = r.code === 0 ? 0 : errCode(r.err);
  check(name, code, got, r.code !== 0 ? r.err.split("\n")[0] : "居然成功了");
  return r;
}

// ---------------------------------------------------------------- 夹具

const FIXTURE = [
  "INSERT INTO account (id, phone, password_hash, status, created_at) VALUES",
  "  ('acc_a1','13800000001','$scrypt$n$r$p$s$hash','active', NOW(3)),",
  "  ('acc_a2','13800000002','$scrypt$n$r$p$s$hash','active', NOW(3)),",
  "  ('acc_a3','13800000003','$scrypt$n$r$p$s$hash','active', NOW(3));",
  "INSERT INTO device (id, account_id, member_id, platform, display_name, created_at) VALUES",
  "  ('dev_a1','acc_a1','u_aaaaaaaa01','android','小椅', NOW(3)),",
  "  ('dev_a2','acc_a2','u_bbbbbbbb02','android','小桌', NOW(3));",
].join("\n");

// ---------------------------------------------------------------- 主流程

console.log("临时库：" + DB);
sql("DROP DATABASE IF EXISTS " + DB + ";");
sql("CREATE DATABASE " + DB + " CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;");

const schema = fs.readFileSync(SCHEMA_FILE, "utf8");

console.log("\n[1] DDL 灌入");
const apply1 = sql(schema, DB);
check("schema.sql 首次执行成功", 0, apply1.code, apply1.err.split("\n")[0] || "");

// 幂等：再灌一遍必须不报错
console.log("\n[2] 幂等性（schema 重复执行）");
const apply2 = sql(schema, DB);
check("schema.sql 第二次执行仍然成功", 0, apply2.code, apply2.err.split("\n")[0] || "");

const tbl = sql("SHOW TABLES;", DB);
const tables = rows(tbl.out).map((l) => l.split("\t")[0]).sort();
check(
  "14 张表都建出来了",
  "account,bind_request,binding,blocked_account,date_invite,device,live_location,migration_package,rate_limit,relay_item,session,share_request,share_setting,share_snapshot",
  tables.join(",")
);

console.log("\n[3] 夹具");
check("夹具插入成功", 0, sql(FIXTURE, DB).code, "");

console.log("\n[4] account");
expectErr("手机号唯一", "INSERT INTO account (id,phone,password_hash,created_at) VALUES ('acc_x','13800000001','$s$h',NOW(3));", 1062, DB);
expectErr("status 枚举约束", "INSERT INTO account (id,phone,password_hash,status,created_at) VALUES ('acc_y','13900000001','$s$h','banned',NOW(3));", 3819, DB);
expectOk("锁定字段可写", "UPDATE account SET failed_logins=5, locked_until=NOW(3)+INTERVAL 10 MINUTE WHERE id='acc_a1';", DB);
expectOk("登录失败计数可归零", "UPDATE account SET failed_logins=0, locked_until=NULL WHERE id='acc_a1';", DB);

console.log("\n[5] device");
expectErr("外键指向不存在的账号", "INSERT INTO device (id,account_id,member_id,platform,created_at) VALUES ('dev_x','acc_nope','u_cccccccc03','android',NOW(3));", 1452, DB);
expectErr("platform 枚举约束", "INSERT INTO device (id,account_id,member_id,platform,created_at) VALUES ('dev_y','acc_a3','u_yyyyyyyy03','windows',NOW(3));", 3819, DB);
expectErr("member_id 全局唯一", "INSERT INTO device (id,account_id,member_id,platform,created_at) VALUES ('dev_z','acc_a3','u_aaaaaaaa01','android',NOW(3));", 1062, DB);

console.log("\n[6] 匹配码全局唯一（生成列模拟部分唯一索引）");
expectOk("发一个匹配码", "INSERT INTO bind_request (id,issuer_account_id,issuer_member_id,code_digest,state,issued_at,expires_at) VALUES ('bnd_1','acc_a1','u_aaaaaaaa01','digestA','issued',NOW(3),NOW(3)+INTERVAL 1 HOUR);", DB);
expectErr("别人发同一个码（还在用）被拒", "INSERT INTO bind_request (id,issuer_account_id,issuer_member_id,code_digest,state,issued_at,expires_at) VALUES ('bnd_2','acc_a2','u_bbbbbbbb02','digestA','issued',NOW(3),NOW(3)+INTERVAL 1 HOUR);", 1062, DB);
expectOk("同一个码在已结束状态可以再出现", "INSERT INTO bind_request (id,issuer_account_id,issuer_member_id,code_digest,state,issued_at,expires_at) VALUES ('bnd_3','acc_a2','u_bbbbbbbb02','digestA','accepted',NOW(3),NOW(3)+INTERVAL 1 HOUR);", DB);
expectErr("把已结束的改成 issued 就撞了", "UPDATE bind_request SET state='issued' WHERE id='bnd_3';", 1062, DB);
expectOk("另一个码当然可以发", "INSERT INTO bind_request (id,issuer_account_id,issuer_member_id,code_digest,state,issued_at,expires_at) VALUES ('bnd_4','acc_a3','u_yyyyyyyy03','digestB','issued',NOW(3),NOW(3)+INTERVAL 1 HOUR);", DB);
expectErr("state 枚举约束", "INSERT INTO bind_request (id,issuer_account_id,issuer_member_id,code_digest,state,issued_at,expires_at) VALUES ('bnd_5','acc_a3','u_yyyyyyyy03','digestC','weird',NOW(3),NOW(3)+INTERVAL 1 HOUR);", 3819, DB);

console.log("\n[7] binding");
expectErr("不能自己跟自己绑", "INSERT INTO binding (id,account_id,peer_account_id,peer_member_id,relation_id,bound_at) VALUES ('bnd_x','acc_a1','acc_a1','u_aaaaaaaa01','rel_0',NOW(3));", 3819, DB);
expectOk("正常绑定", "INSERT INTO binding (id,account_id,peer_account_id,peer_member_id,relation_id,bound_at) VALUES ('bnd_h1','acc_a1','acc_a2','u_bbbbbbbb02','rel_1',NOW(3));", DB);
expectErr("一个账号只能有一条当前绑定", "INSERT INTO binding (id,account_id,peer_account_id,peer_member_id,relation_id,bound_at) VALUES ('bnd_h2','acc_a1','acc_a3','u_yyyyyyyy03','rel_2',NOW(3));", 1062, DB);
expectOk("解除绑定（released_at 有值）", "UPDATE binding SET released_at=NOW(3) WHERE id='bnd_h1';", DB);
expectOk("解除后可以重新绑定", "INSERT INTO binding (id,account_id,peer_account_id,peer_member_id,relation_id,bound_at) VALUES ('bnd_h3','acc_a1','acc_a3','u_yyyyyyyy03','rel_3',NOW(3));", DB);
const activeCnt = scalar(sql("SELECT COUNT(*) FROM binding WHERE account_id='acc_a1' AND released_at IS NULL;", DB).out);
check("当前绑定仍然只有一条", "1", activeCnt);
const histCnt = scalar(sql("SELECT COUNT(*) FROM binding WHERE account_id='acc_a1';", DB).out);
check("历史行留着了（解绑是标记不是删行）", "2", histCnt);

console.log("\n[8] 拉黑");
expectErr("不能拉黑自己", "INSERT INTO blocked_account (account_id,blocked_account_id,created_at) VALUES ('acc_a1','acc_a1',NOW(3));", 3819, DB);
expectOk("a1 拉黑 a2", "INSERT INTO blocked_account (account_id,blocked_account_id,created_at) VALUES ('acc_a1','acc_a2',NOW(3));", DB);
expectErr("重复拉黑被拒", "INSERT INTO blocked_account (account_id,blocked_account_id,created_at) VALUES ('acc_a1','acc_a2',NOW(3));", 1062, DB);
const blk = scalar(sql("SELECT COUNT(*) FROM blocked_account WHERE (account_id='acc_a1' AND blocked_account_id='acc_a2') OR (account_id='acc_a2' AND blocked_account_id='acc_a1');", DB).out);
check("拉黑双向生效（两个方向都查到）", "1", blk);

console.log("\n[9] 共享定位");
expectErr("不能共享给自己", "INSERT INTO share_snapshot (owner_account_id,viewer_account_id,payload,updated_at) VALUES ('acc_a1','acc_a1','{}',NOW(3));", 3819, DB);
expectOk("写入共享快照", "INSERT INTO share_snapshot (owner_account_id,viewer_account_id,payload,updated_at) VALUES ('acc_a1','acc_a2',JSON_OBJECT('mileage',12),NOW(3));", DB);
expectOk("覆盖式再写一次", "INSERT INTO share_snapshot (owner_account_id,viewer_account_id,payload,updated_at) VALUES ('acc_a1','acc_a2',JSON_OBJECT('mileage',34),NOW(3)) ON DUPLICATE KEY UPDATE payload=VALUES(payload), updated_at=VALUES(updated_at);", DB);
const snapRows = scalar(sql("SELECT COUNT(*) FROM share_snapshot WHERE owner_account_id='acc_a1' AND viewer_account_id='acc_a2';", DB).out);
check("覆盖写之后仍然只有一行", "1", snapRows);
const snapVal = scalar(sql("SELECT JSON_EXTRACT(payload,'$.mileage') FROM share_snapshot WHERE owner_account_id='acc_a1' AND viewer_account_id='acc_a2';", DB).out);
check("覆盖写之后值是新的", "34", snapVal);
expectOk("共享设置默认关", "INSERT INTO share_setting (owner_account_id,enabled,fields,updated_at) VALUES ('acc_a1',0,JSON_ARRAY('mileage'),NOW(3));", DB);
expectErr("共享请求外键必须存在", "INSERT INTO share_request (id,requester_account_id,requester_member_id,target_account_id,fields,state,created_at,expires_at) VALUES ('shr_x','acc_a1','u_aaaaaaaa01','acc_nope',JSON_ARRAY('mileage'),'pending',NOW(3),NOW(3)+INTERVAL 10 MINUTE);", 1452, DB);

console.log("\n[10] 约会邀请");
expectOk("发起约会", "INSERT INTO date_invite (id,inviter_account_id,inviter_member_id,invitee_account_id,state,start_at,created_at,expires_at) VALUES ('din_1','acc_a1','u_aaaaaaaa01','acc_a2','pending',NOW(3)+INTERVAL 2 HOUR,NOW(3),NOW(3)+INTERVAL 1 DAY);", DB);
expectErr("state 枚举约束", "INSERT INTO date_invite (id,inviter_account_id,inviter_member_id,invitee_account_id,state,start_at,created_at,expires_at) VALUES ('din_2','acc_a1','u_aaaaaaaa01','acc_a3','maybe',NOW(3)+INTERVAL 2 HOUR,NOW(3),NOW(3)+INTERVAL 1 DAY);", 3819, DB);

console.log("\n[9·五] 限流");
expectOk("第一次命中", "INSERT INTO rate_limit (bucket, window_start, hits) VALUES ('redeem:acc_x', NOW(3), 1) ON DUPLICATE KEY UPDATE hits = IF(window_start <= DATE_SUB(NOW(3), INTERVAL 60 SECOND), 1, hits + 1), window_start = IF(window_start <= DATE_SUB(NOW(3), INTERVAL 60 SECOND), NOW(3), window_start);", DB);
expectOk("第二次命中", "INSERT INTO rate_limit (bucket, window_start, hits) VALUES ('redeem:acc_x', NOW(3), 1) ON DUPLICATE KEY UPDATE hits = IF(window_start <= DATE_SUB(NOW(3), INTERVAL 60 SECOND), 1, hits + 1), window_start = IF(window_start <= DATE_SUB(NOW(3), INTERVAL 60 SECOND), NOW(3), window_start);", DB);
const hits = scalar(sql("SELECT hits FROM rate_limit WHERE bucket = 'redeem:acc_x';", DB).out);
check("同一个桶计数是 2", "2", hits);
const otherBucket = scalar(sql("SELECT IFNULL((SELECT hits FROM rate_limit WHERE bucket = 'redeem:acc_y'), 0) AS h;", DB).out);
check("别的桶互不影响", "0", otherBucket);
// 窗口过期 -> 重置
expectOk("把窗口推到过去", "UPDATE rate_limit SET window_start = DATE_SUB(NOW(3), INTERVAL 5 MINUTE) WHERE bucket = 'redeem:acc_x';", DB);
expectOk("过期后再次命中", "INSERT INTO rate_limit (bucket, window_start, hits) VALUES ('redeem:acc_x', NOW(3), 1) ON DUPLICATE KEY UPDATE hits = IF(window_start <= DATE_SUB(NOW(3), INTERVAL 60 SECOND), 1, hits + 1), window_start = IF(window_start <= DATE_SUB(NOW(3), INTERVAL 60 SECOND), NOW(3), window_start);", DB);
const reset = scalar(sql("SELECT hits FROM rate_limit WHERE bucket = 'redeem:acc_x';", DB).out);
check("窗口过期后计数重置为 1", "1", reset);

console.log("\n[10·四] 会话宽限期");
expectOk("插入会话", "INSERT INTO session (id,account_id,device_id,refresh_hash,issued_at,expires_at) VALUES ('ses_t1','acc_a1','dev_a1','h1',NOW(3),NOW(3)+INTERVAL 1 HOUR);", DB);
expectOk("轮换：旧 hash 挪到 prev", "UPDATE session SET prev_refresh_hash=refresh_hash, prev_until=NOW(3)+INTERVAL 60 SECOND, refresh_hash='h2' WHERE id='ses_t1';", DB);
check("旧 hash 进了宽限期", "1", scalar(sql("SELECT COUNT(*) FROM session WHERE prev_refresh_hash='h1';", DB).out));
check("新 hash 是当前的", "1", scalar(sql("SELECT COUNT(*) FROM session WHERE refresh_hash='h2';", DB).out));

console.log("\n[10·四·五] 约会窗口");
expectOk("插入约会（已接受）", "INSERT INTO date_invite (id,inviter_account_id,inviter_member_id,invitee_account_id,state,minutes,start_at,accepted_at,session_expires_at,created_at,expires_at) VALUES ('din_t1','acc_a1','u_aaaaaaaaaa','acc_a2','accepted',120,NOW(3)+INTERVAL 10 MINUTE,NOW(3),NOW(3)+INTERVAL 130 MINUTE,NOW(3),NOW(3)+INTERVAL 1 HOUR);", DB);
check("会话窗口算出来了", "1", scalar(sql("SELECT COUNT(*) FROM date_invite WHERE session_expires_at IS NOT NULL;", DB).out));
check("窗口长度 = minutes", "120", scalar(sql("SELECT TIMESTAMPDIFF(MINUTE,start_at,session_expires_at) m FROM date_invite WHERE id='din_t1';", DB).out));

console.log("\n[10·五] 约会实时位置");
expectErr("不能自己看自己", "INSERT INTO live_location (owner_account_id,viewer_account_id,payload,updated_at,expires_at) VALUES ('acc_a1','acc_a1',JSON_OBJECT('lat',1,'lng',2),NOW(3),NOW(3)+INTERVAL 2 MINUTE);", 3819, DB);
expectOk("上传我的位置", "INSERT INTO live_location (owner_account_id,viewer_account_id,payload,updated_at,expires_at) VALUES ('acc_a1','acc_a2',JSON_OBJECT('lat',31.2,'lng',121.4),NOW(3),NOW(3)+INTERVAL 2 MINUTE);", DB);
expectErr("同一对只能有一行（轨迹存不下来）", "INSERT INTO live_location (owner_account_id,viewer_account_id,payload,updated_at,expires_at) VALUES ('acc_a1','acc_a2',JSON_OBJECT('lat',31.3,'lng',121.5),NOW(3),NOW(3)+INTERVAL 2 MINUTE);", 1062, DB);
expectOk("覆盖式更新位置", "INSERT INTO live_location (owner_account_id,viewer_account_id,payload,updated_at,expires_at) VALUES ('acc_a1','acc_a2',JSON_OBJECT('lat',31.3,'lng',121.5),NOW(3),NOW(3)+INTERVAL 2 MINUTE) ON DUPLICATE KEY UPDATE payload=VALUES(payload), updated_at=VALUES(updated_at), expires_at=VALUES(expires_at);", DB);
const liveRows = scalar(sql("SELECT COUNT(*) FROM live_location WHERE owner_account_id='acc_a1' AND viewer_account_id='acc_a2';", DB).out);
check("覆盖后仍然只有一行", "1", liveRows);
const liveVal = scalar(sql("SELECT JSON_EXTRACT(payload,'$.lat') FROM live_location WHERE owner_account_id='acc_a1' AND viewer_account_id='acc_a2';", DB).out);
check("覆盖后位置是新值", "31.3", liveVal);
const expired = scalar(sql("SELECT COUNT(*) FROM live_location WHERE owner_account_id='acc_a1' AND viewer_account_id='acc_a2' AND expires_at > NOW(3);", DB).out);
check("TTL 内才算有效", "1", expired);

console.log("\n[11] 中转信箱");
expectOk("投递一条", "INSERT INTO relay_item (id,to_account_id,from_account_id,kind,payload,created_at,expires_at) VALUES ('rly_1','acc_a2','acc_a1','hint',JSON_OBJECT('text','记得喝水'),NOW(3),NOW(3)+INTERVAL 10 MINUTE);", DB);
check("记下了是谁投的", "acc_a1", scalar(sql("SELECT from_account_id FROM relay_item WHERE id='rly_1';", DB).out));
const relayOut = sql("SELECT JSON_UNQUOTE(JSON_EXTRACT(payload,'$.text')) FROM relay_item WHERE id='rly_1';", DB);
check("信箱内容取得到", "记得喝水", scalar(relayOut.out));
expectOk("取走即标记", "UPDATE relay_item SET delivered_at=NOW(3) WHERE id='rly_1';", DB);
const pending = scalar(sql("SELECT COUNT(*) FROM relay_item WHERE to_account_id='acc_a2' AND delivered_at IS NULL AND expires_at > NOW(3);", DB).out);
check("投递后未取件数为 0", "0", pending);

console.log("\n[12] 数据迁移包");
const big = Buffer.alloc(1024 * 1024, 7).toString("base64");
const mig = sql(
  "INSERT INTO migration_package (id,owner_account_id,device_id,salt,nonce,items,size_bytes,content_hash,content,created_at,expires_at) VALUES ('mig_abcdef0123456789','acc_a1','dev_a1','salt1234','nonce1234',JSON_ARRAY('memories')," +
    Buffer.byteLength(big, "utf8") +
    ",REPEAT('a',64),FROM_BASE64('" + big + "'),NOW(3),NOW(3)+INTERVAL 7 DAY);",
  DB,
);
expectErr("同样的内容再传一次 -> 唯一键拒（上传幂等）", "INSERT INTO migration_package (id,owner_account_id,device_id,salt,nonce,items,size_bytes,content_hash,content,created_at,expires_at) VALUES ('mig_dup0123456789','acc_a1','dev_a1','salt1234','nonce1234',JSON_ARRAY('memories')," + String(1024 * 1024) + ",REPEAT('a',64),FROM_BASE64('" + big + "'),NOW(3),NOW(3)+INTERVAL 7 DAY);", 1062, DB);
expectOk("换个人可以传同样的内容", "INSERT INTO migration_package (id,owner_account_id,device_id,salt,nonce,items,size_bytes,content_hash,content,created_at,expires_at) VALUES ('mig_other012345678','acc_a2','dev_a2','salt1234','nonce1234',JSON_ARRAY('memories')," + String(1024 * 1024) + ",REPEAT('a',64),FROM_BASE64('" + big + "'),NOW(3),NOW(3)+INTERVAL 7 DAY);", DB);
check("1MB 密文包能写进去", 0, mig.code, mig.err.split("\n")[0] || "");
const len = scalar(sql("SELECT LENGTH(content) FROM migration_package WHERE id='mig_abcdef0123456789';", DB).out);
check("密文长度原样读回", String(1024 * 1024), len);

console.log("\n[13] 级联删除");
expectOk("建一堆关联数据", [
  "INSERT INTO session (id,account_id,device_id,refresh_hash,issued_at,expires_at) VALUES ('ses_1','acc_a2','dev_a2','$s$h',NOW(3),NOW(3)+INTERVAL 30 DAY);",
  "INSERT INTO share_request (id,requester_account_id,requester_member_id,target_account_id,fields,state,created_at,expires_at) VALUES ('shr_1','acc_a2','u_bbbbbbbb02','acc_a1',JSON_ARRAY('mileage'),'pending',NOW(3),NOW(3)+INTERVAL 10 MINUTE);",
  "INSERT INTO date_invite (id,inviter_account_id,inviter_member_id,invitee_account_id,state,start_at,created_at,expires_at) VALUES ('din_3','acc_a2','u_bbbbbbbb02','acc_a1','pending',NOW(3)+INTERVAL 2 HOUR,NOW(3),NOW(3)+INTERVAL 1 DAY);",
].join("\n"), DB);
expectOk("删掉账号 a2", "DELETE FROM account WHERE id='acc_a2';", DB);
const CASCADE_COL = {
  device: "account_id",
  session: "account_id",
  share_request: "requester_account_id",
  date_invite: "inviter_account_id",
  share_snapshot: "owner_account_id",
  share_setting: "owner_account_id",
  relay_item: "to_account_id",
  migration_package: "owner_account_id",
  live_location: "owner_account_id",
};
for (const t of Object.keys(CASCADE_COL)) {
  const c = scalar(sql("SELECT COUNT(*) FROM " + t + " WHERE " + CASCADE_COL[t] + "='acc_a2';", DB).out);
  check("级联清掉 " + t, "0", c);
}

console.log("\n[14] 毫秒精度");
expectOk("写入带毫秒的时间", "INSERT INTO share_setting (owner_account_id,enabled,fields,updated_at) VALUES ('acc_a3',1,JSON_ARRAY('mileage'),TIMESTAMP('2026-01-02 03:04:05.678'));", DB);
const ms = scalar(sql("SELECT DATE_FORMAT(updated_at,'%H:%i:%s.%f') FROM share_setting WHERE owner_account_id='acc_a3';", DB).out);
check("毫秒原样存住", "03:04:05.678000", ms);

// ---------------------------------------------------------------- 收尾

console.log("\n[15] 清理");
sql("DROP DATABASE IF EXISTS " + DB + ";");
const left = sql("SHOW DATABASES LIKE '" + DB + "';");
check("临时库已删除", 0, rows(left.out).length);

const total = results.length;
console.log("\n" + (failed === 0 ? "全部通过" : failed + " 项失败") + "：" + (total - failed) + "/" + total);
process.exit(failed === 0 ? 0 : 1);
