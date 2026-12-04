// -*- coding: utf-8 -*-
// 匹配码与关系 id —— **跨边界的真相源**。
//
// 这一段东西在**两个进程里各有一份实现**：
//     Python: src/tc/core/relation.py
//     TS:     account-service/src/invite.ts
//
// 两边必须算出**完全一样**的结果，否则：
//   · 关系 id 对不上 -> 提示通道、共同记忆的命名空间全错位
//   · 码摘要对不上 -> 一方发的码，另一方验不过
//
// 所以这个文件只放**算法与常量**，不放任何业务。
//
// 并且用**跨语言测试向量**盯着：
//     test/invite.test.ts 里的期望值是 Python 那边算出来的。
//     Python 改了算法 -> 这里立刻红。

import { createHash, randomInt } from "node:crypto";

/**
 * 邀请码字符集：**去掉 0 O 1 I L** 这些容易读错的。
 *
 * 31 个字符，8 位 -> 约 8.5e11。
 * 足够：单靠猜是猜不中的；真正的防线是
 * **时效 + 尝试次数 + 「必须双方都同意」**。
 */
export const INVITE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789";

/** 码的长度。8 位：微信里发一串码，太长会被截断、不好念。 */
export const INVITE_LEN = 8;

/**
 * 码的有效期（秒）。默认 24 小时。
 *
 * 为什么要有时效：
 *     码会经过聊天软件转发、截图、缓存。
 *     一张截图在半年后仍然可用，就成了隐患。
 */
export const INVITE_TTL_SEC = 24 * 3600;

/** 同一台机器上的尝试次数上限（防本地暴力枚举）。 */
export const INVITE_MAX_ATTEMPTS = 10;

/** 二维码里的 scheme。跟 Python 侧 `invite_payload` 一致。 */
export const INVITE_URI_PREFIX = "thirdchair://join";

/**
 * 生成一个匹配码。
 *
 * 用 `randomInt`（CSPRNG）而不是 `Math.random`——
 * 码是安全凭据，预测它就等于绕过配对。
 */
export function newInviteCode(): string {
  let out = "";
  for (let i = 0; i < INVITE_LEN; i++) {
    out += INVITE_ALPHABET[randomInt(0, INVITE_ALPHABET.length)];
  }
  return out;
}

/**
 * 规范化：**去空白 + 转大写**。
 *
 * 为什么转大写：**大小写不敏感**（跟 Python 侧 `redeem_invite` 一致）。
 * 用户在微信里手打的时候，大小写很容易不一致。
 */
export function normalizeInviteCode(raw: string): string {
  return String(raw ?? "").trim().toUpperCase();
}

/**
 * 码的摘要：`sha256("tc-invite:" + 码)`。
 *
 * **明文不落库**——只存摘要。
 * 状态文件（或者数据库）被复制出去，码也不能直接用。
 */
export function inviteCodeDigest(code: string): string {
  return createHash("sha256")
    .update("tc-invite:" + code)
    .digest("hex");
}

/** 二维码内容。 */
export function inviteUri(code: string): string {
  return `${INVITE_URI_PREFIX}?code=${code}`;
}

/**
 * 关系 id：由双方成员标识派生，**两端算出来必须一样**。
 *
 * 做法：把两个 id 排序后用 `|` 拼接再哈希。
 * 排序是为了让 A 算出来的和 B 算出来的一致。
 *
 * 注意前缀 `rel_` —— **跟 Python 侧一致**，
 * 少一个前缀就会变成两个不同的关系。
 */
export function deriveRelationId(memberA: string, memberB: string): string {
  const [a, b] = [String(memberA), String(memberB)].sort();
  const digest = createHash("sha256").update(`${a}|${b}`).digest("hex");
  return "rel_" + digest.slice(0, 16);
}
