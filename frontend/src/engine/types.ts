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

// --------------------------------------------------------------------------
// 供应商（模型 / 地图）
// --------------------------------------------------------------------------

/** 供应商下的一个模型。 */
export interface ProviderModelView {
  /** 模型名，比如 deepseek-chat。 */
  id: string;
  /** 这一项用不用。关掉的不会被选中。 */
  enabled: boolean;
}

/**
 * 一个模型供应商。
 *
 * **没有 Key 字段**——引擎那边就不回显，只说「有没有」。
 */
export interface ModelProviderView {
  id: string;
  name: string;
  /** OpenAI 兼容接口地址。 */
  base_url: string;
  /** 一句提醒（这家的坑、适合什么）。 */
  note?: string;
  enabled: boolean;
  /** 排序。小的在前。 */
  order: number;
  models: ProviderModelView[];
  /** 保管库里有 Key。 */
  has_key: boolean;
  /** 是不是内置清单里的一家。 */
  catalog?: boolean;
}

/** 对话历史里的一条。 */
export interface HistoryItem {
  ts: string;
  role: "user" | "assistant";
  mode?: string;
  text: string;
}

/** 一个会话（微信那样，一段一段的）。 */
export interface SessionItem {
  id: string;
  started_at?: string;
  updated_at?: string;
  turns?: number;
}

/** 地图供应商的一把 key（槽位）。 */
export interface MapProviderSlotView {
  /** 槽位名：android / web / js / js_security。 */
  slot: string;
  title: string;
  /** 去哪儿申请、填哪种 key。 */
  hint?: string;
  /** 选填（填不填都能跑）。 */
  optional?: boolean;
  has_key: boolean;
}

/** 一个地图供应商。 */
export interface MapProviderEntryView {
  id: string;
  name: string;
  note?: string;
  enabled: boolean;
  order: number;
  slots: MapProviderSlotView[];
}

/** 一组供应商（模型那边 / 地图那边）。 */
export interface ProviderGroup<T> {
  /** 当前生效的那家。空串 = 还没选。 */
  active: string;
  providers: T[];
}

/** 供应商清单。 */
export interface ProvidersView {
  model: ProviderGroup<ModelProviderView>;
  map: ProviderGroup<MapProviderEntryView>;
}

// --------------------------------------------------------------------------
// 原始轨迹
// --------------------------------------------------------------------------

/** 一个采集到的定位点（已经归一成 GCJ-02）。 */
export interface TrackPoint {
  ts: string;
  lng: number;
  lat: number;
  accuracy_m?: number;
  speed_mps?: number;
  provider?: string;
}

/**
 * 一次停留。
 *
 * 阈值：150 米内待够 **8 分钟**。
 */
export interface TrackStay {
  start: string;
  end: string;
  minutes: number;
  lng: number;
  lat: number;
  anchor?: string;
  confidence?: "normal" | "low";
  /**
   * place     = 到过的地方（待够引擎那边的门槛，20 分钟）
   * temporary = 临时停留（8~20 分钟：等人、等红灯、临时有事耽搁）
   *
   * 引擎给的口径，界面照着用，**不自己再写一个阈值**。
   */
  kind?: "place" | "temporary";
}

/**
 * 一段行程（移动段）。
 *
 * 阈值：移动至少 **200 米**、且至少 **1 分钟**。
 * 出行方式按 85 百分位速度判定（<7 走路 / 7~20 骑车 / >=20 开车）。
 */
export interface TrackTrip {
  start: string;
  end: string;
  minutes: number;
  distance_m: number;
  mode: "walk" | "bike" | "car" | "unknown";
  mode_confidence?: number;
  /** 是不是估算的（点不够时退化出来的）。 */
  estimated?: boolean;
  from_anchor?: string;
  to_anchor?: string;
  /** 这一段的坐标序列。 */
  path: [number, number][];
}

/** 某一天的原始轨迹。 */
export interface TrackView {
  date: string;
  points: TrackPoint[];
  stays: TrackStay[];
  trips: TrackTrip[];
}

/**
 * 性格（陪伴官的设定）。
 *
 * `tone` 是**可编辑的那部分**（它怎么说话）。
 * `default_tone` 是预设**原本**的措辞——用户改的是它的副本，
 * 界面上要把两者摆出来，用户才知道自己改的是哪一段。
 *
 * `guard`（安全边界）**不给**——那是产品底线，不是提示词。
 */
export interface PersonaReply {
  key: string;
  name: string;
  desc?: string;
  /** 生效中的措辞（用户改过就是用户的）。 */
  tone: string;
  /** 预设原本的措辞。 */
  default_tone?: string;
  max_sentences?: number;
  ask_followup?: boolean;
  emoji?: boolean;
  sharp?: boolean;
  /** 「用户性格」——AI 归纳出来的对用户的印象，用户可改。 */
  profile?: string;
}

/** 全部可选性格。 */
export interface PersonaListReply {
  personas: PersonaReply[];
}

/**
 * 系统原来的设定。
 *
 * `image`（形象）是**用户的东西**——「我的第三把椅子是谁」该由用户说了算。
 * `rules`（行为规范）**只读**：它写的是怎么处理危机、记忆的边界、
 * 输出格式，改坏了不是「AI 说话怪一点」，是功能坏了。
 */
export interface PromptsView {
  /** 形象（它是谁）。用户改过就是改过的那份。 */
  image: string;
  /** 系统原文（形象）。 */
  image_default: string;
  /** 用户改过没有。 */
  image_edited: boolean;
  /** 行为规范（产品级契约）。只读。 */
  rules: string;
  /** 一直是 false——留着是为了界面上能说清楚「为什么这个不能改」。 */
  rules_editable: boolean;
  /** 性格的措辞（当前生效的）。 */
  persona_tone: string;
  /** 性格预设**原本**的措辞。 */
  persona_default_tone: string;
}
