/**
 * 设备域（127.0.0.1 上的 Python 引擎）的契约形状。
 *
 * 与 `backend/contract/tc-api-v1.schema.json` 一一对应——
 * 手写一份 TS 类型，**不用代码生成**：
 * 这个仓库的克制风格是「尽量零依赖」，生成器要装依赖。
 * 代价是「手抄错了不会自动发现」，所以
 * `backend/test/contract-types.test.ts` 会拿真实响应跑一遍。
 */

export type CardField = {
  key: string;
  label: string;
  value: string;
  editable: boolean;
  options?: string[];
};

export type CardAction = {
  id: string;
  label: string;
  primary: boolean;
  executes: boolean;
};

export type Card = {
  id: string;
  type: "memory" | "hint";
  title: string;
  summary: string;
  fields: CardField[];
  actions: CardAction[];
  note?: string;
  created_at?: string;
};

export type ChatReply = {
  text: string;
  addressed?: boolean;
  mention_name?: string;
  state?: "neutral" | "escalated" | "withdrawn";
  wants_continue?: boolean;
  tools_used?: string[];
  wrote?: MemoryItem[];
  pending?: PendingMemory[];
  cards?: Card[];
  cited?: CitedRef[];
  degraded?: boolean;
  error_code?: string;
  error_detail?: string;
  elapsed_ms?: number;
  trace_id?: string;
};

export type MemoryItem = {
  text: string;
  fact_type: string;
  content_hash: string;
  scope: "shared" | "private";
  file?: string;
  score?: number;
  owner?: string | null;
  created_at?: string;
  topic?: string[];
};

export type PendingMemory = {
  id: string;
  text: string;
  detail?: string;
  scope: "shared" | "private";
  fact_type: string;
  level?: string | null;
  relay_text?: string;
  created_at?: string;
};

export type CitedRef = {
  text: string;
  file?: string;
  scope: "shared" | "private";
  score?: number;
  kind: "fact" | "impression" | "episode";
  created_at?: string;
};

export type ConfirmReply = {
  written: MemoryItem[];
  executed?: boolean;
  delivered?: boolean;
  carry_id?: string;
  reason?: string;
  trace_id?: string;
};

export type TraceRound = {
  index: number;
  thinking?: string;
  output?: string;
  tools?: string[];
  usage?: { purpose?: string; model?: string; prompt_tokens?: number; completion_tokens?: number; cost_usd?: number };
  duration_ms?: number;
  status?: "ok" | "degraded" | "error";
};

export type TraceReply = {
  trace_id: string;
  created_at?: string;
  message?: string;
  rounds: TraceRound[];
  context?: { tokens?: number; turns?: number };
  totals?: { prompt_tokens?: number; completion_tokens?: number; calls?: number; cost_usd?: number; priced?: boolean };
};

export type MapProviderReply = {
  selected: "" | "amap" | "baidu" | "tencent";
  available: ("amap" | "baidu" | "tencent")[];
  route_provider?: "" | "amap" | "baidu" | "tencent";
  native_coordinate_system?: "gcj02" | "bd09";
  updated_at?: string;
};

export type ObservationView = {
  mine?: { days?: { date: string; driving_km?: number; outings?: number; out_at?: string; home_at?: string; longest_stay_min?: number; stays?: number; map?: { segments?: unknown[]; stays?: unknown[] } }[] };
  shared_with_me?: unknown;
  my_share?: { on: boolean; fields: string[]; all_fields: string[] };
};
