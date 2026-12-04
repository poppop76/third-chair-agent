// -*- coding: utf-8 -*-
// 错误分类：内部故障 -> 契约的 error_code。
//
// 契约里那套码是**给宿主分支显示用的**——多一个码，宿主就得改代码。
// 所以这一层只做**映射**，不发明新的码。
//
// 两条规矩：
//   1. `internal` 绝不带栈信息出去。栈进日志，不进响应体。
//   2. 「不是技术故障」用**没有 error_code** 表达，不是空串。

/**
 * 账号域用得到的错误码。
 *
 * 取自契约的 `ErrorCode` 枚举——
 * 设备域那 10 个（degraded/timeout/budget/...）账号域用不上，
 * 账号域要的是这一组。
 */
export type AccountErrorCode =
  | "unauthorized"
  | "conflict"
  | "not_found"
  | "expired"
  | "protocol"
  | "privacy"
  | "internal"
  | "degraded";

export class AccountError extends Error {
  readonly code: AccountErrorCode;
  readonly status: number;

  // 这里**不用参数属性**（constructor(public readonly x)）：
  //     Node 跑 TypeScript 是「剥掉类型」，不是「编译」——
  //     参数属性在剥类型时会变成非法语法。
  //     同理不能用 enum / namespace / 装饰器。
  constructor(code: AccountErrorCode, status: number, message: string) {
    super(message);
    this.name = "AccountError";
    this.code = code;
    this.status = status;
  }
}

/** 令牌不对 / 过期。 */
export function unauthorized(detail = "令牌无效"): AccountError {
  return new AccountError("unauthorized", 401, detail);
}

/** 状态冲突：手机号已注册、已有绑定还要匹配、码已被用过。 */
export function conflict(detail: string): AccountError {
  return new AccountError("conflict", 409, detail);
}

/** 找不到。 */
export function notFound(detail = "找不到"): AccountError {
  return new AccountError("not_found", 404, detail);
}

/** 过期：码过期、邀请过期、迁移包过期。 */
export function expired(detail = "已过期"): AccountError {
  return new AccountError("expired", 410, detail);
}

/** 请求本身不合法（没过契约校验）。 */
export function protocol(detail: string): AccountError {
  return new AccountError("protocol", 400, detail);
}

/** 访问控制：拉黑了、没权限看这个。 */
export function privacy(detail: string): AccountError {
  return new AccountError("privacy", 403, detail);
}

/** 内部故障。**不带细节出去**。 */
export function internal(detail = "服务器内部错误"): AccountError {
  return new AccountError("internal", 500, detail);
}

/** 数据库连不上这类「服务本身还活着，但这个能力现在不可用」。 */
export function degraded(detail: string): AccountError {
  return new AccountError("degraded", 503, detail);
}

/** 把任意异常收敛成 AccountError。 */
export function toAccountError(err: unknown): AccountError {
  if (err instanceof AccountError) return err;
  return internal();
}
