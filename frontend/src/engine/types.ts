/**
 * 设备域（127.0.0.1 上的 Python 引擎）的契约形状。
 *
 * 与 `backend/contract/tc-api-v1.schema.json` 一一对应——
 * 手写一份 TS 类型，不用代码生成（这个仓库的风格是「尽量零依赖」）。
 * 真相源是 `docs/contract/tc-api-v1.schema.json`，改契约时两边一起改。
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

/**
 * 卡片的两种类型。
 *
 * - `hint`  「给 TA 捎一句话」——传递到对方的提示池
 * - `memory`「记下来」——落进自己的记忆层
 *
 * hint 又分两类（设备域决定标题，前端只渲染）：
 * - soft    暗示型（提醒）：争吵中 AI 识别出的需求 → 标题「偷偷告诉他」
 * - explicit 显示提醒：用户明说「帮我跟他说一声」 → 标题「让他知道」
 */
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

/** 调用链的一轮（一次模型调用）。 */
export type TraceRound = {
  index: number;
  /** 推理思维链。 */
  thinking?: string;
  /** 这一轮的输出。 */
  output?: string;
  /** 这一轮用到的工具。 */
  tools?: string[];
  usage?: {
    purpose?: string;
    model?: string;
    prompt_tokens?: number;
    completion_tokens?: number;
    /** 命中缓存的 token 数——上下文长了以后这个数很关键。 */
    cache_hit_tokens?: number;
    cost_usd?: number;
  };
  duration_ms?: number;
  status?: "ok" | "degraded" | "error";
};

export type TraceReply = {
  trace_id: string;
  created_at?: string;
  message?: string;
  rounds: TraceRound[];
  context?: { tokens?: number; turns?: number };
  totals?: {
    prompt_tokens?: number;
    completion_tokens?: number;
    cache_hit_tokens?: number;
    calls?: number;
    cost_usd?: number;
    priced?: boolean;
  };
};

export type ObservationView = {
  mine?: {
    days?: {
      date: string;
      driving_km?: number;
      outings?: number;
      out_at?: string;
      home_at?: string;
      longest_stay_min?: number;
      stays?: number;
      map?: { segments?: unknown[]; stays?: unknown[] };
    }[];
  };
  shared_with_me?: unknown;
  my_share?: { on: boolean; fields: string[]; all_fields: string[] };
};

export type MapProviderReply = {
  selected: "" | "amap" | "baidu" | "tencent";
  available: ("amap" | "baidu" | "tencent")[];
  route_provider?: "" | "amap" | "baidu" | "tencent";
  native_coordinate_system?: "gcj02" | "bd09";
  updated_at?: string;
};

/** 配对邀请码。 */
export type InviteReply = {
  /** 配对码本身（发给对方）。 */
  code: string;
  /** 可以扫的链接。 */
  uri?: string;
  /** 给用户看的一句话提示。 */
  hint?: string;
  member_id?: string;
  /** 过期时间（Unix 秒）。 */
  expires_at?: number;
};

/**
 * 一个话题段（L3）。
 *
 * 引擎把连续的一轮轮对话按话题切成段存起来。
 * `turns` 就是原始的「谁在什么时候说了什么」——
 * 前端把它摊平成消息列表，就是那段对话的历史。
 */
export interface Episode {
  id: string;
  /** private = 本机私密层。shared = 双方都知道的。 */
  scope: string;
  topic: string;
  session_id: string;
  started_at: string;
  ended_at: string;
  closed_reason: string;
  turns: EpisodeTurn[];
}

export interface EpisodeTurn {
  ts: string;
  role: "user" | "assistant";
  mode: string;
  text: string;
}

/**
 * 模型端点的状态。
 *
 * **永远没有 Key 字段**——引擎那边就不回显。
 * 只说「有没有」，不说「是什么」：这个对象是要给界面显示的，
 * 回显 Key 等于把它摊开给任何能看日志的人。
 */
export interface ModelConfigView {
  /** 端点和 Key 都在 = 配好了。两个都要。 */
  configured: boolean;
  base_url: string;
  model: string;
  /** 保管库里有 Key。 */
  has_key: boolean;
  /** 当前实际在用的。 */
  active_base_url: string;
  active_model: string;
}
