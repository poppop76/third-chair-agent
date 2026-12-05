<script setup lang="ts">
/**
 * 底部主导航。
 *
 * 原型是四个「剪纸标签」：对话 / 地图 / 记忆 / 我的。
 * 每一张的撕纸形状和歪斜角度都不同——这是手账感的一部分，别统一。
 */
export type TabKey = "chat" | "map" | "memory" | "me";

defineProps<{ active: TabKey }>();
const emit = defineEmits<{ (e: "change", key: TabKey): void }>();

/** 每个 tab 的样子：撕纸类 + 颜色 + 歪斜角度。 */
const TABS: { key: TabKey; label: string; shape: string; bg: string; rotate: string }[] = [
  { key: "chat", label: "对话", shape: "torn-strip", bg: "bg-card-coral", rotate: "-rotate-1" },
  { key: "map", label: "地图", shape: "torn-scrap-2", bg: "bg-cream-card", rotate: "rotate-1" },
  { key: "memory", label: "记忆", shape: "torn-scrap-1", bg: "bg-cream-card", rotate: "-rotate-1" },
  { key: "me", label: "我的", shape: "torn-scrap-2", bg: "bg-cream-card", rotate: "rotate-1" },
];
</script>

<template>
  <nav
    class="relative z-20 flex shrink-0 items-center justify-around gap-2 px-3.5 pb-3 pt-1.5"
    aria-label="主导航"
  >
    <button
      v-for="t in TABS"
      :key="t.key"
      type="button"
      class="paper-btn-tag paper-shadow-sm flex-1 py-1.5 text-[11px]"
      :class="[
        t.shape,
        t.bg,
        t.rotate,
        t.key === active ? 'text-neutral-950 font-medium' : 'text-ink-charcoal',
      ]"
      :aria-current="t.key === active ? 'page' : undefined"
      @click="emit('change', t.key)"
    >
      {{ t.label }}
    </button>
  </nav>
</template>
