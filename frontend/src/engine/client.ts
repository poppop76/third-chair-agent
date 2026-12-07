import type {
  Card,
  ChatReply,
  ConfirmReply,
  Episode,
  InviteReply,
  MapProviderReply,
  ModelConfigView,
  ObservationView,
  TraceReply,
} from "./types";

/**
 * 设备域客户端。
 *
 * ## 地址从哪来
 *
 * 引擎跑在本机（Chaquopy 里），监听 127.0.0.1 的随机端口，
 * 端口和令牌由**原生模块**在引擎起来之后交给 JS（见 native.ts 的 engineConfig）。
 * 拿不到就退到 mock（界面照常能跑、能看）。
 */
export interface EngineConfig {
  baseUrl: string;
  token: string;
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

  /**
   * 话题段（L3）——也就是这段对话的历史。
   *
   * 引擎把每一轮写进 `memories/episodes/private/`，那边是**本机私密层**。
   * 前端把 `turns` 摊平成消息列表就能当对话历史用。
   */
  episodes(user?: string) {
    const q = user ? `?user=${encodeURIComponent(user)}` : "";
    return this.call<{ items: Episode[] }>(`/v1/memory/episodes${q}`);
  }

  /** 模型端点的状态。**永远不返回 Key。** */
  modelConfig() {
    return this.call<ModelConfigView>("/v1/model-config");
  }

  /**
   * 设模型端点（用户填自己的 Key）。
   *
   * 填完**当场生效**，不用重启 App。
   */
  setModelConfig(baseUrl: string, model: string, apiKey: string) {
    return this.call<ModelConfigView>("/v1/model-config", {
      method: "PUT",
      body: JSON.stringify({
        base_url: baseUrl,
        model,
        api_key: apiKey,
      }),
    });
  }

  observation(user?: string) {
    const q = user ? `?user=${encodeURIComponent(user)}` : "";
    return this.call<ObservationView>(`/v1/observation${q}`);
  }

  trace(traceId: string) {
    return this.call<TraceReply>(`/v1/trace/${encodeURIComponent(traceId)}`);
  }

  /**
   * 删掉一条记忆。
   *
   * 引擎侧有 forget（按 content_hash 删），
   * 契约里**还没暴露这个端点**——所以这里可能 404。
   * 记忆是用户自己的东西，能删是底线，这个端点要补上。
   */
  forget(contentHash: string) {
    return this.call<{ ok: boolean }>(`/v1/memory/${encodeURIComponent(contentHash)}`, {
      method: "DELETE",
    });
  }

  /** 生成配对邀请码。 */
  relationInvite(ttlSeconds = 86400) {
    return this.call<InviteReply>("/v1/relation/invite", {
      method: "POST",
      body: JSON.stringify({ ttl_s: ttlSeconds }),
    });
  }

  /** 提示词：用户能改的那部分。 */
  persona() {
    return this.call<{ tone?: string; user?: string; keys?: string[] }>("/v1/persona");
  }

  setPersonaPrompt(tone: string, user?: string) {
    return this.call<{ ok: boolean }>("/v1/persona/prompt", {
      method: "PUT",
      body: JSON.stringify({ tone, user }),
    });
  }

  mapProvider() {
    return this.call<MapProviderReply>("/v1/map-provider");
  }

  setMapProvider(selected: string, routeProvider?: string) {
    return this.call<MapProviderReply>("/v1/map-provider", {
      method: "PUT",
      body: JSON.stringify({ selected, route_provider: routeProvider }),
    });
  }
}
