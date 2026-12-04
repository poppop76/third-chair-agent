// -*- coding: utf-8 -*-
// 口令哈希：scrypt。
//
// 为什么是 scrypt 不是 bcrypt/argon2：
//     - Python 侧已经用 `hashlib.scrypt`（标准库，零依赖），
//       两边哈希格式一致才有可比性；
//     - 格式把参数写在串里（$scrypt$n$r$p$salt$hash），
//       将来换算法**不用改表结构**，也不用迁移历史数据。
//
// 参数：N=16384, r=8, p=1 -> 内存 128*N*r = 16MB。
// 16MB 是 2017 年的推荐值（OWASP），
// 现在硬件便宜了，**上线前用真机压一次**再决定要不要调高。

import { createHash, randomBytes, scrypt, timingSafeEqual } from "node:crypto";
import { promisify } from "node:util";

const scryptAsync = promisify(scrypt) as (
  password: string | Buffer,
  salt: string | Buffer,
  keylen: number,
  options: { N: number; r: number; p: number; maxmem: number },
) => Promise<Buffer>;

export interface ScryptParams {
  N: number;
  r: number;
  p: number;
  keylen: number;
}

/**
 * 算口令哈希。
 *
 * 格式：`$scrypt$<N>$<r>$<p>$<saltHex>$<hashHex>`
 */
export async function hashPassword(
  plain: string,
  params: ScryptParams,
): Promise<string> {
  const salt = randomBytes(16);
  const key = await scryptAsync(plain, salt, params.keylen, {
    N: params.N,
    r: params.r,
    p: params.p,
    maxmem: 256 * params.N * params.r,
  });
  // 注意：这里用 "$scrypt"（**不带**尾部的 $）——
  //   join("$") 会在元素之间各加一个 $，
  //   头元素再自带一个就变成 "$scrypt$"，验的时候按 $ 切就全错位了。
  return [
    "$scrypt",
    params.N,
    params.r,
    params.p,
    salt.toString("hex"),
    key.toString("hex"),
  ].join("$");
}

/**
 * 校验口令。
 *
 * **参数从存下来的那串里读**——不读参数就等于假设「以后不会改参数」，
 * 改了参数历史口令全废。
 */
export async function verifyPassword(
  plain: string,
  stored: string,
): Promise<boolean> {
  const parts = stored.split("$");
  // ["", "scrypt", N, r, p, salt, hash]
  if (parts.length !== 7 || parts[0] !== "" || parts[1] !== "scrypt") {
    return false;
  }
  const N = Number.parseInt(parts[2] ?? "", 10);
  const r = Number.parseInt(parts[3] ?? "", 10);
  const p = Number.parseInt(parts[4] ?? "", 10);
  const saltHex = parts[5] ?? "";
  const hashHex = parts[6] ?? "";
  if (!Number.isFinite(N) || !Number.isFinite(r) || !Number.isFinite(p)) {
    return false;
  }
  const salt = Buffer.from(saltHex, "hex");
  const expected = Buffer.from(hashHex, "hex");
  if (salt.length === 0 || expected.length === 0) return false;

  const key = await scryptAsync(plain, salt, expected.length, {
    N,
    r,
    p,
    maxmem: 256 * N * r,
  });
  // 定长比较：避免「比较到第几个字节不同」这种侧信道。
  return timingSafeEqual(key, expected);
}

/**
 * refresh token 的哈希。
 *
 * 用 scrypt 而不是 sha256：refresh token 是**高熵随机串**，
 * sha256 就够了（暴力枚举不可行）；
 * 但 refresh token 跟密码一样是「拿到就能用」的长期凭据，
 * 存哈希后数据库被抄走也无法直接使用。
 * 这里用 sha256 + 服务端 pepper：便宜，而且 refresh 每次刷新都要算一次，
 * scrypt 的 16MB 太贵。
 */
export function hashRefreshToken(token: string, pepper: string): string {
  return createHash("sha256")
    .update(pepper + "|" + token)
    .digest("hex");
}
