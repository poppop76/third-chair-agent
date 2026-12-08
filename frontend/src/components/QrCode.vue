<script setup lang="ts">
/**
 * 真·二维码。
 *
 * ## 之前那个是假的
 *
 * 原型里画的是一张**手绘的示意 SVG**——看着像二维码，扫不出来。
 * 扫码配对是真功能，扫不出东西等于没有这个功能。
 *
 * ## 编码是自己写的
 *
 * 见 `engine/qrcode.ts`：字节模式，版本 1~10，纠错等级 L/M/Q/H。
 * 不引 npm 依赖，也不联网——配对的时候两台手机可能一个有网一个没网。
 */
import { computed } from "vue";

import { encodeQr, qrToPath } from "@/engine/qrcode";

const props = withDefaults(
  defineProps<{
    /** 二维码里的内容。 */
    text: string;
    /** 画出来的边长（像素）。 */
    size?: number;
  }>(),
  { size: 160 },
);

const qr = computed(() => {
  if (!props.text) return null;
  try {
    return encodeQr(props.text, "M");
  } catch {
    // 内容太长就**明说**，不能画一张假的糊弄过去。
    return null;
  }
});

const path = computed(() => (qr.value ? qrToPath(qr.value) : ""));

/** 加上静默区（4 个模块）——少了它很多扫不出来。 */
const total = computed(() => (qr.value ? qr.value.size + 8 : 0));
</script>

<template>
  <div
    class="flex flex-col items-center gap-1"
    :style="{ width: `${size}px` }"
  >
    <svg
      v-if="qr"
      :width="size"
      :height="size"
      :viewBox="`0 0 ${total} ${total}`"
      shape-rendering="crispEdges"
      role="img"
      aria-label="配对二维码"
    >
      <rect :width="total" :height="total" fill="#ffffff" />
      <path :d="path" fill="#1a1a1a" />
    </svg>
    <span v-else class="font-hand text-[11px] text-red-800">
      {{ text ? "内容太长，扫不了" : "还没有配对码" }}
    </span>
  </div>
</template>
