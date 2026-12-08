/**
 * 原生能力桥（Capacitor 插件）。
 *
 * 浏览器里没有原生层——所有调用都要能安全地退化成「不可用」，
 * 不能让整个界面挂掉。所以每个函数都自己兜住异常。
 *
 * 对应的原生实现：
 *   TCEngine      frontend/android/.../plugins/TCEnginePlugin.java
 *   TCNotify      frontend/android/.../plugins/TCNotifyPlugin.java
 *   TCPermissions frontend/android/.../plugins/TCPermissionsPlugin.java
 */
import { Capacitor, registerPlugin } from "@capacitor/core";

/**
 * 发一条手机系统通知。
 *
 * 用在哪：「有人来连你了」这种需要用户看一眼的事——
 * 通知栏能看见，点进去就到对应页面。
 */
export async function notifySystem(title: string, text: string): Promise<void> {
  if (!isNative()) return;
  try {
    await TCNotify.notify({ title, text });
  } catch {
    /* 发不出去就算了——界面里还有。 */
  }
}

import type { Card } from "./types";

/** 设备域的地址与令牌。 */
export interface EngineConfig {
  baseUrl: string;
  token: string;
}

interface TCEnginePlugin {
  config(): Promise<{
    ready: boolean;
    baseUrl?: string;
    token?: string;
    reason?: string;
  }>;
  /** 这个**进程**起来的时刻（毫秒）。用来分「冷启动」和「从后台回来」。 */
  processInfo(): Promise<{ startedAt: number }>;
}

interface TCNotifyPlugin {
  show(o: {
    cards: {
      id: string;
      type: string;
      title: string;
      summary: string;
      actions: { id: string; label: string; primary: boolean; executes: boolean }[];
    }[];
    baseUrl: string;
    token: string;
  }): Promise<void>;
  cancel(o: { id: string }): Promise<void>;
  cancelAll(): Promise<void>;
  /** 发一条普通通知（不是卡片通知）。 */
  notify(o: { title: string; text: string }): Promise<void>;
}

/** 后台定位采集的状态。 */
export interface LocationStatus {
  /** 前台定位（精确或大致，有一个就行）。 */
  foreground: boolean;
  /** 精确位置。 */
  precise: boolean;
  /** 后台定位（Android 11+ 要单独开「始终允许」）。 */
  background: boolean;
  /** 通知权限（Android 13+ 前台服务要靠它）。 */
  notification: boolean;
  /** 三样都齐了才能后台采集。 */
  can_collect: boolean;
  /** 采集服务是不是在跑。 */
  service_running: boolean;
  /** 现在用哪家定位。 */
  provider: string;
}

interface TCLocationPlugin {
  status(): Promise<LocationStatus>;
  start(o: { provider?: string; intervalMs?: number }): Promise<void>;
  stop(): Promise<void>;
  openBackgroundSettings(): Promise<void>;
  requestIgnoreBatteryOptimizations(): Promise<void>;
}

interface TCPermissionsPlugin {
  check(): Promise<Record<string, string>>;
  request(o: { permission: string }): Promise<
    { granted: boolean; skipped?: string } & Record<string, string>
  >;
  requestBackgroundLocation(): Promise<Record<string, string>>;
}

const TCEngine = registerPlugin<TCEnginePlugin>("TCEngine");
const TCNotify = registerPlugin<TCNotifyPlugin>("TCNotify");
const TCPermissions = registerPlugin<TCPermissionsPlugin>("TCPermissions");
const TCLocation = registerPlugin<TCLocationPlugin>("TCLocation");

/** 现在是不是跑在原生壳里。 */
export function isNative(): boolean {
  try {
    return Capacitor.isNativePlatform();
  } catch {
    return false;
  }
}

/**
 * 拿设备域的地址与令牌。
 *
 * 引擎由 Chaquopy 拉起，监听随机端口、每次生成新令牌，
 * 所以地址只能问原生要，不能写死。
 *
 * 拿不到（引擎没起来 / 不在原生里）就返回 null，
 * 上层据此退回演示数据。
 */
/**
 * 开发通道：浏览器里直连设备域。
 *
 * 真机上的地址是原生侧给的（TCEngine 插件），
 * 但在电脑上开发时没有原生层——这时可以从 URL 参数指定：
 *
 *     http://127.0.0.1:5180/?engine=http://127.0.0.1:54807&token=devtoken
 *
 * 这样不用手机就能把「前端 -> HTTP -> Python 引擎 -> 卡片 -> 确认」
 * 整条链路验一遍——接真机之前就该发现契约上的问题，
 * 而不是等到装机之后才发现。
 *
 * 设备域在电脑上这样起：
 *     python -m tc.plugin.http_api --root . --token devtoken --mock
 */
function devEngineConfig(): EngineConfig | null {
  if (isNative()) return null;
  try {
    const params = new URLSearchParams(window.location.search);
    const baseUrl = params.get("engine");
    if (!baseUrl) return null;
    return { baseUrl, token: params.get("token") ?? "" };
  } catch {
    return null;
  }
}

export async function engineConfig(): Promise<EngineConfig | null> {
  const dev = devEngineConfig();
  if (dev) return dev;
  if (!isNative()) return null;
  // 引擎是后台线程起的（解包 Python 运行时、加载模型），
  // 头几秒问它都会得到「还没就绪」。这里轮询等它。
  //
  // 10 秒还没起来就放弃——那多半是真的出问题了，
  // 一直等着只会让界面卡在「等引擎」而不是给出能用的东西。
  for (let i = 0; i < 20; i++) {
    try {
      const r = await TCEngine.config();
      if (r?.ready && r.baseUrl && r.token) {
        return { baseUrl: r.baseUrl, token: r.token };
      }
    } catch {
      /* 插件还没注册上，或者原生那边在重启引擎。 */
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  return null;
}

/**
 * 本机成员标识。
 *
 * 账号域的登录/注册要带 `member_id`——它是**设备域里的那个身份**。
 * 设备域的 `/v1/health` 会报出来。
 *
 * 设备域还没起来就返回 null：这时候登录没法做（不是「随便填一个」）。
 */
export async function memberId(): Promise<string | null> {
  const cfg = await engineConfig();
  if (!cfg) return null;
  try {
    const res = await fetch(`${cfg.baseUrl}/v1/health`, {
      headers: { authorization: `Bearer ${cfg.token}` },
    });
    const data = (await res.json()) as { member_id?: string };
    return typeof data.member_id === "string" && data.member_id ? data.member_id : null;
  } catch {
    return null;
  }
}

/**
 * 把待确认的卡片变成手机系统提示。
 *
 * 原生那边只在**应用不在前台**时才发——
 * 应用在前台时卡片就在界面上看得见，再发一条纯粹是噪音。
 */
export async function notifyCards(
  cards: Card[],
  baseUrl: string,
  token: string,
): Promise<void> {
  if (!isNative() || cards.length === 0) return;
  try {
    await TCNotify.show({
      cards: cards.map((c) => ({
        id: c.id,
        type: c.type,
        title: c.title,
        summary: c.summary,
        actions: (c.actions ?? []).map((a) => ({
          id: a.id,
          label: a.label,
          primary: !!a.primary,
          executes: !!a.executes,
        })),
      })),
      baseUrl,
      token,
    });
  } catch {
    /* 原生那边还没好——卡片还在界面里，不影响。 */
  }
}

/**
 * 要权限。alias 取值：camera / notifications / location。
 *
 * ## 浏览器里怎么办
 *
 * 浏览器里没有原生插件，但**网页定位是能用的**——
 * 权限归浏览器管。所以这里问一次浏览器的权限状态，
 * 别让「在电脑上开发」这条路直接断掉。
 */
export async function requestPermission(
  alias: "camera" | "notifications" | "location",
): Promise<{ granted: boolean; skipped?: string }> {
  if (!isNative()) {
    if (alias === "location") {
      const state = await browserGeoPermission();
      return { granted: state === "granted" };
    }
    return { granted: false };
  }
  try {
    return await TCPermissions.request({ permission: alias });
  } catch {
    return { granted: false };
  }
}

/** 查权限现状。 */
export async function checkPermissions(): Promise<Record<string, string>> {
  if (!isNative()) {
    const state = await browserGeoPermission();
    return state ? { location: state } : {};
  }
  try {
    return await TCPermissions.check();
  } catch {
    return {};
  }
}

/**
 * 浏览器的定位权限状态。
 *
 * 拿不到就当「有」——因为 `navigator.geolocation` 存在就说明这台设备
 * 有定位能力，而**真正能不能用**是问一次才知道的。
 * 上层问完会自己试定位，失败会给出原因。
 */
async function browserGeoPermission(): Promise<string> {
  try {
    if (typeof navigator === "undefined" || !navigator.geolocation) return "";
    const p = await navigator.permissions?.query({
      name: "geolocation" as PermissionName,
    });
    return p?.state ?? "prompt";
  } catch {
    return "granted";
  }
}

/**
 * 后台定位权限。
 *
 * Android 11 起系统不给弹窗，只能跳设置页让用户手动开，
 * 所以这是一个**独立**的流程，不是 request 的一种。
 */
export async function requestBackgroundLocation(): Promise<void> {
  if (!isNative()) return;
  try {
    await TCPermissions.requestBackgroundLocation();
  } catch {
    /* 用户拒绝或者系统不给开。 */
  }
}

// --------------------------------------------------------------------------
// 后台定位采集
// --------------------------------------------------------------------------

/**
 * 后台定位采集的现状。
 *
 * 不在原生里（浏览器开发）时返回 null —— 那时候没有后台采集这回事，
 * 上层据此只做「一次性定位」，不做「一直记着」。
 */
export async function locationStatus(): Promise<LocationStatus | null> {
  if (!isNative()) return null;
  try {
    return await TCLocation.status();
  } catch {
    return null;
  }
}

/**
 * 起后台采集。
 *
 * ## 为什么要「一直开着」
 *
 * 记录行程本来就需要后台采集——用户不可能一直把 App 开着。
 * 权限是**两半**：
 *   - 前台定位（弹窗）：能拿到位置；
 *   - 后台定位（Android 11+ 跳设置页）：关了 App 还在记。
 *
 * 少了后半截，一退出 App 就不动了。
 *
 * ## 为什么在这里而不是让引擎自己起
 *
 * 前台服务是**系统概念**：要通知、要权限、要用户看得见的常驻条。
 * 放在原生侧，网页层只管「要不要开」。
 */
export async function startBackgroundLocation(
  provider = "system",
  intervalMs = 20_000,
): Promise<boolean> {
  if (!isNative()) return false;
  try {
    await TCLocation.start({ provider, intervalMs });
    return true;
  } catch {
    return false;
  }
}

/** 停掉后台采集（用户不想被记的时候）。 */
export async function stopBackgroundLocation(): Promise<void> {
  if (!isNative()) return;
  try {
    await TCLocation.stop();
  } catch {
    /* 停了就行。 */
  }
}

/**
 * 跳到「本应用的位置权限」设置页。
 *
 * Android 11 起后台定位**不给弹窗**，只能让用户自己进设置里
 * 把「位置信息 -> 权限」改成「始终允许」。
 */
export async function openBackgroundLocationSettings(): Promise<void> {
  if (!isNative()) return;
  try {
    await TCLocation.openBackgroundSettings();
  } catch {
    /* 打不开就算了，界面里已经说了去哪开。 */
  }
}

/**
 * 让系统弹「忽略电池优化」的对话框。
 *
 * 不豁免的话，国产 ROM 几分钟就把采集服务杀了。
 * 失败不报错——只是费电一点，功能不受影响。
 */
export async function requestIgnoreBatteryOptimizations(): Promise<void> {
  if (!isNative()) return;
  try {
    await TCLocation.requestIgnoreBatteryOptimizations();
  } catch {
    /* 不给就算了。 */
  }
}

/**
 * 这个进程是什么时候起来的（毫秒）。
 *
 * 用来分「冷启动」和「从后台回来」——
 * 光靠网页里的标志位分不出来：系统为了省内存会把 Activity 重建，
 * 网页整个重载，内存里的东西就没了。
 */
export async function processStartedAt(): Promise<number> {
  if (!isNative()) return 0;
  try {
    const r = await TCEngine.processInfo();
    return Number(r?.startedAt ?? 0);
  } catch {
    return 0;
  }
}

/**
 * 权限齐了就把后台采集**起起来**。
 *
 * ## 为什么 App 一启动就该记
 *
 * 之前只有打开「地图」页才会起采集服务——
 * 于是用户没用过地图的那半天，**一点轨迹都没有**，
 * 地图上自然什么都没有（「在公司呆了一上午只记了三个点」）。
 *
 * 足迹这种数据本来就该在后台默默记着，用户不该记得去点一下。
 */
export async function ensureBackgroundCollection(): Promise<boolean> {
  const st = await locationStatus();
  if (!st) return false;
  // 三样缺一样都跑不起来：定位、后台定位、通知（前台服务的常驻通知）。
  if (!st.foreground || !st.background || !st.notification) return false;
  if (st.service_running) return true;
  return startBackgroundLocation("system", 20_000);
}
