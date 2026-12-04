// -*- coding: utf-8 -*-
// 错误分类：内部故障 -> 契约的 error_code。
//
// 契约里有十个 code，宿主照着分支显示即可。
// 这一层只做**映射**，不发明新的码——
// 宿主那边是按枚举写的分支，多一个码就得改宿主。
//
// 两条规矩：
//   1. `internal` 绝不带栈信息出去。栈进日志，不进响应体。
//   2. 「不是技术故障」用**没有 error_code** 表达，不是空串。

import type { ErrorCode } from "./types.ts";

export interface ContractError {
  code: ErrorCode;
  /** 给用户看的一句话。不含内部细节。 */
  detail: string;
}

export function contractError(code: ErrorCode, detail: string): ContractError {
  return { code, detail };
}

/** 契约校验没过 —— 请求本身不合法。 */
export function validationError(detail: string): ContractError {
  return contractError("protocol", detail);
}

/** 令牌不对 —— 归到 privacy（访问控制），不给更多细节。 */
export function authError(): ContractError {
  return contractError("privacy", "请求令牌不对");
}

/** Python 侧返回的错误：原样透传它的 code。 */
export function fromWorker(code: string, detail: string): ContractError {
  const known: ErrorCode[] = [
    "degraded",
    "timeout",
    "budget",
    "privacy",
    "provider",
    "internal",
    "protocol",
    "quality",
    "truncated",
    "empty",
  ];
  const c = known.find((k) => k === code);
  return c ? contractError(c, detail) : contractError("internal", detail);
}

/**
 * AI 侧没起来时给宿主的话。
 *
 * 「降级」在契约里是一个错误分类，但它的意思不是「出错了」，
 * 是「现在这个能力用不了，但服务本身是好的」。
 * 所以这里的措辞是「暂时」，不是「失败」。
 */
export function degraded(detail: string): ContractError {
  return contractError("degraded", detail);
}
