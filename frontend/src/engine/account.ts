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
 * - `access_token`：短期（默认 15 分钟），每个请求都带
 * - `refresh_token`：长期（默认 90 天），**每次刷新都会轮换**，旧的作废
 *
 * 「登录一次长期不用重登」靠的就是 refresh。
 *
 * ## 过期了怎么办
 *
 * access_token 到期时服务端回 401。这里自动：
 * 拿 refresh 换新的 -> 重放一次原请求。
 * 多个请求同时过期只刷一次——refresh 本身会轮换，并发刷新会互相作废。
 */
import { memberId } from "./native";

/**
 * 测试阶段的默认账号域地址。
 *
 * 为什么给默认值：
 *     开源项目最终是各自部署服务器，但**测试阶段**每次开机都手敲一遍
 *     地址太蠢了。先给一个能用的默认值，用户想改随时改。
 *
 * 真机上 127.0.0.1 指的是**手机自己**——
 *     电脑上跑着账号域时，用 `adb reverse tcp:8099 tcp:8099`
 *     把手机的 8099 端口转回电脑，这样这个默认地址就直接能用。
 */
export const DEFAULT_ACCOUNT_BASE = "http://127.0.0.1:8099";

/** 账号域的地址。没配过就用默认值。 */
export function accountBaseUrl(): string {
  try {
    const params = new URLSearchParams(window.location.search);
    const fromUrl = params.get("account");
    if (fromUrl) return fromUrl;
    const stored = window.localStorage.getItem("tc_account_base");
    // 「存过但等于没存」跟「没存」是一回事。
    // （`??` 只挡 null/undefined，挡不住空串。）
    return stored && stored.trim() ? stored.trim() : DEFAULT_ACCOUNT_BASE;
  } catch {
    return DEFAULT_ACCOUNT_BASE;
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

/**
 * 测试账号服务器通不通。
 *
 * 用 `/v1/health`——它是**公开端点**（不要令牌），
 * 正好用来验「地址对不对、服务器在不在、手机能不能连上」。
 */
export async function testAccountServer(
  base: string,
): Promise<{ ok: boolean; detail: string }> {
  const addr = (base || "").trim().replace(/\/+$/, "");
  if (!addr) {
    return { ok: false, detail: "还没填账号服务器地址" };
  }
  const started = Date.now();
  try {
    const res = await fetch(`${addr}/v1/health`, { method: "GET" });
    const text = await res.text();
    let data: any = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      /* 不是 JSON——下面按状态码报。 */
    }
    if (!res.ok) {
      return {
        ok: false,
        detail: `连上了，但回的是 HTTP ${res.status}${
          data?.error_detail ? `（${data.error_detail}）` : ""
        }`,
      };
    }
    const ms = Date.now() - started;
    return {
      ok: true,
      detail: `通了 · 契约 ${data?.contract_version ?? "?"} · ${ms}ms`,
    };
  } catch (err) {
    return { ok: false, detail: `连不上：${(err as Error).message}` };
  }
}

/**
 * 连不上本地地址时，补一句**怎么办**。
 *
 * 手机上的 127.0.0.1 指的是手机自己。测试阶段账号域跑在电脑上，
 * 手机要靠 `adb reverse tcp:8099 tcp:8099` 才连得到。
 * 这一步 USB 一抖就掉——不写出来，用户会一直以为是自己地址填错了。
 */
export function connectionHint(base: string): string {
  const addr = (base || "").trim();
  if (!/(^https?:\/\/)?(127\.0\.0\.1|localhost)(:|\/|$)/i.test(addr)) {
    return "";
  }
  return "手机上的 127.0.0.1 指的是手机自己。电脑上跑着账号域时，"
    + "要先执行 adb reverse tcp:8099 tcp:8099";
}

export type AuthReply = {
  access_token: string;
  refresh_token: string;
  expires_in: number;
  account: { id: string; phone?: string; nickname?: string };
  device: { id: string; display_name?: string };
};

export type AuthResult =
  | { ok: true; reply: AuthReply }
  | { ok: false; code: string; detail: string };

// ---------------- 令牌存哪 ----------------

const KEY_ACCESS = "tc_access_token";
const KEY_REFRESH = "tc_refresh_token";

function readToken(key: string): string {
  try {
    return window.localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function writeTokens(access: string, refresh: string) {
  try {
    window.localStorage.setItem(KEY_ACCESS, access);
    window.localStorage.setItem(KEY_REFRESH, refresh);
  } catch {
    /* 存不了就退化成「每次都要登」。 */
  }
}

export function accessToken(): string {
  return readToken(KEY_ACCESS);
}

export function refreshToken(): string {
  return readToken(KEY_REFRESH);
}

export function isLoggedIn(): boolean {
  return !!readToken(KEY_ACCESS);
}

export function saveTokens(reply: AuthReply) {
  writeTokens(reply.access_token, reply.refresh_token);
}

export function clearTokens() {
  try {
    window.localStorage.removeItem(KEY_ACCESS);
    window.localStorage.removeItem(KEY_REFRESH);
  } catch {
    /* 忽略。 */
  }
}

// ---------------- 请求 ----------------

type Reply = { status: number; data: any };

async function raw(
  path: string,
  method: string,
  body: unknown,
  token: string,
): Promise<Reply> {
  const base = accountBaseUrl();
  if (!base) {
    return {
      status: 0,
      data: { error_code: "not_configured", error_detail: "还没配置账号服务器地址" },
    };
  }
  try {
    const res = await fetch(`${base}${path}`, {
      method,
      headers: {
        "content-type": "application/json",
        ...(token ? { authorization: `Bearer ${token}` } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await res.text();
    let data: any = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { error_detail: text.slice(0, 200) };
    }
    return { status: res.status, data };
  } catch (err) {
    const hint = connectionHint(base);
    return {
      status: 0,
      data: {
        error_code: "network",
        error_detail:
          `连不上账号服务器：${(err as Error).message}` +
          (hint ? `。${hint}` : ""),
      },
    };
  }
}

/** 正在进行的刷新。并发请求共用同一个——refresh 会轮换，并发刷会互相作废。 */
let refreshing: Promise<boolean> | null = null;

async function doRefresh(): Promise<boolean> {
  if (refreshing) return refreshing;
  const rt = refreshToken();
  if (!rt) return false;
  refreshing = (async () => {
    const r = await raw("/v1/auth/refresh", "POST", { refresh_token: rt }, "");
    if (r.status === 200 && r.data?.access_token) {
      writeTokens(r.data.access_token, r.data.refresh_token ?? "");
      return true;
    }
    return false;
  })();
  try {
    return await refreshing;
  } finally {
    refreshing = null;
  }
}

/**
 * 带令牌请求；401 时自动刷新并重放一次。
 *
 * 返回 { ok, data, status }。ok=false 时 data 里有 error_code / error_detail。
 */
export async function callAccount(
  path: string,
  options: { method?: string; body?: unknown; auth?: boolean } = {},
): Promise<{ ok: boolean; data: any; status: number }> {
  const method = options.method ?? "GET";
  const auth = options.auth !== false;
  let r = await raw(path, method, options.body, auth ? accessToken() : "");

  if (r.status === 401 && auth && refreshToken()) {
    if (await doRefresh()) {
      r = await raw(path, method, options.body, accessToken());
    }
  }
  return { ok: r.status >= 200 && r.status < 300, data: r.data, status: r.status };
}

function toResult(r: { ok: boolean; data: any }): AuthResult {
  if (r.ok) return { ok: true, reply: r.data as AuthReply };
  return {
    ok: false,
    code: String(r.data?.error_code ?? "unknown"),
    detail: String(r.data?.error_detail ?? "登录失败"),
  };
}

// ---------------- 登录 / 注册 / 登出 ----------------

export async function login(phone: string, password: string): Promise<AuthResult> {
  const mid = await memberId();
  if (!mid) {
    return { ok: false, code: "no_device", detail: "设备域还没起来，稍后再试" };
  }
  const r = await callAccount("/v1/auth/login", {
    method: "POST",
    body: { phone, password, member_id: mid, platform: "android" },
    auth: false,
  });
  if (r.ok) saveTokens(r.data as AuthReply);
  return toResult(r);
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
  const r = await callAccount("/v1/auth/register", {
    method: "POST",
    body: { phone, password, member_id: mid, platform: "android" },
    auth: false,
  });
  if (!r.ok) return toResult(r);

  // **先存令牌**——下面设昵称要用它。
  // 顺序反了的话这里会 401（令牌还没落到本地）。
  saveTokens(r.data as AuthReply);

  // 昵称单独设一次（注册接口不收昵称）。
  // 失败不影响注册本身——昵称是锦上添花。
  if (nickname.trim()) {
    await callAccount("/v1/me/profile", {
      method: "PUT",
      body: { display_name: nickname.trim() },
    });
  }
  return toResult(r);
}

export async function logout(): Promise<void> {
  const rt = refreshToken();
  if (rt) {
    await callAccount("/v1/auth/logout", { method: "POST", body: { refresh_token: rt } });
  }
  clearTokens();
}

/** 账号信息（含昵称）。 */
export async function me(): Promise<{ id: string; nickname?: string } | null> {
  const r = await callAccount("/v1/me");
  if (!r.ok) return null;
  return r.data as { id: string; nickname?: string };
}

/** 改昵称。 */
export async function setNickname(displayName: string): Promise<boolean> {
  const r = await callAccount("/v1/me/profile", {
    method: "PUT",
    body: { display_name: displayName },
  });
  return r.ok;
}
