<script setup lang="ts">
/**
 * 记忆手账页。
 *
 * ## 两块东西
 *
 * 1. **待确认纸片**：AI 从对话里提取的、还没落到记忆里的候选。
 *    「收入手账」= 确认，「撕掉不留」= 丢弃。
 * 2. **已收入的手账记忆**：确认过、真的记住了的那些。
 *
 * ## 隐私
 *
 * 顶部那条「仅你可见」是**标签**，不是开关——
 * 记忆本来就存在本机，不上云。
 */
import { computed, onMounted, onUnmounted, ref } from "vue";

import BottomNav from "@/components/BottomNav.vue";
import ToastHost from "@/components/ToastHost.vue";
import { EngineClient } from "@/engine/client";
import { engineConfig } from "@/engine/native";
import type { Card, MemoryItem } from "@/engine/types";

const emit = defineEmits<{ (e: "change", tab: "chat" | "map" | "memory" | "me"): void }>();

type Pending = {
  id: string;
  /** 分类标签（「重要约定」「情绪触发点」…） */
  kind: string;
  text: string;
  /** 提取时间 */
  at: string;
};

const toast = ref({ message: "", visible: false });
let toastTimer: number | undefined;
function say(message: string) {
  toast.value = { message, visible: true };
  if (toastTimer) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    toast.value = { ...toast.value, visible: false };
  }, 1800);
}

const pending = ref<Pending[]>([]);
const saved = ref<MemoryItem[]>([]);
const cats = ref<string[]>(["全部"]);
const cat = ref("全部");

const visibleSaved = computed(() =>
  cat.value === "全部" ? saved.value : saved.value.filter((m) => m.fact_type === cat.value),
);

let client: EngineClient | null = null;

async function ensureClient(): Promise<EngineClient | null> {
  if (client) return client;
  const cfg = await engineConfig();
  if (!cfg) return null;
  client = new EngineClient(cfg.baseUrl, cfg.token);
  return client;
}

async function load() {
  const c = await ensureClient();
  if (!c) {
    say("设备域还没起来");
    return;
  }
  try {
    const [cards, list] = await Promise.all([c.cards(), c.memoryList()]);
    const items = (cards.cards ?? []) as Card[];
    pending.value = items.map((card) => ({
      id: card.id,
      kind: card.title,
      text:
        card.fields.find((f) => f.key === "text")?.value ?? card.summary,
      at: "对话提取",
    }));
    const mems = (list.items ?? []) as MemoryItem[];
    saved.value = mems;
    cats.value = ["全部", ...new Set(mems.map((m) => m.fact_type).filter(Boolean))];
  } catch (err) {
    say(`记忆没取到：${(err as Error).message}`);
  }
}

/** 收入手账。 */
async function confirmPending(p: Pending) {
  const c = await ensureClient();
  if (!c) return;
  try {
    await c.confirm(p.id, "confirm", {});
    pending.value = pending.value.filter((x) => x.id !== p.id);
    say("已收进手账");
    await load();
  } catch (err) {
    say(`收进去失败：${(err as Error).message}`);
  }
}

/** 撕掉不留。 */
async function discardPending(p: Pending) {
  const c = await ensureClient();
  if (!c) return;
  try {
    await c.confirm(p.id, "decline", {});
    pending.value = pending.value.filter((x) => x.id !== p.id);
    say("已撕掉");
  } catch (err) {
    say(`撕掉失败：${(err as Error).message}`);
  }
}

/**
 * 移除一条已收入的记忆。
 *
 * 引擎侧有 forget（按 content_hash 删），
 * 但契约里**还没暴露这个端点**——所以这里可能失败，
 * 失败时如实说，不假装删掉了。
 */
async function removeSaved(m: MemoryItem) {
  const c = await ensureClient();
  if (!c) return;
  try {
    await c.forget(m.content_hash);
    saved.value = saved.value.filter((x) => x.content_hash !== m.content_hash);
    say("已移除");
  } catch {
    say("删除接口还没开放，先记着");
  }
}

onMounted(() => {
  void load();
});
onUnmounted(() => {
  if (toastTimer) window.clearTimeout(toastTimer);
});
</script>

<template>
  <div class="kraft-workbench relative flex h-[100dvh] w-full flex-col overflow-hidden inset-top inset-bottom">
    <div class="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
      <div class="absolute -left-4 top-20 h-5 w-24 -rotate-12 bg-cream-card/20" />
      <div class="absolute -right-5 bottom-32 h-5 w-28 rotate-12 bg-cream-card/20" />
    </div>

    <header class="relative z-20 flex shrink-0 items-center justify-between gap-2 px-4 pb-2 pt-5">
      <div class="flex items-center gap-1" aria-label="记忆手账">
        <span
          class="paper-shadow-sm -rotate-2 bg-cream-card px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >记</span
        >
        <span
          class="paper-shadow-sm rotate-2 bg-card-pink px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >忆</span
        >
        <span
          class="paper-shadow-sm -rotate-1 bg-card-yellow px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >手</span
        >
        <span
          class="paper-shadow-sm rotate-2 bg-card-blue px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >账</span
        >
      </div>
      <span class="washi-tape rotate-1 px-2 py-0.5 text-[10px] leading-none text-ink-charcoal">
        仅你可见
      </span>
    </header>

    <main class="relative z-10 flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-4 py-2 no-scrollbar">
      <!-- 1. 待确认记忆队列 -->
      <section class="flex flex-col gap-2.5">
        <div class="flex items-center justify-between">
          <h2 class="text-[13px] font-medium text-ink-charcoal">
            待确认纸片（{{ pending.length }}）
          </h2>
          <span class="text-[11px] text-ink-charcoal">确认后才会收入手账</span>
        </div>

        <div class="flex flex-col gap-3">
          <article
            v-for="(p, i) in pending"
            :key="p.id"
            class="sticker-wobble paper-shadow-md relative flex flex-col gap-2 p-3.5"
            :class="[
              i % 2 === 0
                ? 'torn-scrap-1 -rotate-1 bg-card-yellow'
                : 'torn-scrap-2 rotate-1 bg-card-pink',
            ]"
          >
            <span
              class="washi-tape absolute -top-1.5 h-2.5 w-6"
              :class="i % 2 === 0 ? 'left-5 -rotate-12' : 'right-5 rotate-12'"
              aria-hidden="true"
            />
            <div class="flex items-center justify-between gap-2">
              <span
                class="paper-shadow-sm bg-cream-card px-2 py-0.5 text-[10px] font-medium text-ink-charcoal"
                >{{ p.kind }}</span
              >
              <span class="font-hand text-[12px] text-pencil-gray">{{ p.at }}</span>
            </div>
            <p class="text-[13px] font-light leading-relaxed text-ink-charcoal">{{ p.text }}</p>
            <div class="flex items-center justify-end gap-2">
              <button
                type="button"
                class="paper-btn-tag paper-shadow-sm line-through bg-cream-card px-2.5 py-1 text-[11px] text-pencil-gray"
                @click="discardPending(p)"
              >
                撕掉不留
              </button>
              <button
                type="button"
                class="torn-strip paper-shadow-sm bg-card-coral px-3 py-1 text-[11px] font-medium text-neutral-950"
                @click="confirmPending(p)"
              >
                收入手账
              </button>
            </div>
          </article>

          <p v-if="!pending.length" class="px-1 text-[11px] text-pencil-gray">
            没有待确认的纸片了。
          </p>
        </div>
      </section>

      <!-- 2. 已收入记忆 -->
      <section class="flex flex-col gap-2.5 pb-2">
        <div class="flex items-center justify-between gap-2">
          <h2 class="text-[13px] font-medium text-ink-charcoal">已收入的手账记忆</h2>
          <div class="flex items-center gap-1.5">
            <button
              v-for="c in cats"
              :key="c"
              type="button"
              class="paper-btn-tag paper-shadow-sm px-2.5 py-0.5 text-[10px]"
              :class="
                cat === c
                  ? '-rotate-1 bg-card-yellow font-medium text-ink-charcoal'
                  : 'rotate-1 bg-cream-card text-pencil-gray'
              "
              @click="cat = c"
            >
              {{ c }}
            </button>
          </div>
        </div>

        <div class="flex flex-col gap-3">
          <article
            v-for="(m, i) in visibleSaved"
            :key="m.content_hash"
            class="sticker-wobble paper-shadow-md relative flex flex-col gap-1.5 p-3.5"
            :class="[
              i % 2 === 0
                ? 'torn-scrap-1 -rotate-1 bg-card-blue'
                : 'torn-scrap-2 rotate-1 bg-cream-card',
            ]"
          >
            <div class="flex items-center justify-between gap-2">
              <span
                class="paper-shadow-sm px-2 py-0.5 text-[10px] font-medium text-ink-charcoal"
                :class="i % 2 === 0 ? 'bg-cream-card' : 'bg-card-yellow'"
                >{{ m.fact_type }}<span v-if="m.created_at"> · {{ m.created_at.slice(5, 10) }}</span></span
              >
              <button
                type="button"
                class="paper-btn-tag text-[10px] text-ink-charcoal underline"
                @click="removeSaved(m)"
              >
                移除
              </button>
            </div>
            <p class="text-[13px] font-light leading-relaxed text-ink-charcoal">{{ m.text }}</p>
          </article>

          <p v-if="!visibleSaved.length" class="px-1 text-[11px] text-pencil-gray">
            还没有收进手账的记忆。
          </p>
        </div>
      </section>
    </main>

    <BottomNav active="memory" @change="(k) => emit('change', k)" />
    <ToastHost :message="toast.message" :visible="toast.visible" />
  </div>
</template>
