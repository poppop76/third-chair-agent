// -*- coding: utf-8 -*-
// **跨语言一致性**：匹配码与关系 id，TS 这边必须跟 Python 那边算出**一模一样**的东西。
//
// 期望值全部是 Python 那边真跑出来的：
//     python -c "from tc.core.relation import derive_relation_id, code_digest; ..."
//
// 为什么要有这条：
//     关系 id 对不上 -> 提示通道、共同记忆的命名空间全错位；
//     码摘要对不上 -> 一方发的码，另一方验不过。
//     这两类问题**在单端测试里永远发现不了**——
//     每一端都"自洽"，只是不自洽得一模一样。
//
// Python 那边改了算法，这里立刻红。

import { test } from "node:test";
import assert from "node:assert/strict";
import {
  INVITE_ALPHABET,
  INVITE_LEN,
  INVITE_MAX_ATTEMPTS,
  INVITE_TTL_SEC,
  INVITE_URI_PREFIX,
  deriveRelationId,
  inviteCodeDigest,
  inviteUri,
  newInviteCode,
  normalizeInviteCode,
} from "../src/invite.ts";

test("跨语言：关系 id 与 Python 的 derive_relation_id 一致", () => {
  // Python: derive_relation_id("u_aaaaaaaaaa", "u_bbbbbbbbbb")
  assert.equal(
    deriveRelationId("u_aaaaaaaaaa", "u_bbbbbbbbbb"),
    "rel_b907fb0dc7b020ec",
  );
  assert.equal(
    deriveRelationId("u_62cd73a5e5", "u_aaaaaaaaaa"),
    "rel_3bf3541e7ddd46a7",
  );
  assert.equal(
    deriveRelationId("u_ffffffff01", "u_0000000002"),
    "rel_cda70725daae19d2",
  );
});

test("跨语言：关系 id **与顺序无关**（两端各自算，结果必须一样）", () => {
  const a = deriveRelationId("u_aaaaaaaaaa", "u_bbbbbbbbbb");
  const b = deriveRelationId("u_bbbbbbbbbb", "u_aaaaaaaaaa");
  assert.equal(a, b, "顺序变了结果就变了 -> 两端对不上");
});

test("跨语言：关系 id 带 rel_ 前缀（少一个前缀就是两个不同的关系）", () => {
  const id = deriveRelationId("u_aaaaaaaaaa", "u_bbbbbbbbbb");
  assert.match(id, /^rel_[0-9a-f]{16}$/);
});

test("跨语言：码摘要与 Python 的 code_digest 一致", () => {
  // Python: code_digest("ABCD2345")
  assert.equal(
    inviteCodeDigest("ABCD2345"),
    "26d73d9938d8e8a3e1bdf9a3b10ae16e92327156f20fcfa9a1cf818844dad095",
  );
  // Python: code_digest("k7mq2pxa") —— 小写原样
  assert.equal(
    inviteCodeDigest("k7mq2pxa"),
    "4fcfe8d5f32a997fe6a4eaeb885b866d826b0ab76bc139fc40215c2d1abde49e",
  );
  assert.equal(
    inviteCodeDigest("ZZZZ9999"),
    "57fcd286f3cb9bd0625bf2cf2a9e179758af8b155d5bc49711d7ba7983a88ec3",
  );
});

test("码摘要只认**大写**——所以流程里必须先规范化", () => {
  // Python 的 redeem_invite 是 `code.strip().upper()` 之后才算摘要的。
  // 所以：摘要函数**不做**大小写归一（它跟 Python 的 code_digest 逐字节一致），
  // 归一这件事由调用方做。
  assert.equal(normalizeInviteCode("k7mq2pxa"), "K7MQ2PXA");
  assert.equal(normalizeInviteCode("  abcd2345 "), "ABCD2345");
  assert.notEqual(
    inviteCodeDigest("k7mq2pxa"),
    inviteCodeDigest("K7MQ2PXA"),
    "摘要居然大小写不敏感？那跟 Python 就不是同一个函数了",
  );
});

test("字符集与 Python 一致：31 个字符，去掉 0 O 1 I L", () => {
  assert.equal(INVITE_ALPHABET, "ABCDEFGHJKMNPQRSTUVWXYZ23456789");
  assert.equal(INVITE_ALPHABET.length, 31);
  for (const ch of ["0", "O", "1", "I", "L"]) {
    assert.ok(!INVITE_ALPHABET.includes(ch), `字符集里不该有 ${ch}`);
  }
});

test("码长 8 位、TTL 24 小时、尝试上限 10（跟 Python 侧一致）", () => {
  assert.equal(INVITE_LEN, 8);
  assert.equal(INVITE_TTL_SEC, 24 * 3600);
  assert.equal(INVITE_MAX_ATTEMPTS, 10);
});

test("生成的码：长度对、字符集对、每次都不一样", () => {
  const set = new Set<string>();
  for (let i = 0; i < 200; i++) {
    const code = newInviteCode();
    assert.equal(code.length, INVITE_LEN);
    for (const ch of code) {
      assert.ok(INVITE_ALPHABET.includes(ch), `码里有非法字符 ${ch}`);
    }
    set.add(code);
  }
  assert.equal(set.size, 200, "200 次生成了重复的码？");
});

test("二维码 URI 与 Python 的 invite_payload 一致", () => {
  assert.equal(INVITE_URI_PREFIX, "thirdchair://join");
  assert.equal(inviteUri("ABCD2345"), "thirdchair://join?code=ABCD2345");
});
