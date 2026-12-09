// -*- coding: utf-8 -*-
// 契约的 TypeScript 侧形状。
//
// 这些类型是**手写**的，不是从 schema 生成的——
// 生成器要装依赖，而这份仓库的规矩是尽量零依赖。
// 代价是「手抄错了不会自动发现」，所以：
//   test/contract-types.test.ts 会拿真实响应跑一遍，
//   逐字段对着 schema 校验，抄错就会红。
//
// 真正拦人的是 validate.ts：**运行时**按 schema 校验，
// 类型只是给开发者看的提示。

export type Scope = "shared" | "private";
export type VisibilityLevel = "private" | "shared";
export type Mode = "chat" | "private" | "mediation";
export type FactType = "约定" | "计划" | "纪念日" | "偏好" | "事件" | "情绪";

export const FACT_TYPES: readonly FactType[] = [
  "约定",
  "计划",
  "纪念日",
  "偏好",
  "事件",
  "情绪",
];

/**
 * 成员标识：`u_` + 10 位 hex。
 *
 * 不是「A 方 / B 方」——那是 v4.9 之前的概念。
 * 两个人之间靠邀请码或二维码匹配绑定，各拿各的成员标识。
 */
export const MEMBER_ID_PATTERN = /^u_[0-9a-f]{10}$/;

export type ErrorCode =
  | "degraded"
  | "timeout"
  | "budget"
  | "privacy"
  | "provider"
  | "internal"
  | "protocol"
  | "quality"
  | "truncated"
  | "empty";

export const ERROR_CODES: readonly ErrorCode[] = [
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

export interface MemoryItem {
  text: string;
  fact_type: FactType;
  content_hash: string;
  scope: Scope;
  file?: string;
  key?: string;
  score?: number;
  owner?: string | null;
  mentions?: number;
  mentioned_at?: string[];
  created_at?: string;
  last_updated?: string;
  topic?: string[];
  confirmed?: boolean;
  line_start?: number;
}

export interface PendingMemory {
  /** 卡片 id。宿主回执时带着它。 */
  id: string;
  text: string;
  detail?: string;
  scope: Scope;
  fact_type: FactType;
  level?: VisibilityLevel | null;
  relay_text?: string;
  created_at?: string;
}

export interface ChatRequest {
  message: string;
  user?: string;
  mode?: Mode;
  session_id?: string;
  history?: { role: "user" | "assistant"; content: string }[];
  trace_id?: string;
  /** 这一轮用哪家供应商（供应商清单里的 id）。 */
  provider?: string;
  /** 这一轮用哪个模型。 */
  model?: string;
}

export interface CardField {
  /** 程序用的名字。用户改完按这个名字回传。 */
  key: string;
  /** 给用户看的名字（「谁能看到」而不是「level」）。 */
  label: string;
  value: string;
  editable: boolean;
  /** 有值 = 这是个选择器，值从里面选。 */
  options?: string[];
}

export interface CardAction {
  id: string;
  label: string;
  primary: boolean;
  /** True = 点下去会真的执行；False = 只是不执行。 */
  executes: boolean;
}

/**
 * 一张待确认的卡。
 *
 * 这个产品里「会改变状态」的动作只有两类：
 *   memory  记一件事 -> 落盘到记忆层（层由 AI 侧裁决）
 *   hint    给另一半的一句提醒 -> 写本地转达账本 + 投递到对方提示池
 * 两类都要人点头才执行，所以共用一套卡机制。
 *
 * 以后加新卡型（日程 / 共享定位请求 / 约会邀请）只加服务端定义，
 * 契约和宿主都不用改。
 */
export interface Card {
  id: string;
  type: "memory" | "hint";
  title: string;
  summary: string;
  fields: CardField[];
  actions: CardAction[];
  /** 给人看的补充说明。「原话留在你这边」这类承诺要显示在卡片上。 */
  note?: string;
  created_at?: string;
}

export interface CitedRef {
  text: string;
  file?: string;
  line_start?: number;
  scope: Scope;
  score?: number;
  confirmed?: boolean;
  /** fact = 事实层；impression = 印象层；episode = 情景层（当时的原话）。 */
  kind: "fact" | "impression" | "episode";
  created_at?: string;
}

export interface ChatReply {
  text: string;
  addressed?: boolean;
  mention_name?: string;
  state?: "neutral" | "escalated" | "withdrawn";
  wants_continue?: boolean;
  addressing_partner?: boolean;
  tools_used?: string[];
  wrote?: MemoryItem[];
  /** 通用卡片。宿主渲染它们，用户逐张确认。 */
  cards?: Card[];
  /** 兼容视图：只有记忆卡的老形状。宿主该读 cards。 */
  pending?: PendingMemory[];
  /** 这一轮引用了哪几条记忆（「引用 N 段记忆 · 展开」用）。 */
  cited?: CitedRef[];
  degraded?: boolean;
  guarded?: boolean;
  guard_reason?: string;
  /** 没有这个字段 = 不是技术故障。空串不算。 */
  error_code?: ErrorCode;
  error_detail?: string;
  cancelled?: boolean;
  crisis?: boolean;
  crisis_kind?: string;
  elapsed_ms?: number;
  trace_id?: string;
}

/** 卡片的回执。一张卡一次回执。 */
export interface ConfirmRequest {
  /** 要回执的卡片 id（来自 ChatReply.cards[].id）。 */
  id: string;
  /** 执行还是不执行。取卡片自己的 action id。 */
  action: "confirm" | "decline";
  /** 用户改过的字段。只传改了的，没传的用卡片上的原值。 */
  values?: Record<string, string | null>;
  user?: string;
  mode?: Mode;
  trace_id?: string;
}

export interface ConfirmReply {
  written: MemoryItem[];
  /** 有没有真的执行。 */
  executed?: boolean;
  /** 有没有投递到对方那边（提醒卡才有）。 */
  delivered?: boolean;
  /** 转达账本里的那条 id（提醒卡才有）。 */
  carry_id?: string;
  reason?: string;
  trace_id?: string;
}

export interface DiaryReply {
  items: MemoryItem[];
  total?: number;
  trace_id?: string;
}

export interface TranslateRequest {
  /** A 方的原话。翻译前双方的话都要收齐。 */
  a_said: string;
  /** B 方的原话。 */
  b_said: string;
  user?: string;
  session_id?: string;
  trace_id?: string;
}

export interface TranslateReply {
  text_for_a: string;
  text_for_b: string;
  degraded: boolean;
  reason?: string;
  attempts?: number;
  trace_id?: string;
}

export interface HealthReply {
  ok: boolean;
  contract_version: string;
  engine_version?: string;
  python?: string;
  storage_root?: string;
  capabilities?: string[];
  /** 本机的成员标识。宿主配对时要用它。 */
  member_id?: string;
}

/** 还没确认的卡片。应用被杀掉之后用户再打开时拉。 */
export interface CardListReply {
  cards: Card[];
  count?: number;
}

/** 一个原始定位点。坐标必须带坐标系——引擎不猜。 */
export interface LocationPoint {
  ts: string;
  lon: number;
  lat: number;
  accuracy_m?: number;
  /** -1 = 未知。 */
  speed_mps?: number;
  /** -1 = 未知。 */
  bearing?: number;
  coord_system?: "gcj02" | "wgs84" | "bd09";
  provider?: string;
  /** 语义锚点（home / work / other…），宿主给的。 */
  anchor?: string;
}

export interface LocationPointBatch {
  points: LocationPoint[];
  /** true = 采集到此为止，还开着的段落也结算掉。 */
  flush?: boolean;
}

export interface LocationIngestReply {
  accepted: number;
  rejected: number;
  pruned?: number;
  buffered?: number;
  /** 这一批新落盘的停留。 */
  stays: Record<string, unknown>[];
  /** 这一批新落盘的行程。 */
  trips: Record<string, unknown>[];
}

/** 一段路的路径规划结果。用时间窗匹配，不用 id。 */
export interface RouteSegment {
  start: string;
  end: string;
  distance_km: number;
  duration_min?: number;
  /** route = 真实路网；estimate = 兜底估算。 */
  source: "route" | "estimate";
  provider?: string;
}

export interface RouteBatch {
  segments: RouteSegment[];
}

export interface RouteApplyReply {
  updated: number;
  unmatched?: number;
  invalid?: number;
  pending?: number;
}

/** 地图供应商的选择与可用性。这里**没有 key**——key 在 APK 里。 */
export interface MapProviderReply {
  selected: "" | "amap" | "baidu" | "tencent";
  available: ("amap" | "baidu" | "tencent")[];
  route_provider?: "" | "amap" | "baidu" | "tencent";
  native_coordinate_system?: "gcj02" | "bd09";
  updated_at?: string;
}

export interface MapProviderSetRequest {
  selected?: "" | "amap" | "baidu" | "tencent";
  available?: ("amap" | "baidu" | "tencent")[];
  route_provider?: "" | "amap" | "baidu" | "tencent";
}

export type StreamEventName = "phase" | "tool" | "delta" | "final" | "error";

/** 一次模型调用的用量。 */
export interface TraceUsage {
  /** 这次调用干什么的：chat / extract / judge / critic / probe … */
  purpose?: string;
  model?: string;
  /** 上行 token。 */
  prompt_tokens?: number;
  /** 下行 token。 */
  completion_tokens?: number;
  cache_hit_tokens?: number;
  cost_usd?: number;
}

export interface TraceRound {
  index: number;
  /**
   * 推理模型的思维链。非推理模型是空串。
   *
   * 思维链是模型的自言自语——要不要全给用户看由产品决定，
   * 这里给全量。
   */
  thinking?: string;
  output?: string;
  tools?: string[];
  usage?: TraceUsage;
  duration_ms?: number;
  status?: "ok" | "degraded" | "error";
}

export interface TraceReply {
  trace_id: string;
  created_at?: string;
  /** 用户的这一句话。 */
  message?: string;
  rounds: TraceRound[];
  /** 下次请求预计。 */
  context?: { tokens?: number; turns?: number };
  totals?: {
    prompt_tokens?: number;
    completion_tokens?: number;
    cache_hit_tokens?: number;
    calls?: number;
    cost_usd?: number;
    /**
     * 费用算得出来吗？没配价格时是 false——
     * 宿主显示「未配置价格」，而不是显示一个假的 $0.00。
     */
    priced?: boolean;
  };
}

export interface StreamEvent {
  event: StreamEventName;
  /** phase / tool 的名字。 */
  name?: string;
  /** delta 的增量正文；progress 的人话也在这个字段。 */
  text?: string;
  /** final 事件的完整回复。 */
  data?: ChatReply;
  code?: ErrorCode;
  detail?: string;
  trace_id?: string;
}
