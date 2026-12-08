<script setup lang="ts">
/**
 * 模型厂商的图标。
 *
 * ## 为什么是「色块 + 字母」而不是官方 logo
 *
 * 官方 logo 是**各家的商标**，不能随便用在自己项目里——
 * 而且开源项目也没有授权。
 *
 * 所以这里用「品牌色 + 字母」做一个**识别标记**：
 * 认得出来（颜色对得上）、不侵权、离线也能画。
 *
 * 颜色取各家的品牌色（公开信息），不认识的那家给一个中性色。
 */
import { computed } from "vue";

const props = withDefaults(defineProps<{ id: string; size?: number }>(), {
  size: 28,
});

/** id -> { 色, 字母 }。 */
const BRAND: Record<string, { color: string; mark: string }> = {
  openai: { color: "#10A37F", mark: "O" },
  anthropic: { color: "#D4A27F", mark: "A" },
  deepseek: { color: "#4D6BFE", mark: "D" },
  moonshot: { color: "#2F2F3A", mark: "月" },
  zhipu: { color: "#3859FF", mark: "智" },
  qwen: { color: "#FF6A00", mark: "Q" },
  doubao: { color: "#00C4CC", mark: "豆" },
  minimax: { color: "#F5455C", mark: "MM" },
  baichuan: { color: "#00A1E0", mark: "百" },
  tencent: { color: "#0052D9", mark: "腾" },
  baidu: { color: "#2932E1", mark: "B" },
  iflytek: { color: "#0A7CFF", mark: "星" },
  siliconflow: { color: "#6C5CE7", mark: "S" },
  groq: { color: "#F55036", mark: "G" },
  mistral: { color: "#FF7000", mark: "M" },
  xai: { color: "#111111", mark: "X" },
  openrouter: { color: "#6E56CF", mark: "OR" },
  azure: { color: "#0078D4", mark: "Az" },
  custom: { color: "#8B7355", mark: "自" },
};

const brand = computed(
  () => BRAND[props.id] ?? { color: "#8B7355", mark: "?" },
);
</script>

<template>
  <span
    class="flex shrink-0 items-center justify-center rounded-[7px] font-semibold text-white"
    :style="{
      width: `${size}px`,
      height: `${size}px`,
      background: brand.color,
      fontSize: `${Math.round(size * 0.42)}px`,
      boxShadow: '0 1px 2px rgba(0,0,0,0.18)',
    }"
    aria-hidden="true"
  >
    {{ brand.mark }}
  </span>
</template>
