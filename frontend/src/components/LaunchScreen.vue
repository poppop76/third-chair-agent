<script setup lang="ts">
/**
 * 启动页 —— App 打开时的那一下。
 *
 * ## 为什么要它
 *
 * 直接闪出介绍页或登录页，会有两种「不对劲」：
 *   - 白屏一闪（WebView 起来到 Vue 挂载之间）
 *   - 内容「啪」地出现，像网页而不像 App
 *
 * 一个有呼吸的启动页把这两段都盖住：
 * 先给一张空椅子，再把内容放上来。
 *
 * ## 为什么它只是「盖住」
 *
 * 启动页不做任何判断（登录没登录、配没配对）——
 * 那些判断在 App.vue 里做。
 * 这里只管演完就消失，**不拖时间**。
 */
import { onMounted, ref } from "vue";

const emit = defineEmits<{ (e: "done"): void }>();

/** 淡出。 */
const leaving = ref(false);

/** 停留多久（毫秒）。够看完一眼，不至于让人等。 */
const HOLD_MS = 900;
/** 淡出花多久。 */
const FADE_MS = 420;

onMounted(() => {
  window.setTimeout(() => {
    leaving.value = true;
    window.setTimeout(() => emit("done"), FADE_MS);
  }, HOLD_MS);
});

/** 标题的五个字。 */
const TILES = ["第", "三", "把", "椅", "子"] as const;

/** 每个字的歪斜角度和落下时间——手贴的纸片，本来就不齐。 */
const ROT = ["-3deg", "2deg", "-2deg", "3deg", "-1deg"];
</script>

<template>
  <div
    class="kraft-workbench relative flex h-[100dvh] w-full flex-col items-center justify-center overflow-hidden inset-top inset-bottom"
    :class="leaving ? 'opacity-0 transition-opacity duration-500' : 'opacity-100 transition-opacity duration-300'"
    aria-label="正在打开第三把椅子"
  >
    <!-- 背景纸屑 -->
    <div class="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
      <div class="absolute -left-4 top-24 h-5 w-24 -rotate-12 bg-cream-card/20" />
      <div class="absolute -right-6 top-1/3 h-5 w-28 rotate-12 bg-cream-card/20" />
      <div class="absolute bottom-32 left-10 h-4 w-24 -rotate-6 bg-cream-card/20" />
    </div>

    <div class="relative z-10 flex flex-col items-center gap-4 px-8 text-center">
      <!-- 标题：五张纸片依次落下 -->
      <div class="flex items-center justify-center gap-1.5" aria-hidden="true">
        <span
          v-for="(t, i) in TILES"
          :key="t"
          class="title-tile-drop paper-shadow-md px-2.5 py-1.5 text-[26px] font-semibold leading-none text-ink-charcoal"
          :class="i % 2 === 0 ? 'bg-card-yellow' : 'bg-cream-card'"
          :style="{ '--tile-rot': ROT[i], animationDelay: `${0.08 * i}s` }"
          >{{ t }}</span
        >
      </div>

      <!-- 一句人话 -->
      <p
        class="font-hand text-[15px] text-ink-charcoal/80"
        style="animation: titleTileDrop 0.68s cubic-bezier(0.22, 1, 0.36, 1) 0.5s forwards; opacity: 0"
      >
        椅子空着，等你坐
      </p>

      <!-- 和纸胶带 + 副标题 -->
      <div
        class="washi-tape -rotate-1 px-3 py-1 text-[11px] leading-none text-ink-charcoal"
        style="animation: titleTileDrop 0.68s cubic-bezier(0.22, 1, 0.36, 1) 0.62s forwards; opacity: 0"
      >
        关系辅助型 · AI 中间伴侣
      </div>
    </div>
  </div>
</template>
