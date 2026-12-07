<script setup lang="ts">
/**
 * 「给 TA 捎一句话」的卡片。
 *
 * ## 它是什么
 *
 * AI 在对话里识别出一个需求（或者用户主动提出），润色成一句可以递过去的话，
 * 变成这张卡。**用户可以改，改完点「温柔递出」才真的执行。**
 *
 * ## 两类卡片
 *
 * 标题和说明由**设备域**决定，前端只负责渲染：
 *
 *   - 偷偷告诉他 → 暗示型（提醒）。争吵中识别出的需求，递过去让对方自己想到。
 *   - 让他知道   → 显示提醒。用户明说「帮我跟他说一声」。
 */
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";

import type { Card } from "@/engine/types";

const props = defineProps<{
  card: Card;
  /** 执行中：把按钮禁用，防止重复递出。 */
  busy?: boolean;
}>();

const emit = defineEmits<{
  (e: "confirm", card: Card, text: string): void;
  (e: "decline", card: Card): void;
}>();

function initialText(c: Card): string {
  return c.fields.find((f) => f.key === "text")?.value ?? c.summary ?? "";
}

const draft = ref(initialText(props.card));

/** 文本框按内容长高，别留空行。 */
const area = ref<HTMLTextAreaElement | null>(null);

function autoGrow() {
  const el = area.value;
  if (!el) return;
  el.style.height = "auto";
  el.style.height = `${el.scrollHeight}px`;
}

onMounted(autoGrow);
watch(draft, () => nextTick(autoGrow));

watch(
  () => props.card,
  (c) => {
    draft.value = initialText(c);
  },
);

/** 文案被改过了——改过的不能直接用「原话」。 */
const edited = computed(() => draft.value.trim() !== initialText(props.card).trim());

/** 递出前先做一次「飞走」动画，给个确认的实感。 */
const flying = ref(false);
let timer: number | undefined;

function relay() {
  if (props.busy || flying.value) return;
  const text = draft.value.trim();
  if (!text) return;
  flying.value = true;
  timer = window.setTimeout(() => {
    flying.value = false;
    emit("confirm", props.card, text);
  }, 360);
}

function decline() {
  if (props.busy) return;
  emit("decline", props.card);
}

onUnmounted(() => {
  if (timer) window.clearTimeout(timer);
});
</script>

<template>
  <article
    class="relay-card torn-scrap-2 relative flex w-[90%] flex-col gap-2 bg-card-yellow p-3.5 paper-shadow-md"
    :class="flying ? 'fly-away' : 'rotate-1'"
  >
    <span class="washi-tape absolute -top-1.5 right-5 h-2.5 w-5 rotate-12" aria-hidden="true" />

    <div class="flex items-center justify-between gap-2">
      <span class="text-[12px] font-medium text-ink-charcoal">{{ card.title }}</span>
      <span class="paper-shadow-sm bg-cream-card px-1.5 py-0.5 text-[10px] text-pencil-gray">
        可改
      </span>
    </div>

    <!-- 可编辑：用户改完再递 -->
    <textarea
      ref="area"
      v-model="draft"
      rows="1"
      spellcheck="false"
      aria-label="提醒内容"
      class="w-full resize-none overflow-hidden border-0 bg-transparent p-0 text-[13px] font-light leading-relaxed text-ink-charcoal outline-none placeholder:text-pencil-gray/60"
      :class="edited ? 'underline decoration-dotted underline-offset-4' : ''"
      placeholder="写点什么…"
    />

    <!-- 这一句话会怎么走 -->
    <p v-if="card.note" class="text-[11px] leading-relaxed text-pencil-gray">{{ card.note }}</p>

    <div class="flex items-center justify-end gap-2 pt-0.5">
      <button
        type="button"
        class="paper-btn-tag paper-shadow-sm -rotate-1 bg-cream-card px-2.5 py-1 text-[11px] text-ink-charcoal"
        :disabled="busy"
        @click="decline"
      >
        {{ card.actions.find((a) => a.id === "decline")?.label ?? "先留着" }}
      </button>
      <button
        type="button"
        class="torn-strip paper-shadow-sm bg-card-coral px-3.5 py-1 text-[11px] font-medium text-neutral-950"
        :disabled="busy || !draft.trim()"
        @click="relay"
      >
        {{ card.actions.find((a) => a.id === "confirm")?.label ?? "温柔递出" }}
      </button>
    </div>
  </article>
</template>
