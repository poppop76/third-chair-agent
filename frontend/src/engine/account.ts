/**
 * 账号域客户端（云端）。
 *
 * ## 跟设备域的区别
 *
 * 设备域在**本机**（127.0.0.1，Chaquopy 里的 Python），地址由原生侧给。
 * 账号域在**服务器**上，地址是配的——开源项目，用户自己填自己的服务器。
 *
 * ## 为什么登录要 member_id
 *
 * 契约要求 `member_id`：它是**设备域里的那个身份**。
 * 账号域要知道「这个账号在这台设备上对应哪个成员」，
 * 才能把共享、配对、约会这些跟「人」有关的东西挂对地方。
 *
 * ## 令牌
 *
 * - `access_token`：短期（小时级），每个请求都带
 * - `refresh_token`：长期（30~90 天），**每次刷新都会轮换**，旧的作废
 *
 * 登录一次长期不用重登，靠的就是 refresh。
 */
import { memberId } from "./native";

/** 账号域的地址。空的 = 还没配。 */
export function accountBaseUrl(): string {
  try {
    const params = new URLSearchParams(window.location.search);
    const fromUrl = params.get("account");
    if (fromUrl) return fromUrl;
    const saved = window.localStorage.getItem("tc_account_base");
    return saved ?? "";
  } catch {
    return "";
  }
}

/** 开发时把账号域地址记下来，省得每次敲。 */
export function setAccountBaseUrl(url: string) {
  try {
    window.localStorage.setItem("tc_account_base", url);
  } catch {
    /* 隐私模式下写不了，忽略。 */
  }
}

export type AuthReply = {
  access_token: string;
  refresh_token: string;
  expires_in: number;
  account: { id: string; phone?: string; nickname?: string };
  device: { id: string };
};

export type AuthResult =
  | { ok: true; reply: AuthReply }
  | { ok: false; code: string; detail: string };

async function post(path: string, body: unknown, token?: string): Promise<AuthResult> {
  const base = accountBaseUrl();
  if (!base) {
    return { ok: false, code: "not_configured", detail: "还没配置账号服务器地址" };
  }
  try {
    const res = await fetch(`${base}${path}`, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        ...(token ? { authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(body),
    });
    const text = await res.text();
    const data = text ? JSON.parse(text) : {};
    if (!res.ok) {
      return {
        ok: false,
        code: String(data?.error_code ?? `http_${res.status}`),
        detail: String(data?.error_detail ?? "登录失败"),
      };
    }
    return { ok: true, reply: data as AuthReply };
  } catch (err) {
    return {
      ok: false,
      code: "network",
      detail: `连不上账号服务器：${(err as Error).message}`,
    };
  }
}

export async function login(phone: string, password: string): Promise<AuthResult> {
  const mid = await memberId();
  if (!mid) {
    return { ok: false, code: "no_device", detail: "设备域还没起来，稍后再试" };
  }
  return post("/v1/auth/login", {
    phone,
    password,
    member_id: mid,
    platform: "android",
  });
}

export async function register(
  phone: string,
  password: string,
  nickname: string,
): Promise<AuthResult> {
  const mid = await memberId();
  if (!mid) {
    return { ok: false, code: "no_device", detail: "设备域还没起来，稍后再试" };
  }
  const r = await post("/v1/auth/register", {
    phone,
    password,
    member_id: mid,
    platform: "android",
  });
  // 昵称不进契约（契约里 register 只要 phone/password/member_id/platform），
  // 但产品上要显示，所以单独发一次更新；失败不影响注册本身。
  if (r.ok && nickname.trim()) {
    try {
      await post("/v1/account/nickname", {
        nickname: nickname.trim(),
        member_id: mid,
      }, r.reply.access_token);
    } catch {
      /* 昵称是锦上添花。 */
    }
  }
  return r;
}

/** 令牌存哪。 */
export function saveTokens(reply: AuthReply) {
  try {
    window.localStorage.setItem("tc_access_token", reply.access_token);
    window.localStorage.setItem("tc_refresh_token", reply.refresh_token);
  } catch {
    /* 存不了就退化成「每次都要登」。 */
  }
}

export function accessToken(): string {
  try {
    return window.localStorage.getItem("tc_access_token") ?? "";
  } catch {
    return "";
  }
}
