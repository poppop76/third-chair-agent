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

/**
 * 每个 tab 的样子。
 *
 * 原型的规律：**当前页是撕纸条 + 珊瑚色**，其余页是撕纸片 + 奶油色。
 * （各屏非当前页的形状略有差别，这里统一成 torn-scrap-1/2 交替——
 * 差异肉眼几乎看不出，统一之后反而整齐。）
 */
const TABS: { key: TabKey; label: string }[] = [
  { key: "chat", label: "对话" },
  { key: "map", label: "地图" },
  { key: "memory", label: "记忆" },
  { key: "me", label: "我的" },
];
</script>

<template>
  <nav
    class="relative z-20 flex shrink-0 items-center justify-around gap-2 px-3.5 pb-3 pt-1.5"
    aria-label="主导航"
  >
    <button
      v-for="(t, i) in TABS"
      :key="t.key"
      type="button"
      class="paper-btn-tag paper-shadow-sm flex-1 py-1.5 text-[11px]"
      :class="
        t.key === active
          ? 'torn-strip rotate-1 bg-card-coral font-medium text-neutral-950'
          : [
              i % 2 === 0 ? 'torn-scrap-1 -rotate-1' : 'torn-scrap-2 rotate-1',
              'bg-cream-card text-ink-charcoal',
            ]
      "
      :aria-current="t.key === active ? 'page' : undefined"
      @click="emit('change', t.key)"
    >
      {{ t.label }}
    </button>
  </nav>
</template>
