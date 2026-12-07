/**
 * 配对绑定客户端（走**账号域**）。
 *
 * ## 为什么是账号域，不是设备域
 *
 * 设备域在**本机**（Chaquopy 里的 Python），它生成的配对码只在这台设备上有意义——
 * 跨不了设备。跨设备配对必须有一个双方都能访问的地方当**中转站**。
 *
 * 账号域就是那个中转站：
 *   - `bind_request` 表：匹配请求
 *   - `binding` 表：绑定关系
 *   - `relay_item` 表：提示池的信件（只投递不存储）
 *
 * 账号域和中转域**可以是同一个服务、同一个库**，
 * 只是不同的表、不同的生命周期（见 docs/backend-architecture.md）。
 *
 * ## 流程（用户定下来的那套）
 *
 *   A: 申请匹配码  POST /v1/bind/request     -> 8 位码
 *   B: 输入 A 的码  POST /v1/bind/redeem      -> 发起匹配
 *   A: 收到弹窗     GET  /v1/bind/pending     -> 待确认请求
 *      点确认      POST /v1/bind/respond     -> 绑定成立
 *   双方: GET /v1/bind                       -> 查绑定关系
 *
 * ## 码的规矩（服务器保证）
 *
 * - 8 位，31 个字符的字符集（去掉了容易读错的 0 O 1 I L）
 * - 大小写不敏感
 * - **所有用户的码不得重复**
 * - 重新签发时**之前那个码立刻失效**
 * - 24 小时到期自动失效
 * - 明文**只返回这一次**——之后服务器只有摘要
 */
import { callAccount } from "./account";

export type InviteCode = {
  code: string;
  /** 二维码内容：thirdchair://join?code=XXXXXXXX */
  uri: string;
  expires_at: string;
};

export type BindRequest = {
  id: string;
  /** issued / redeemed / accepted / declined / expired */
  state: string;
  peer_name?: string;
  created_at?: string;
  expires_at?: string;
};

export type Binding = {
  bound: boolean;
  peer?: { account_id?: string; member_id?: string; name?: string };
  relation_id?: string;
  bound_at?: string;
};

/** 申请一个匹配码。明文只有这一次机会。 */
export async function requestCode(): Promise<InviteCode | null> {
  const r = await callAccount("/v1/bind/request", { method: "POST", body: {} });
  return r.ok ? (r.data as InviteCode) : null;
}

/** 待我确认的匹配请求。 */
export async function pending(): Promise<BindRequest[]> {
  const r = await callAccount("/v1/bind/pending");
  if (!r.ok) return [];
  const reqs = (r.data as { requests?: BindRequest[] }).requests ?? [];
  return reqs.filter((x) => x.state === "redeemed");
}

/** 确认 / 拒绝一个匹配请求。 */
export async function respond(
  requestId: string,
  accept: boolean,
): Promise<{ ok: boolean; relation_id?: string; peer?: Binding["peer"]; message?: string }> {
  const r = await callAccount("/v1/bind/respond", {
    method: "POST",
    body: { request_id: requestId, accept },
  });
  return r.ok
    ? (r.data as { ok: boolean; relation_id?: string; peer?: Binding["peer"]; message?: string })
    : { ok: false, message: String(r.data?.error_detail ?? "确认失败") };
}

/** 用对方的匹配码发起匹配。 */
export async function redeem(code: string): Promise<{ ok: boolean; status: string; message: string }> {
  const r = await callAccount("/v1/bind/redeem", {
    method: "POST",
    body: { code: code.trim() },
  });
  return r.ok
    ? (r.data as { ok: boolean; status: string; message: string })
    : { ok: false, status: "error", message: String(r.data?.error_detail ?? "发起失败") };
}

/** 当前的绑定关系。 */
export async function currentBinding(): Promise<Binding | null> {
  const r = await callAccount("/v1/bind");
  return r.ok ? (r.data as Binding) : null;
}

/** 解除绑定（不删记忆）。 */
export async function unbind(): Promise<boolean> {
  const r = await callAccount("/v1/bind", { method: "DELETE", body: {} });
  return r.ok;
}
