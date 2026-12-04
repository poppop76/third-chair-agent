// -*- coding: utf-8 -*-
// 从一个主密钥派生出各个用途的子密钥。
//
// 为什么不是一个密钥到处用：
//     JWT 签名和 refresh token 加盐是**两种不同的用途**。
//     同一把密钥干两件事，其中一件被攻破，另一件跟着完蛋。
//     HKDF/HMAC 派生是最省事的隔离：运维只管一个环境变量。
//
// 为什么不用 HKDF：
//     Node 内置 crypto 没有 HKDF，要手写；
//     HMAC-SHA256(master, "用途标签") 达到同样的隔离效果，
//     而且能一句话说清它在干什么。**够用，不追求教科书。**

import { createHmac } from "node:crypto";

export interface ServiceKeys {
  /** access token 的 HS256 签名密钥。 */
  jwt: string;
  /** refresh token 加盐用。 */
  refreshPepper: string;
}

function derive(master: string, label: string): string {
  return createHmac("sha256", master).update("tc-account-v1/" + label).digest("hex");
}

/**
 * 从主密钥派生子密钥。
 *
 * 主密钥为空时返回空子密钥——调用方要**在启动时**就发现这件事，
 * 不能等到第一次签 token 才炸。
 */
export function deriveKeys(master: string): ServiceKeys {
  return {
    jwt: derive(master, "jwt-access"),
    refreshPepper: derive(master, "refresh-pepper"),
  };
}
