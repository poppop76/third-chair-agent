import type {
  Card,
  ChatReply,
  ConfirmReply,
  Episode,
  InviteReply,
  MapProviderReply,
  ModelConfigView,
  ObservationView,
  PersonaListReply,
  PersonaReply,
  ProvidersView,
  PromptsView,
  TraceReply,
  TrackView,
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

  /** 当前性格 + 「用户性格」（AI 归纳的画像）。 */
  persona() {
    return this.call<PersonaReply>("/v1/persona");
  }

  /** 全部可选性格，带各自的原始设定。 */
  personaList() {
    return this.call<PersonaListReply>("/v1/persona/list");
  }

  /** 切换性格预设。认不出的 key 会报错（不静默退回默认）。 */
  setPersona(key: string) {
    return this.call<PersonaReply>("/v1/persona", {
      method: "PUT",
      body: JSON.stringify({ key }),
    });
  }

  /**
   * 系统原来的设定：形象（可改）+ 行为规范（只读）+ 性格的措辞。
   */
  prompts() {
    return this.call<PromptsView>("/v1/prompts");
  }

  /**
   * 改「形象」（它是谁）。空串 = 恢复系统原文。
   *
   * **当场生效**，不用重启 App。
   */
  setPromptsImage(image: string) {
    return this.call<PromptsView>("/v1/prompts", {
      method: "PUT",
      body: JSON.stringify({ image }),
    });
  }

  /**
   * 改提示词。
   *
   * 两个字段是**分开的**：
   *   tone     它**怎么说**
   *   profile  它**怎么理解用户**（AI 归纳的，用户可改）
   *
   * 传空串 = 回到预设自带的。
   */
  setPersonaPrompt(tone: string, profile?: string) {
    return this.call<PersonaReply>("/v1/persona/prompt", {
      method: "PUT",
      body: JSON.stringify({
        tone,
        profile: profile ?? "",
      }),
    });
  }

  // ---------- 供应商 ----------

  /**
   * 供应商清单（模型 + 地图）。
   *
   * **永远不含 Key**——引擎那边就不回显，只说「有没有」。
   */
  providers() {
    return this.call<ProvidersView>("/v1/providers");
  }

  /**
   * 存供应商清单。
   *
   * 只存用户改过的部分：地址、开关、顺序、模型清单。
   */
  saveProviders(
    kind: "model" | "map",
    providers: unknown[],
    active?: string,
  ) {
    return this.call<ProvidersView>("/v1/providers", {
      method: "PUT",
      body: JSON.stringify({ kind, providers, active: active ?? "" }),
    });
  }

  /**
   * 存一把 Key。
   *
   * Key 只进保管库，**不回来**——存完输入框就该清空。
   */
  setProviderKey(
    kind: "model" | "map",
    id: string,
    value: string,
    slot = "",
  ) {
    return this.call<{ ok: boolean; has_key: boolean }>("/v1/providers/keys", {
      method: "POST",
      body: JSON.stringify({ kind, id, slot, value }),
    });
  }

  /** 删一把 Key。 */
  deleteProviderKey(kind: "model" | "map", id: string, slot = "") {
    return this.call<{ ok: boolean; deleted?: boolean }>(
      "/v1/providers/keys",
      {
        method: "DELETE",
        body: JSON.stringify({ kind, id, slot }),
      },
    );
  }

  /**
   * 把某家设为当前生效的。
   *
   * 模型侧**当场生效**——不用重启 App。
   */
  activateProvider(kind: "model" | "map", id: string) {
    return this.call<ProvidersView>("/v1/providers/activate", {
      method: "POST",
      body: JSON.stringify({ kind, id }),
    });
  }

  /** 问供应商要模型清单。 */
  fetchProviderModels(id: string) {
    return this.call<{ models: string[]; count?: number }>(
      `/v1/providers/models?id=${encodeURIComponent(id)}`,
    );
  }

  /** 试一下这家能不能用。 */
  testProvider(kind: "model" | "map", id: string, slot = "") {
    return this.call<{ ok: boolean; model?: string; message?: string }>(
      "/v1/providers/test",
      {
        method: "POST",
        body: JSON.stringify({ kind, id, slot }),
      },
    );
  }

  /**
   * 某一天的原始轨迹（坐标 + 停留 + 行程段）。
   *
   * **原始坐标只在本机**——这个端点只被本机 App 调用。
   */
  observationTrack(date?: string, user?: string) {
    const q = new URLSearchParams();
    if (date) q.set("date", date);
    if (user) q.set("user", user);
    const suffix = q.toString() ? `?${q.toString()}` : "";
    return this.call<TrackView>(`/v1/observation/track${suffix}`);
  }

  // ---------- 约会模式 ----------

  /** 当前进行中的约会模式（没有就是 null）。 */
  dateMode() {
    return this.call<{
      id?: string;
      start?: string;
      minutes?: number;
    } | null>("/v1/date-mode");
  }

  /** 开始一场约会。 */
  startDateMode(partner?: string, minutes = 180) {
    return this.call<{ id?: string; start?: string }>("/v1/date-mode", {
      method: "POST",
      body: JSON.stringify({ partner, minutes }),
    });
  }

  /** 结束这场约会（权限还原要等系统回报）。 */
  endDateMode() {
    return this.call<{ id?: string }>("/v1/date-mode/end", { method: "POST" });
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
