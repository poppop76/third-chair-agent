<script setup lang="ts">
/**
 * 全局提示。
 *
 * ## 长什么样
 *
 * **一张贴在桌上的便签**——跟整个 App 的手账气质一致：
 * 牛皮纸的底、撕纸边、歪一点、上面贴一条纸胶带。
 *
 * 之前那版是「一条彩色横条」，颜色块很大、占满整行，
 * 跟满屏的剪纸风打架，看着像系统弹的错误框，不像这个 App 的一部分。
 *
 * ## 级别怎么分
 *
 * 一个**小圆点** + 一个词（出错了 / 注意 / 好了），
 * 颜色只出现在这一点点上——够分辨，又不喧宾夺主。
 */
import { dismissToast, type ToastItem } from "@/engine/toast";

defineProps<{ items: ToastItem[] }>();

/** 每一级的样式。 */
const STYLES = {
  error: { dot: "bg-red-800", label: "出错了", tape: "bg-card-coral" },
  warn: { dot: "bg-amber-600", label: "注意", tape: "bg-card-yellow" },
  success: { dot: "bg-emerald-700", label: "好了", tape: "bg-card-blue" },
  info: { dot: "bg-ink-charcoal/45", label: "", tape: "bg-card-yellow" },
} as const;
</script>

<template>
  <!--
    顶部居中。pointer-events-none 是给容器的，
    但每一条自己 pointer-events-auto —— 要能点掉。
  -->
  <div
    class="pointer-events-none fixed inset-x-0 top-0 z-50 flex flex-col items-center gap-2.5 px-4"
    style="padding-top: calc(var(--tc-safe-top, 0px) + 10px)"
    role="status"
    aria-live="polite"
  >
    <TransitionGroup
      enter-active-class="transition duration-220 ease-out"
      enter-from-class="-translate-y-4 rotate-2 opacity-0"
      leave-active-class="transition duration-180 ease-in"
      leave-to-class="-translate-y-2 opacity-0"
    >
      <!--
        一张便签。

        - 牛皮纸底 + 撕纸边（torn-scrap-2）
        - 歪一点点（-rotate-1），像手贴上去的
        - 上面一条纸胶带（washi-tape）
        - 左上角一个**小圆点**表示级别——颜色只出现在这一点点上
      -->
      <button
        v-for="t in items"
        :key="t.id"
        type="button"
        class="torn-scrap-2 paper-shadow-md pointer-events-auto relative flex w-full max-w-[330px] flex-col gap-1 bg-cream-card px-3.5 py-3 text-left text-ink-charcoal"
        style="transform: rotate(-0.7deg)"
        @click="dismissToast(t.id)"
      >
        <span
          class="washi-tape absolute -top-2 left-1/2 h-3 w-14 -translate-x-1/2 -rotate-2"
          :class="STYLES[t.kind].tape"
          aria-hidden="true"
        />
        <span class="flex items-center gap-1.5">
          <span
            class="h-2 w-2 shrink-0 rounded-full"
            :class="STYLES[t.kind].dot"
            aria-hidden="true"
          />
          <span
            v-if="STYLES[t.kind].label"
            class="text-[10px] font-medium tracking-wide text-pencil-gray"
          >
            {{ STYLES[t.kind].label }}
          </span>
        </span>
        <span class="text-[13px] leading-snug">{{ t.text }}</span>
      </button>
    </TransitionGroup>
  </div>
</template>
