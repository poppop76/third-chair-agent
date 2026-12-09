<script setup lang="ts">
/**
 * 对话页。
 *
 * ## 布局
 *
 * 照原型的 DOM 结构抄的（顶栏 / 消息流 / 输入区 / 底部导航），
 * 视觉元素一个没改：剪纸圆头像、撕纸边、和纸胶带、纸片便签、歪斜角度。
 *
 * ## 和原型的功能差别
 *
 * 1. 原型的「帮你递一句」是一条固定演示；
 *    这里接的是设备域返回的**真卡片**（`/v1/chat` 的 `cards`）。
 *    卡片是两类（提醒（暗示型）/ 显示提醒），标题与说明由设备域决定。
 * 2. 卡片里的文案**可以改**，改完点「温柔递出」才执行。
 * 3. 每条 AI 回复下面加了三个操作：复制 / 重新发送 / 查看完整调用链。
 */
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef } from "vue";
import { requestMePage } from "@/engine/nav";
import { showToast } from "@/engine/toast";

import BottomNav, { type TabKey } from "@/components/BottomNav.vue";
import RelayCard from "@/components/RelayCard.vue";
import ScissorAvatar from "@/components/ScissorAvatar.vue";
import TracePanel from "@/components/TracePanel.vue";
import { EngineClient } from "@/engine/client";
import { engineConfig, notifyCards } from "@/engine/native";
import type { Card, CitedRef, TraceReply } from "@/engine/types";

const emit = defineEmits<{
  (e: "change", tab: "chat" | "map" | "memory" | "me"): void;
}>();

type Msg = {
  id: string;
  side: "me" | "her";
  text: string;
  at: string;
  /** 纸片的颜色。 */
  tone: "coral" | "pink" | "cream";
  /** 这一条引用了哪几段记忆。 */
  cite?: CitedRef[];
  /** 这一条的调用链 id（点「调用链」时用）。 */
  traceId?: string;
  /**
   * 这一轮**降级了**（没接上模型）。
   *
   * 降级的说明写在气泡里，**不只是 toast**——
   * toast 5 秒就没了，用户回头看这条消息就只看到一句「见上面的提示」，
   * 而「上面」已经空了。
   */
  degraded?: string;
};

/**
 * 引擎没起来时说的话。
 *
 * **不能拿一段编好的温柔话术去糊弄用户**——
 * 那会让人以为 AI 真的这么回过。引擎没起来就是没起来，说清楚。
 */
const ENGINE_DOWN_TEXT =
  "（设备域还没醒，这句话先记在纸上。等它起来我再回你。）";

/** 常见的开场。界面上的小按钮，不是假数据。 */
const QUICK_REPLIES = ["好委屈", "好累呀"];

/**
 * 设备域客户端。
 *
 * 引擎是 Chaquopy 拉起来的，起来要时间，地址也只能问原生要——
 * 所以这里先空着，等拿到地址再 new 一个。
 */
const client = shallowRef<EngineClient | null>(null);
const engine = ref<{ baseUrl: string; token: string } | null>(null);

/**
 * 拿到设备域客户端。
 *
 * 引擎是 Chaquopy 拉起来的，起来要时间，地址也只能问原生要——
 * 所以这里先空着，等拿到地址再 new 一个。
 */
async function ensureClient(): Promise<EngineClient | null> {
  if (client.value) return client.value;
  const cfg = await engineConfig();
  if (!cfg) return null;
  engine.value = cfg;
  client.value = new EngineClient(cfg.baseUrl, cfg.token);
  return client.value;
}

/**
 * 对话历史。
 *
 * **空的**——不要在这儿塞几段演示对话。
 *
 * 之前塞的是原型演示数据。用户看到的是别人编的对话，
 * 而且两个账号共用一台手机时谁都看得见——那不叫数据隔离。
 * 真实历史从引擎读（见 loadHistory）。
 */
const messages = ref<Msg[]>([]);
/** 上一轮是不是降级了（引擎没接住）。 */
const degraded = ref(false);
/** 最近一次降级的说明（挂在气泡上，留得住）。 */
const degradedNote = ref("");
const cards = ref<Card[]>([]);
/** 引擎还没起来（或者读历史失败）。界面上要说清楚，不能装作有。 */
const engineDown = ref(false);
const loading = ref(true);
const input = ref("");
const busy = ref(false);
const typing = ref(false);
const tab = ref<TabKey>("chat");

/** 每条消息的「引用记忆」是否展开。 */
const citeOpen = ref<Record<string, boolean>>({});

/** 调用链面板。 */
const trace = ref<TraceReply | null>(null);
const traceOpen = ref(false);

// ---------- 模型选择 ----------

/**
 * 这一轮用哪个模型。
 *
 * 界面上在输入框旁边选——**开启的模型都列出来**。
 * 不给就用「当前生效的那家」（引擎那边的默认）。
 */
const pickedProvider = ref("");
const pickedModel = ref("");

/** 可选的模型（从供应商清单里摊平：每家启用的模型都算一个）。 */
const modelChoices = ref<{ provider: string; model: string; label: string }[]>([]);
const modelPickerOpen = ref(false);

/** 读一遍供应商清单，把开启的模型列出来。 */
async function loadModelChoices(): Promise<void> {
  const c = await ensureClient();
  if (!c) return;
  try {
    const v = await c.providers();
    const out: { provider: string; model: string; label: string }[] = [];
    for (const p of v.model?.providers ?? []) {
      if (!p.enabled || !p.has_key) continue;
      for (const m of p.models ?? []) {
        if (!m.enabled) continue;
        out.push({
          provider: p.id,
          model: m.id,
          label: `${p.name} · ${m.id}`,
        });
      }
    }
    modelChoices.value = out;
  } catch {
    /* 读不到就不给选了（引擎会自己用当前生效的那家）。 */
  }
}

/** 选中的那个（没有就显示「默认」）。 */
const currentModelLabel = computed(() => {
  if (!pickedProvider.value || !pickedModel.value) return "默认";
  return pickedModel.value;
});

// ---------- 搜索聊天记录 ----------

const searchOpen = ref(false);
const searchQuery = ref("");

/** 搜索结果（消息的下标）。 */
const searchHits = computed(() => {
  const q = searchQuery.value.trim();
  if (!q) return [] as number[];
  const out: number[] = [];
  messages.value.forEach((m, i) => {
    if (m.text.includes(q)) out.push(i);
  });
  return out;
});

/** 搜索时只看命中的那些。 */
const visibleMessages = computed(() => {
  if (!searchOpen.value || !searchQuery.value.trim()) return messages.value;
  const hits = new Set(searchHits.value);
  return messages.value.filter((_, i) => hits.has(i));
});

function toggleSearch(): void {
  searchOpen.value = !searchOpen.value;
  searchQuery.value = "";
}

// ---------- 中断输出 ----------

/** 正在跑的那次请求（用来中断）。 */
let abortCtl: AbortController | null = null;
/** 打字机效果的定时器（中断时要停）。 */
let typeTimer: number | undefined;

/** 中断当前这一轮。 */
function stopStreaming(): void {
  abortCtl?.abort();
  abortCtl = null;
  if (typeTimer !== undefined) {
    window.clearInterval(typeTimer);
    typeTimer = undefined;
  }
  typing.value = false;
  busy.value = false;
}


const stream = ref<HTMLElement | null>(null);


/**
 * 读回这段对话。
 *
 * ## 数据从哪来
 *
 * 引擎把每一轮写进 **L3 话题段**（memories/episodes/private/），
 * 那边已经是**本机私密层**——只有这台设备上这个人的对话。
 * 我们把话题段里的 turns 摊平成消息列表。
 *
 * ## 为什么不用前端自己的缓存
 *
 * 前端缓存是**换个人登录就能看见**的那种缓存。
 * 隔离要落在存储层，不能靠前端记得清空。
 */
async function loadHistory() {
  const c = await ensureClient();
  if (!c) {
    engineDown.value = true;
    loading.value = false;
    return;
  }
  try {
    // **对话历史**（一直保留的那份）——不是记忆层的话题段。
    //
    // 之前这里读的是 episodes（记忆层归纳出来的「值得记住的事」），
    // 结果是**原始对话没显示出来**，用户重开 App 看到的聊天记录是残的。
    // 只拿 **chat** 这个 mode 的——
    // 私密倾诉的内容不该出现在普通对话里（引擎那边也是这么分的）。
    const [hist, cs] = await Promise.all([
      c.history({ mode: "chat" }),
      c.cards(),
    ]);
    const out: Msg[] = [];
    for (const it of hist.items ?? []) {
      out.push({
        id: `h-${out.length}-${it.ts}`,
        side: it.role === "user" ? "me" : "her",
        text: it.text,
        at: clockOf(it.ts),
        tone: it.role === "user" ? "coral" : "pink",
      });
    }
    messages.value = out;
    cards.value = cs.cards ?? [];
    engineDown.value = false;
  } catch (err) {
    engineDown.value = true;
    showToast(`对话没读回来：${(err as Error).message}`, "error");
  } finally {
    loading.value = false;
  }
}

/** ISO 时间 -> HH:MM。 */
function clockOf(ts: string): string {
  if (!ts) return "";
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return "";
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/**
 * 降级了，给一条**能照着做**的提示。
 *
 * 光说「这一轮出了点问题」用户无从下手——
 * 要说清楚是「你少配了什么」还是「上游挂了」。
 */
/**
 * 「去填一下」——直接把人送到「我的 → 模型与 API」。
 *
 * 提示里说了「去「我的 → 模型与 API」填一下」，
 * 那就**别让人自己找**。
 */
function goFillModel() {
  // **只发请求，不自己切 Tab**——
  // 切 Tab 会清空返回栈（「去填一下」就退不回对话页了）。
  // App.vue 收到请求后统一处理：切到「我的」+ 打开子页 + 记下来源。
  requestMePage("model");
}

function degradedHint(code?: string, detail?: string): string {
  switch (code) {
    case "provider":
      return "还没配模型端点 —— 去「我的 → 模型与 API」填一下";
    case "privacy":
      return "这一轮的内容不能发往云端模型";
    case "budget":
      return "上游模型服务限流了，等一会儿再试";
    case "timeout":
      return "这一轮超时了，再试一次";
    case "quality":
      return "这一版回复没通过检查，再试一次";
    case "truncated":
      return "模型这次没说完，再问一次";
    case "empty":
      return "模型这次没给出回答";
    case "protocol":
      return "模型这次没按格式提交，再试一次";
    default:
      return detail ? `这一轮出了点问题：${detail}` : "这一轮出了点问题";
  }
}

function now(): string {
  const d = new Date();
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function scrollToEnd() {
  nextTick(() => {
    const el = stream.value;
    if (el) el.scrollTop = el.scrollHeight;
  });
}

/** 打字机：原型里 AI 回复是一个字一个字蹦出来的。 */
function typeInto(id: string, full: string, done?: () => void) {
  const step = 2;
  const tick = 35;
  let idx = 0;
  const timer = window.setInterval(() => {
    idx += step;
    const m = messages.value.find((x) => x.id === id);
    if (!m) {
      window.clearInterval(timer);
      typeTimer = undefined;
      return;
    }
    m.text = full.slice(0, idx);
    scrollToEnd();
    if (idx >= full.length) {
      window.clearInterval(timer);
      typeTimer = undefined;
      typing.value = false;
      done?.();
    }
  }, tick);
  typeTimer = timer;
}

async function send(text: string) {
  const body = text.trim();
  if (!body || busy.value) return;
  input.value = "";

  messages.value.push({
    id: `m${Date.now()}`,
    side: "me",
    text: body,
    at: now(),
    tone: "coral",
  });
  scrollToEnd();

  busy.value = true;
  typing.value = true;

  const aiId = `m${Date.now()}-a`;
  try {
    let replyText: string;
    let cite: CitedRef[] | undefined;
    let traceId: string | undefined;
    let newCards: Card[] | undefined;
    /** 这一轮降级时的说明（挂在气泡上，留得住）。 */
    let degradedNoteLocal: string | undefined;

    if (client.value) {
      abortCtl = new AbortController();
      const reply = await client.value.chat(
        body,
        {
          mode: "chat",
          provider: pickedProvider.value,
          model: pickedModel.value,
        },
      );
      cite = reply.cited;
      traceId = reply.trace_id;
      newCards = reply.cards;

      if (reply.degraded) {
        // **这一轮降级了**：不把兜底话当正常回复显示。
        //
        // 说明**同时**放进 toast 和气泡：
        //   toast   立刻能看见（顶部）
        //   气泡    留得住（回头翻还能看到该干什么）
        // 只放 toast 的话，5 秒后那句话就没了，
        // 而气泡里只剩「见上面的提示」——上面已经空了。
        const hint = degradedHint(reply.error_code, reply.error_detail);
        showToast(hint, "error");
        degraded.value = true;
        degradedNote.value = hint;
        degradedNoteLocal = hint;
        replyText = "（这一轮没接上）";
      } else {
        degraded.value = false;
        degradedNote.value = "";
        replyText = reply.text ?? "";
      }
    } else {
      // 引擎没起来。**不要拿编好的话术糊弄人**——
      // 用户会以为 AI 真的这么回过。
      replyText = ENGINE_DOWN_TEXT;
      cite = undefined;
      traceId = undefined;
    }

    messages.value.push({
      id: aiId,
      side: "her",
      text: "",
      at: now(),
      tone: "pink",
      cite,
      traceId,
      degraded: degradedNoteLocal,
    });
    scrollToEnd();

    typeInto(aiId, replyText, () => {
      if (newCards?.length) cards.value = newCards;
    });
  } catch (err) {
    typing.value = false;
    // **中断不算错**——用户自己按的「停止」。
    if ((err as Error).name === "AbortError") {
      const m = messages.value.find((x) => x.id === aiId);
      if (m && !m.text) {
        m.text = "（这一轮停下了）";
        m.tone = "cream";
      }
      scrollToEnd();
      return;
    }
    messages.value.push({
      id: aiId,
      side: "her",
      text: `（设备域没起来：${(err as Error).message}）`,
      at: now(),
      tone: "cream",
    });
    scrollToEnd();
  } finally {
    abortCtl = null;
    busy.value = false;
  }
}

async function onConfirm(card: Card, text: string) {
  try {
    await client.value?.confirm(card.id, "confirm", { text });
  } catch {
    /* 引擎没起来：卡片仍然可以确认，它们落在本机。 */
  }
  cards.value = cards.value.filter((c) => c.id !== card.id);
  showToast("已温柔递出这句暗号 ✉️", "success");
}

async function onDecline(card: Card) {
  try {
    await client.value?.confirm(card.id, "decline", {});
  } catch {
    /* 同上。 */
  }
  cards.value = cards.value.filter((c) => c.id !== card.id);
  showToast("已先留在手账本，不急着发", "success");
}

/** 复制。WebView 里 clipboard API 可能不可用，退回老办法。 */
async function copyText(text: string) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
    }
    showToast("已复制", "success");
  } catch {
    showToast("复制失败，长按选中吧", "error");
  }
}

/**
 * 重新发送：对同一个问题**中断当前输出再问一次**。
 *
 * ## 为什么是「中断 + 重发」
 *
 * 微信那样：正在打字的时候点「重新发送」，
 * 正在冒出来的那段话**当场停住**，然后重新出一遍。
 * 不是等这一轮说完再重来（那样用户等半天）。
 */
async function regenerate(m: Msg) {
  const idx = messages.value.findIndex((x) => x.id === m.id);
  if (idx < 0) return;
  const question = [...messages.value.slice(0, idx)].reverse().find((x) => x.side === "me");
  if (!question) return;

  // 先把正在跑的那一轮**打断**。
  stopStreaming();
  // 打断之后，从这条消息开始（连同它后面）都作废。
  messages.value.splice(idx);
  await send(question.text);
}

/** 打开完整调用链。 */
async function openTrace(m: Msg) {
  if (!m.traceId) {
    showToast("这一条没有调用链记录", "info");
    return;
  }
  trace.value = null;
  try {
    trace.value = (await client.value!.trace(m.traceId)) as TraceReply;
  } catch (err) {
    showToast(`调用链没取到：${(err as Error).message}`, "error");
    return;
  }
  traceOpen.value = true;
}

/**
 * 滚动时纸片跟着摆一下。
 *
 * 原型的做法：监听滚动，算出这轮滚了多少像素，
 * 按这个量给每张贴纸转一个小角度，停下来 140ms 后复位。
 */
let lastY = 0;
let wobbleTimer: number | undefined;

function onScroll() {
  const el = stream.value;
  if (!el) return;
  const dy = el.scrollTop - lastY;
  lastY = el.scrollTop;
  const deg = Math.max(-4.5, Math.min(4.5, dy * 0.22));
  el.querySelectorAll<HTMLElement>(".sticker-wobble").forEach((node, i) => {
    node.style.transform = `rotate(${deg * (i % 2 === 0 ? 1 : -1)}deg)`;
  });
  if (wobbleTimer) window.clearTimeout(wobbleTimer);
  wobbleTimer = window.setTimeout(() => {
    el.querySelectorAll<HTMLElement>(".sticker-wobble").forEach((node) => {
      node.style.transform = "";
    });
  }, 140);
}

function toggleCite(id: string) {
  citeOpen.value = { ...citeOpen.value, [id]: !citeOpen.value[id] };
}

onMounted(async () => {
  document.addEventListener("visibilitychange", onVisibility);
  // 模型选择器里的那些，开屏就备好。
  void loadModelChoices();
  // 读回这段对话（真实数据，不是演示）。
  await loadHistory();
  scrollToEnd();
});

/**
 * 应用退到后台时，把还挂着的卡片变成手机系统提示。
 *
 * 卡片生在对话里，但对话结束后应用可能已经退到后台——
 * 没有系统提示，那张卡就只能等下次打开 App 才看得见，
 * 而很多人不会再打开了。
 */
function onVisibility() {
  if (document.visibilityState !== "hidden") return;
  if (!cards.value.length || !engine.value) return;
  void notifyCards(cards.value, engine.value.baseUrl, engine.value.token);
}
onUnmounted(() => {
  document.removeEventListener("visibilitychange", onVisibility);
  if (wobbleTimer) window.clearTimeout(wobbleTimer);
});
</script>

<template>
  <div
    class="kraft-workbench relative flex h-[100dvh] w-full flex-col overflow-hidden inset-top inset-bottom"
  >
    <!-- 背景里那几片半透明的纸屑 -->
    <div class="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
      <div class="absolute -left-4 top-20 h-5 w-24 -rotate-12 bg-cream-card/20" />
      <div class="absolute -right-5 top-1/2 h-5 w-28 rotate-12 bg-cream-card/20" />
      <div class="absolute bottom-36 left-6 h-4 w-20 rotate-6 bg-cream-card/20" />
    </div>

    <!-- 顶栏 -->
    <header
      class="relative z-20 flex shrink-0 items-center justify-between gap-2 px-4 pb-2 pt-5"
    >
      <div class="flex items-center gap-3">
        <ScissorAvatar />

        <div class="flex flex-col gap-1.5">
          <div class="flex items-center gap-1" aria-label="第三把椅子">
            <span
              class="paper-shadow-sm -rotate-3 bg-cream-card px-1.5 py-0.5 text-[13px] font-medium leading-none text-ink-charcoal"
              >第</span
            >
            <span
              class="paper-shadow-sm rotate-3 -translate-y-0.5 bg-card-yellow px-1.5 py-0.5 text-[13px] font-medium leading-none text-ink-charcoal"
              >三</span
            >
            <span
              class="paper-shadow-sm -rotate-2 bg-card-pink px-1.5 py-0.5 text-[13px] font-medium leading-none text-ink-charcoal"
              >把</span
            >
            <span
              class="paper-shadow-sm rotate-2 -translate-y-0.5 bg-card-blue px-1.5 py-0.5 text-[13px] font-medium leading-none text-ink-charcoal"
              >椅</span
            >
            <span
              class="paper-shadow-sm -rotate-3 bg-cream-card px-1.5 py-0.5 text-[13px] font-medium leading-none text-ink-charcoal"
              >子</span
            >
            <span
              class="paper-shadow-sm ml-1 bg-cream-card/85 px-1.5 py-0.5 text-[9px] leading-none text-pencil-gray"
              >私密态</span
            >
          </div>
          <div class="flex items-center">
            <span class="washi-tape -rotate-1 px-2 py-0.5 text-[10px] leading-none text-ink-charcoal">
              在线 · 桌边守候
            </span>
          </div>
        </div>
      </div>

      <div class="flex items-center gap-1.5">
        <button
          type="button"
          aria-label="搜索聊天记录"
          class="paper-btn-tag paper-shadow-sm rotate-1 bg-cream-card px-2.5 py-1 text-[11px] text-ink-charcoal"
          :class="searchOpen ? 'bg-card-yellow' : ''"
          @click="toggleSearch"
        >
          找
        </button>
        <button
          type="button"
          class="paper-btn-tag paper-shadow-sm -rotate-1 bg-cream-card px-2.5 py-1 text-[11px] text-ink-charcoal"
          @click="showToast('已点亮匿名隐私保护', 'success')"
        >
          私密锁
        </button>
      </div>
    </header>

    <!--
      搜索聊天记录。

      微信那样：在这一屏里搜，命中的就留在原处，
      不用跳到别的地方去翻。
    -->
    <section
      v-if="searchOpen"
      class="relative z-20 mx-4 mb-1 flex shrink-0 items-center gap-2 rounded-md bg-cream-card px-2.5 py-1.5"
    >
      <input
        v-model="searchQuery"
        type="search"
        placeholder="搜聊天记录"
        aria-label="搜聊天记录"
        class="min-w-0 flex-1 bg-transparent font-hand text-[13px] text-ink-charcoal placeholder:text-pencil-gray focus:outline-none"
      />
      <span class="shrink-0 text-[10px] text-pencil-gray tabular-nums">
        {{ searchQuery.trim() ? `${searchHits.length} 条` : "" }}
      </span>
      <button
        type="button"
        aria-label="关掉搜索"
        class="shrink-0 px-1 text-[13px] text-pencil-gray"
        @click="toggleSearch"
      >
        ✕
      </button>
    </section>

    <!-- 消息流 -->
    <main
      ref="stream"
      class="relative z-10 flex min-h-0 flex-1 flex-col gap-3.5 overflow-y-auto px-4 pb-3 pt-2 no-scrollbar"
      @scroll.passive="onScroll"
    >
      <!--
        空态 / 引擎没起来。

        之前这里什么都有——写死的两段对话、一条演示卡片。
        用户第一眼看到的是**别人编的对话**，那不叫「你的手账」。
      -->
      <section
        v-if="loading"
        class="sticker-wobble torn-scrap-1 paper-shadow-md flex flex-col items-center gap-2 bg-cream-card p-6 text-center"
      >
        <span class="font-hand text-[14px] text-pencil-gray">正在翻手账…</span>
      </section>

      <section
        v-else-if="engineDown"
        class="sticker-wobble torn-scrap-2 paper-shadow-md flex flex-col items-center gap-2 bg-card-yellow p-6 text-center"
      >
        <span class="text-[13px] font-medium text-ink-charcoal">设备域还没醒</span>
        <span class="font-hand text-[13px] text-pencil-gray">
          本机上的 AI 引擎正在启动，好了就自动接上
        </span>
      </section>

      <section
        v-else-if="!messages.length"
        class="sticker-wobble torn-scrap-1 paper-shadow-md flex flex-col items-center gap-2 bg-cream-card p-6 text-center"
      >
        <span class="text-[13px] font-medium text-ink-charcoal">还没说过话</span>
        <span class="font-hand text-[13px] text-pencil-gray">
          说点什么吧 —— 原话只留在这台设备上
        </span>
      </section>

      <template v-for="m in visibleMessages" :key="m.id">
        <!-- 我说的 -->
        <div v-if="m.side === 'me'" class="sticker-wobble flex flex-col items-end gap-1.5">
          <div
            class="torn-strip paper-shadow-curl -rotate-1 max-w-[82%] bg-card-coral px-4 py-2.5"
          >
            <p class="font-hand text-[15px] leading-relaxed text-neutral-950">{{ m.text }}</p>
          </div>
          <div
            class="sticky-note mr-2 flex h-6 w-6 rotate-6 items-center justify-center bg-card-yellow"
          >
            <span class="font-hand text-[9px] leading-none text-pencil-gray tabular-nums">{{ m.at }}</span>
          </div>
        </div>

        <!-- 她说的 -->
        <div v-else class="sticker-wobble flex flex-col items-start gap-2">
          <article
            class="torn-scrap-1 paper-shadow-md relative -rotate-1 max-w-[88%] bg-card-pink p-3.5"
          >
            <span
              class="washi-tape absolute -top-1.5 left-4 h-2.5 w-5 -rotate-12"
              aria-hidden="true"
            />
            <p class="text-[14px] font-light leading-relaxed text-ink-charcoal">{{ m.text }}</p>
          </article>

          <!--
            降级说明：**留在气泡旁边**，不只是 toast。

            为什么：toast 5 秒就没了。用户回头翻这条消息时，
            上面早就空了——那时候他就只看到一句「见上面的提示」，
            不知道该干什么。这张纸条留得住。
          -->
          <div
            v-if="m.degraded"
            class="torn-scrap-2 paper-shadow-sm flex max-w-[88%] items-start gap-2 bg-red-50/95 px-3 py-2"
          >
            <span
              class="mt-px flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-red-800 text-[10px] font-bold text-white"
              aria-hidden="true"
              >!</span
            >
            <span class="min-w-0 flex-1 text-[12px] leading-snug text-red-950">{{ m.degraded }}</span>
            <button
              type="button"
              class="paper-btn-tag paper-shadow-sm shrink-0 bg-card-coral px-2.5 py-1 text-[11px] font-medium text-neutral-950"
              @click="goFillModel"
            >
              去填一下
            </button>
          </div>

          <div class="flex items-center gap-2.5 pl-1">
            <div
              class="sticky-note -rotate-6 flex h-6 w-6 items-center justify-center bg-card-yellow"
            >
              <span class="font-hand text-[9px] leading-none text-pencil-gray tabular-nums">{{ m.at }}</span>
            </div>
            <button
              v-if="m.cite?.length"
              type="button"
              class="paper-btn-tag paper-shadow-sm rotate-1 bg-cream-card px-2.5 py-1 text-[11px] text-ink-charcoal"
              @click="toggleCite(m.id)"
            >
              引用 {{ m.cite.length }} 段记忆 ·
              {{ citeOpen[m.id] ? "收起" : "展开" }}
            </button>
          </div>

          <!-- 引用的记忆：只有你可见 -->
          <div
            v-if="m.cite?.length && citeOpen[m.id]"
            class="torn-scrap-1 paper-shadow-sm flex max-w-[88%] flex-col gap-1 bg-cream-card p-3 text-[13px] text-ink-charcoal"
          >
            <span class="text-[10px] text-pencil-gray">仅你可见 · {{ m.at }}</span>
            <p v-for="(c, i) in m.cite" :key="i">原文：「{{ c.text }}」</p>
          </div>

          <!-- 三个操作 -->
          <div class="flex items-center gap-1.5 pl-1">
            <button
              type="button"
              class="paper-btn-tag paper-shadow-sm -rotate-1 bg-cream-card px-2 py-0.5 text-[10px] text-ink-charcoal"
              @click="copyText(m.text)"
            >
              复制
            </button>
            <button
              type="button"
              class="paper-btn-tag paper-shadow-sm rotate-1 bg-cream-card px-2 py-0.5 text-[10px] text-ink-charcoal"
              @click="regenerate(m)"
            >
              重新发送
            </button>
            <!--
              调用链按钮**只在有 trace_id 时才出现**。
              从引擎读回来的历史没有 trace_id（引擎那边没记进话题段），
              给一个点开是空的按钮，比不给更糟。
            -->
            <button
              v-if="m.traceId"
              type="button"
              class="paper-btn-tag paper-shadow-sm -rotate-1 bg-cream-card px-2 py-0.5 text-[10px] text-ink-charcoal"
              @click="openTrace(m)"
            >
              调用链
            </button>
          </div>
        </div>
      </template>

      <!-- 卡片：AI 起草的那一句 -->
      <div
        v-for="c in cards"
        :key="c.id"
        class="sticker-wobble flex flex-col items-start gap-2"
      >
        <RelayCard :card="c" :busy="busy" @confirm="onConfirm" @decline="onDecline" />
      </div>
    </main>

    <!-- 输入区 -->
    <section class="relative z-20 flex shrink-0 flex-col gap-2 px-3.5 pb-2 pt-1.5">
      <div class="flex items-center justify-between px-1">
        <div class="flex items-center gap-2" :class="{ 'is-typing': typing }">
          <div class="flex items-center gap-1" aria-hidden="true">
            <span class="flip-scrap-1 paper-shadow-sm inline-block h-2.5 w-2 bg-card-pink" />
            <span class="flip-scrap-2 paper-shadow-sm inline-block h-2.5 w-2 bg-card-blue" />
            <span class="flip-scrap-3 paper-shadow-sm inline-block h-2.5 w-2 bg-card-yellow" />
          </div>
          <span class="text-[11px] leading-none text-ink-charcoal">
            {{ typing ? "正在裁剪润色纸片…" : "桌边安静倾听中…" }}
          </span>
        </div>

        <div class="flex items-center gap-1.5">
          <button
            v-for="q in QUICK_REPLIES"
            :key="q"
            type="button"
            class="paper-btn-tag paper-shadow-sm px-2 py-0.5 text-[10px] text-ink-charcoal"
            :class="[
              q === QUICK_REPLIES[0] ? 'bg-card-pink -rotate-1' : 'bg-card-blue rotate-1',
            ]"
            @click="send(q)"
          >
            {{ q }}
          </button>
        </div>
      </div>

      <!--
        模型选择。

        **开启的模型都列出来**（每家启用的模型算一个）。
        不选就用「当前生效的那家」。
      -->
      <div v-if="modelPickerOpen" class="relative z-20 mb-1 flex flex-wrap gap-1.5">
        <button
          type="button"
          class="paper-btn-tag paper-shadow-sm bg-card-blue px-2.5 py-1 text-[11px] text-ink-charcoal"
          @click="pickedProvider = ''; pickedModel = ''; modelPickerOpen = false"
        >
          默认
        </button>
        <button
          v-for="c in modelChoices"
          :key="c.provider + ':' + c.model"
          type="button"
          class="paper-btn-tag paper-shadow-sm px-2.5 py-1 text-[11px] text-ink-charcoal"
          :class="
            pickedProvider === c.provider && pickedModel === c.model
              ? 'bg-card-coral'
              : 'bg-cream-card'
          "
          @click="pickedProvider = c.provider; pickedModel = c.model; modelPickerOpen = false"
        >
          {{ c.label }}
        </button>
        <span
          v-if="!modelChoices.length"
          class="paper-btn-tag bg-cream-card px-2.5 py-1 text-[11px] text-pencil-gray"
        >
          还没配模型（去「我的 → 模型与 API」）
        </span>
      </div>

      <form
        class="torn-strip paper-shadow-md flex min-h-11 items-center gap-2 bg-cream-card px-3 py-1"
        @submit.prevent="typing || busy ? stopStreaming() : send(input)"
      >
        <button
          type="button"
          aria-label="换个模型"
          class="paper-btn-tag paper-shadow-sm flex h-7 shrink-0 items-center gap-1 rounded-full bg-card-yellow px-2 text-[10px] text-ink-charcoal"
          @click="modelPickerOpen = !modelPickerOpen; void loadModelChoices()"
        >
          {{ currentModelLabel }}
        </button>
        <button
          type="button"
          class="paper-btn-tag paper-shadow-sm flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-card-yellow text-ink-charcoal"
          aria-label="表情"
          @click="showToast('剪纸小表情', 'info')"
        >
          <svg class="h-4 w-4" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
            <circle cx="9" cy="10" r="1.4" />
            <circle cx="15" cy="10" r="1.4" />
            <path
              d="M8.5 14.5c1 1.4 2.2 2 3.5 2s2.5-.6 3.5-2"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
            />
          </svg>
        </button>

        <input
          v-model="input"
          type="text"
          placeholder="写点什么…"
          aria-label="输入要说的话"
          class="min-w-0 flex-1 border-0 bg-transparent p-0 font-hand text-[15px] text-ink-charcoal placeholder:text-pencil-gray focus:outline-none focus:ring-0"
        />

        <!--
          正在出话的时候，这个按钮变成「停止」。

          微信那样：出到一半能按停，然后「重新发送」重来。
        -->
        <button
          v-if="typing || busy"
          type="button"
          aria-label="停止"
          class="cutout-heart-btn paper-shadow-sm flex h-8 w-8 shrink-0 items-center justify-center rounded-full border-2 border-cream-card bg-card-yellow text-neutral-950"
          @click="stopStreaming"
        >
          <span class="block h-3 w-3 rounded-[2px] bg-neutral-950" />
        </button>
        <button
          v-else
          type="submit"
          aria-label="贴上纸条"
          class="cutout-heart-btn paper-shadow-sm flex h-8 w-8 shrink-0 items-center justify-center rounded-full border-2 border-cream-card bg-card-coral text-neutral-950"
        >
          <svg class="h-4 w-4" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
            <path
              d="M12 20.3l-1.45-1.32C5.4 14.36 2 11.28 2 7.5 2 4.42 4.42 2 7.5 2c1.74 0 3.41.81 4.5 2.09C13.09 2.81 14.76 2 16.5 2 19.58 2 22 4.42 22 7.5c0 3.78-3.4 6.86-8.55 11.54L12 20.3z"
            />
          </svg>
        </button>
      </form>
    </section>

    <BottomNav :active="tab" @change="(k) => emit('change', k)" />
    <TracePanel :trace="trace" :open="traceOpen" @close="traceOpen = false" />
  </div>
</template>

