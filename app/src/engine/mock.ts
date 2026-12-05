import { Card } from "./types";

/**
 * 演示数据。
 *
 * **什么时候用**：原生模块还没把引擎接上（或者引擎没起来）时，
 * 界面用这一份数据显示——不然每次改样式都要先起 Python。
 *
 * 数据是**照原型抄的**，这样对着原型看的时候差异最小。
 */

export const MOCK_MESSAGES = [
  {
    id: "m1",
    side: "her" as const,
    text: "十点半了，你才回个睡了。",
    at: "22:38",
    tone: "pink" as const,
  },
  {
    id: "m2",
    side: "her" as const,
    text: "今天真的好累啊。",
    at: "22:39",
    tone: "yellow" as const,
  },
];

export const MOCK_CITED = [
  {
    text: "每次加班晚归如果收到一句「到家告诉我」，心里会踏实很多。",
    kind: "fact" as const,
    scope: "private" as const,
  },
];

export const MOCK_CARDS: Card[] = [
  {
    id: "card_demo_1",
    type: "hint",
    title: "偷偷告诉他",
    summary: "最近想多有点时间在一起，哪怕就是待着不说话也好。",
    fields: [
      { key: "text", label: "提醒内容", value: "最近想多有点时间在一起，哪怕就是待着不说话也好。", editable: true },
    ],
    actions: [
      { id: "confirm", label: "温柔递出", primary: true, executes: true },
      { id: "decline", label: "先留着", primary: false, executes: false },
    ],
    note: "递过去，让他自己想到。",
  },
];

export const MOCK_QUICK_REPLIES = ["好委屈", "好累呀"];

export const MOCK_TRIPS = [
  { at: "19:20", km: "1.4", place: "云南菜小馆", note: "上次你说加班太累，想这周六一起去喝热乎乎的菌汤。" },
  { at: "20:05", km: "1.8", place: "银杏木长椅", note: "" },
];

export const MOCK_MEMORIES = [
  { id: "x1", type: "重要约定", at: "11-12", text: "吵架后先各自冷静二十分钟，不翻旧账、不冷战过夜。" },
  { id: "x2", type: "生活习惯", at: "11-18", text: "每次加班晚归如果收到一句「到家告诉我」，心里会踏实很多。" },
];

export const MOCK_PENDING = [
  {
    id: "p1",
    type: "重要约定",
    at: "22:40 对话提取",
    text: "这周六想一起去吃那家云南菜，不希望再临时改期。",
  },
  {
    id: "p2",
    type: "情绪触发点",
    at: "22:38 对话提取",
    text: "加班晚归时如果看到对方只发一句「睡了」，会容易感到落寞。",
  },
];
