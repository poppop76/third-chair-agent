import type { Card, CitedRef, TraceReply } from "./types";

/**
 * 演示数据。
 *
 * 引擎（设备域）还没接上时，界面靠这份数据照常跑、照常看。
 * 接上以后走 EngineClient，这些就只是「首屏占位」。
 */

export type MockMessage = {
  id: string;
  side: "me" | "her";
  text: string;
  at: string;
  tone: "coral" | "pink" | "cream" | "blue";
  cite?: number;
  traceId?: string;
};

export const MOCK_MESSAGES: MockMessage[] = [
  {
    id: "m1",
    side: "me",
    text: "十点半才下班，地铁上看到他半小时前发了个「睡了」，突然觉得好委屈，但又不想半夜发脾气吵醒他。",
    at: "22:38",
    tone: "coral",
  },
  {
    id: "m2",
    side: "her",
    text: "十点半才坐上回家的电车，夜风一定很凉吧。你不是在怪他早睡，只是忙完一整天打开手机时，很希望能有人接住你那句「我刚下班」。",
    at: "22:39",
    tone: "pink",
    cite: 2,
    traceId: "tr_demo_001",
  },
];

export const MOCK_CARDS: Card[] = [
  {
    id: "card_demo_1",
    type: "hint",
    title: "偷偷告诉他",
    summary:
      "最近想多有点时间在一起，哪怕就是待着不说话也好。这周六想去那家云南菜补补元气。",
    fields: [
      {
        key: "text",
        label: "提醒内容",
        value:
          "最近想多有点时间在一起，哪怕就是待着不说话也好。这周六想去那家云南菜补补元气。",
        editable: true,
      },
    ],
    actions: [
      { id: "confirm", label: "温柔递出", primary: true, executes: true },
      { id: "decline", label: "先留着", primary: false, executes: false },
    ],
    note: "递过去，让他自己想到。",
  },
];

export const MOCK_CITED: CitedRef[] = [
  {
    text: "每次加班晚归如果收到一句「到家告诉我」，心里会踏实很多。",
    file: "memory",
    scope: "shared",
    kind: "fact",
    created_at: "2026-11-18",
  },
  {
    text: "吵架后先各自冷静二十分钟，不翻旧账、不冷战过夜。",
    file: "memory",
    scope: "shared",
    kind: "impression",
    created_at: "2026-11-12",
  },
];

export const MOCK_QUICK_REPLIES = ["好委屈", "好累呀"];

/**
 * 演示用的调用链。
 *
 * 真实形状见 `backend/src/contract/types.ts` 的 TraceReply：
 * 每一轮有推理思维链、工具、token 用量、耗时、状态；
 * 外层有上下文 token、汇总 token、调用次数、费用。
 */
export const MOCK_TRACE: TraceReply = {
  trace_id: "tr_demo_001",
  created_at: "2026-12-05T22:39:03+08:00",
  message: "十点半才下班…",
  rounds: [
    {
      index: 1,
      thinking:
        "用户描述了「看到对方说睡了却不能吵醒」这件事，情绪是委屈但克制。\n" +
        "先查一下之前记过的偏好：她提过加班晚归时，希望有人说一句「到家告诉我」。\n" +
        "再查约定：吵架后先冷静二十分钟，不冷战过夜。\n" +
        "她没直接说要什么，但「希望有人接住」和「记得她说过到家告诉我」这两条能对上——\n" +
        "所以这一轮给的是回应，不是建议。",
      output:
        "十点半才坐上回家的电车，夜风一定很凉吧。你不是在怪他早睡，只是忙完一整天打开手机时，很希望能有人接住你那句「我刚下班」。",
      tools: ["memory.search"],
      usage: {
        purpose: "chat.reply",
        model: "local-engine/assistant",
        prompt_tokens: 1832,
        completion_tokens: 96,
        cost_usd: 0,
      },
      duration_ms: 840,
      status: "ok",
    },
    {
      index: 2,
      thinking:
        "用户话里有一个没说出口的需求：「想让他多陪陪我 / 多说说话」。\n" +
        "这属于**暗示型提醒**：不点名说要什么，只把心意递过去，让对方自己想到。\n" +
        "所以走 hint 通道，kind=soft，标题用「偷偷告诉他」。\n" +
        "措辞要软，不能像在提要求；顺便把周六的云南菜接上——她上次说过想去。",
      output: "最近想多有点时间在一起，哪怕就是待着不说话也好。",
      tools: ["hint.compose"],
      usage: {
        purpose: "hint.soft",
        model: "local-engine/assistant",
        prompt_tokens: 2041,
        completion_tokens: 58,
        cost_usd: 0,
      },
      duration_ms: 612,
      status: "ok",
    },
  ],
  context: { tokens: 3873, turns: 12 },
  totals: {
    prompt_tokens: 3873,
    completion_tokens: 154,
    calls: 2,
    cost_usd: 0,
    priced: false,
  },
};
