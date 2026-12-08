<script setup lang="ts">
/**
 * 厂商 logo。
 *
 * ## 用的是**官方** logo
 *
 * 路径数据在 `settings/vendorLogos.ts` 里（自动生成，零运行时依赖）。
 * 商标是各家自己的——这里用它们只是为了**说明这一行是哪家**，
 * 不代表合作或背书。
 *
 * ## 少数没有官方 logo 的
 *
 * 中转站（自定义）这种没有官方 logo 的，退回一个带首字母的色块，
 * 样式跟别的保持一致，不显得缺了一块。
 */
import { computed } from "vue";

import { VENDOR_LOGOS } from "./settings/vendorLogos";

const props = withDefaults(defineProps<{ id: string; size?: number }>(), {
  size: 28,
});

/** 官方 logo 是单色时，用品牌色上色。 */
const BRAND_COLOR: Record<string, string> = {
  openai: "#10A37F",
  anthropic: "#191919",
  deepseek: "#4D6BFE",
  moonshot: "#000000",
  zhipu: "#3859FF",
  qwen: "#6950EF",
  doubao: "#3C8CFF",
  minimax: "#E73562",
  baichuan: "#2B6DE8",
  tencent: "#0052D9",
  baidu: "#2932E1",
  iflytek: "#0A7CFF",
  siliconflow: "#6C5CE7",
  groq: "#F55036",
  mistral: "#FF7000",
  xai: "#111111",
  openrouter: "#94A3B8",
  azure: "#0078D4",
  amap: "#0091FF",
  tencentmap: "#0052D9",
  custom: "#8B7355",
};

const logo = computed(() => VENDOR_LOGOS[props.id] ?? null);

/** 没有官方 logo 时的兜底：色块 + 首字母。 */
const fallback = computed(() => {
  const marks: Record<string, string> = {
    openai: "O",
    anthropic: "A",
    deepseek: "D",
    moonshot: "月",
    zhipu: "智",
    qwen: "Q",
    doubao: "豆",
    minimax: "MM",
    baichuan: "百",
    tencent: "腾",
    baidu: "B",
    iflytek: "星",
    siliconflow: "S",
    groq: "G",
    mistral: "M",
    xai: "X",
    openrouter: "OR",
    azure: "Az",
    amap: "高",
    tencentmap: "腾",
    custom: "自",
  };
  return {
    mark: marks[props.id] ?? "?",
    color: BRAND_COLOR[props.id] ?? "#8B7355",
  };
});
</script>

<template>
  <!-- 官方 logo -->
  <svg
    v-if="logo"
    :width="size"
    :height="size"
    :viewBox="logo.viewBox"
    role="img"
    :aria-label="id"
    style="flex: none"
  >
    <path
      v-for="(p, i) in logo.paths"
      :key="i"
      :d="p.d"
      :fill="p.fill || BRAND_COLOR[id] || 'currentColor'"
    />
  </svg>

  <!-- 没有官方 logo 的：带首字母的色块 -->
  <span
    v-else
    class="flex shrink-0 items-center justify-center rounded-[7px] font-semibold text-white"
    :style="{
      width: `${size}px`,
      height: `${size}px`,
      background: fallback.color,
      fontSize: `${Math.round(size * 0.42)}px`,
      boxShadow: '0 1px 2px rgba(0,0,0,0.18)',
    }"
    aria-hidden="true"
  >
    {{ fallback.mark }}
  </span>
</template>
