import type {
  Card,
  ChatReply,
  ConfirmReply,
  ObservationView,
  TraceReply,
} from "./types";

/**
 * 设备域客户端。
 *
 * ## 地址从哪来
 *
 * 引擎跑在本机（Chaquopy 里），监听 127.0.0.1 的随机端口，
 * 端口和令牌由**原生模块**在引擎起来之后交给 JS。
 * 拿不到就退到 mock（界面照常能跑、能看）。
 */
export interface EngineConfig {
  baseUrl: string;
  token: string;
}

/**
 * 原生模块给的配置（Chaquopy 接线之后才有）。
 *
 * Capacitor 里通过 `Capacitor.Plugins` 拿；
 * 纯浏览器（vite dev / 桌面预览）里没有这个插件，返回 null 走 mock。
 */
export function nativeEngineConfig(): EngineConfig | null {
  const cap = (globalThis as any).Capacitor;
  const plugin = cap?.Plugins?.TCEngine;
  if (!plugin || typeof plugin.config !== "function") return null;
  try {
    const c = plugin.config();
    if (c && c.baseUrl && c.token) return c as EngineConfig;
  } catch {
    /* 原生那边还没好——退到 mock。 */
  }
  return null;
}

export class EngineClient {
  constructor(
    private readonly baseUrl: string,
    private readonly token: string,
  ) {}

  private async call<T>(path: string, init?: RequestInit): Promise<T> {
    const res = await fetch(`${this.baseUrl}${path}`, {
      ...init,
      headers: {
        "content-type": "application/json",
        authorization: `Bearer ${this.token}`,
        ...(init?.headers ?? {}),
      },
    });
    const text = await res.text();
    const body = text ? JSON.parse(text) : {};
    if (!res.ok) {
      const detail = body?.error_detail ?? `HTTP ${res.status}`;
      throw new Error(detail);
    }
    return body as T;
  }

  health() {
    return this.call<{ ok: boolean; contract_version: string }>("/v1/health");
  }

  chat(message: string, opts?: { user?: string; mode?: string; session_id?: string }) {
    return this.call<ChatReply>("/v1/chat", {
      method: "POST",
      body: JSON.stringify({ message, ...(opts ?? {}) }),
    });
  }

  cards() {
    return this.call<{ cards: Card[]; count?: number }>("/v1/cards");
  }

  confirm(
    id: string,
    action: "confirm" | "decline",
    values?: Record<string, string | null>,
  ) {
    return this.call<ConfirmReply>("/v1/confirm", {
      method: "POST",
      body: JSON.stringify({ id, action, values: values ?? {} }),
    });
  }

  memoryList(limit = 50) {
    return this.call<{ items: unknown[] }>(`/v1/memory/list?limit=${limit}`);
  }

  diary(limit = 50) {
    return this.call<{ items: unknown[] }>(`/v1/memory/diary?limit=${limit}`);
  }

  observation(user?: string) {
    const q = user ? `?user=${encodeURIComponent(user)}` : "";
    return this.call<ObservationView>(`/v1/observation${q}`);
  }

  trace(traceId: string) {
    return this.call<TraceReply>(`/v1/trace/${encodeURIComponent(traceId)}`);
  }
}
