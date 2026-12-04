// -*- coding: utf-8 -*-
// access token：自签的 JWT（HS256）。
//
// 为什么是 JWT 而不是随机串 + 查表：
//     JWT **不查表**就能验签 -> 每个请求省一次数据库往返。
//     代价是**没法立刻吊销**——签出去的 access token 在它过期前一直有效。
//     这个代价值不值：access 只活 15 分钟，
//     注销时把 refresh 吊销掉就行（用户最多 15 分钟内还能用旧 access）。
//
// 为什么 HS256 不 RS256：
//     RS256 要管一对公私钥。服务端只有自己验自己的 token，
//     用不上公钥。HS256 一把对称密钥搞定。

import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";

export interface AccessClaims {
  /** 账号 id。 */
  sub: string;
  /** 设备 id。 */
  did: string;
  /** 会话 id。 */
  sid: string;
  /** 签发时刻（秒）。 */
  iat: number;
  /** 过期时刻（秒）。 */
  exp: number;
  /** 本枚 token 的唯一 id。 */
  jti: string;
}

function b64u(input: Buffer | string): string {
  return Buffer.from(input as Buffer).toString("base64url");
}

/** 签一枚 access token。 */
export function signAccessToken(
  claims: AccessClaims,
  secret: string,
): string {
  const header = b64u(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const payload = b64u(JSON.stringify(claims));
  const data = header + "." + payload;
  const sig = createHmac("sha256", secret).update(data).digest();
  return data + "." + b64u(sig);
}

/**
 * 验一枚 access token。**验不过就返回 null**——不抛异常。
 *
 * 返回 null 的理由：令牌过期、签名不对、格式不对，
 * 对宿主来说**都是同一件事**：你没过。
 * 区别只写进日志。
 */
export function verifyAccessToken(
  token: string,
  secret: string,
): AccessClaims | null {
  const parts = token.split(".");
  if (parts.length !== 3) return null;
  const [h, p, s] = parts;
  if (!h || !p || !s) return null;

  const expected = createHmac("sha256", secret).update(h + "." + p).digest();
  let given: Buffer;
  try {
    given = Buffer.from(s, "base64url");
  } catch {
    return null;
  }
  if (given.length !== expected.length) return null;
  if (!timingSafeEqual(given, expected)) return null;

  let obj: unknown;
  try {
    obj = JSON.parse(Buffer.from(p, "base64url").toString("utf8"));
  } catch {
    return null;
  }
  if (!obj || typeof obj !== "object") return null;
  const c = obj as Partial<AccessClaims>;
  if (
    typeof c.sub !== "string" ||
    typeof c.did !== "string" ||
    typeof c.sid !== "string" ||
    typeof c.exp !== "number" ||
    typeof c.iat !== "number"
  ) {
    return null;
  }
  if (c.exp * 1000 <= Date.now()) return null;
  return c as AccessClaims;
}

/**
 * refresh token：**不透明随机串**。
 *
 * 为什么不也用 JWT：
 *     refresh 是长期凭据，**必须能吊销**。
 *     JWT 自签，吊销要查表；不透明串本来就查表，
 *     那就老老实实当随机串——省掉一份「JWT 但要查表」的尴尬。
 */
export function newRefreshToken(): string {
  return randomBytes(32).toString("base64url");
}
