<script setup lang="ts">
/**
 * 全局提示条。
 *
 * ## 位置：上面，不是下面
 *
 * 原来在 bottom-28——压在输入框和底栏上面，而且容易被手指挡住。
 * 现在在**顶部**（状态栏下面），跟人看东西的顺序一致：
 * 出事了，先看上面。
 *
 * ## 级别：长得不一样
 *
 * 错误 / 警告 / 成功 / 提示，四种长得不一样：
 * 颜色、图标、停留时间都不同。
 * 之前全是同一种小纸片，**错误和成功看起来一模一样**——
 * 那用户当然分不清「没配模型」和「已保存」。
 *
 * ## 大一点
 *
 * 11px -> 13px，图标加粗，纸片有边框和阴影。
 */
import { dismissToast, type ToastItem } from "@/engine/toast";

defineProps<{ items: ToastItem[] }>();

/** 每一级的样式。 */
const STYLES = {
  error: {
    bar: "bg-red-800",
    card: "border-red-900/50 bg-red-50 text-red-950",
    icon: "!",
    label: "出错了",
  },
  warn: {
    bar: "bg-amber-600",
    card: "border-amber-700/45 bg-amber-50 text-amber-950",
    icon: "!",
    label: "注意",
  },
  success: {
    bar: "bg-emerald-700",
    card: "border-emerald-800/45 bg-emerald-50 text-emerald-950",
    icon: "✓",
    label: "好了",
  },
  info: {
    bar: "bg-card-blue",
    card: "border-ink-charcoal/30 bg-cream-card text-ink-charcoal",
    icon: "i",
    label: "",
  },
} as const;
</script>

<template>
  <!--
    顶部居中。pointer-events-none 是给容器的，
    但每一条自己 pointer-events-auto —— 要能点掉。
  -->
  <div
    class="pointer-events-none fixed inset-x-0 top-0 z-50 flex flex-col items-center gap-2 px-3"
    style="padding-top: calc(var(--tc-safe-top, 0px) + 8px)"
    role="status"
    aria-live="polite"
  >
    <TransitionGroup
      enter-active-class="transition duration-200 ease-out"
      enter-from-class="-translate-y-3 opacity-0"
      leave-active-class="transition duration-200 ease-in"
      leave-to-class="-translate-y-2 opacity-0"
    >
      <button
        v-for="t in items"
        :key="t.id"
        type="button"
        class="paper-shadow-md pointer-events-auto flex w-full max-w-[400px] items-stretch overflow-hidden text-left"
        :class="STYLES[t.kind].card"
        :style="{ borderWidth: '1.5px', borderStyle: 'solid' }"
        @click="dismissToast(t.id)"
      >
        <!-- 左侧色条：一眼分出级别 -->
        <span class="w-1.5 shrink-0" :class="STYLES[t.kind].bar" aria-hidden="true" />
        <span
          class="flex h-9 w-9 shrink-0 items-center justify-center text-[15px] font-bold"
          :class="STYLES[t.kind].bar + ' text-white'"
          aria-hidden="true"
        >
          {{ STYLES[t.kind].icon }}
        </span>
        <span class="flex min-w-0 flex-1 flex-col justify-center gap-0.5 px-2.5 py-2">
          <span
            v-if="STYLES[t.kind].label"
            class="text-[10px] font-medium uppercase tracking-wide opacity-70"
          >
            {{ STYLES[t.kind].label }}
          </span>
          <span class="text-[13px] font-medium leading-snug">{{ t.text }}</span>
        </span>
        <!-- 右上角的小叉：能手动关掉 -->
        <span class="shrink-0 px-2 py-2 text-[13px] opacity-50" aria-hidden="true">✕</span>
      </button>
    </TransitionGroup>
  </div>
</template>
