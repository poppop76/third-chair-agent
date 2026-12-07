<script setup lang="ts">
/**
 * 产品介绍页 —— 新下载首次进入的界面。
 *
 * ## 原型的交互

 * 1. **活页本翻页**：4 页纸沿左侧装订环向左翻开。
 *    翻过去的页 `is-turned`（转出去 + 透明），没翻的页 `is-concealed`（藏起来）。
 * 2. **滚动联动**：上下滑时纸片跟着摆一下（跟对话页同一套逻辑）。
 * 3. **两个小演示**：锁存 / 调柔，都是演示性质的 toggle。
 *
 * ## 产品的三个亮点（原型这四页在说什么）
 *
 * - 私密态：原话只留你这边，递出去的只有想念
 * - 润色递话：把带刺的情绪调成听得进去的话，**经你亲手确认**才递出去
 * - 记忆足迹：约会足迹地图 + 可确认的记忆库
 */
import { onMounted, onUnmounted, ref } from "vue";

import ToastHost from "@/components/ToastHost.vue";

const emit = defineEmits<{
  (e: "enter"): void;   // 开始入座 → 登录
  (e: "pair"): void;   // 直接扫码配对
  (e: "skip"): void;   // 先逛逛对话桌
}>();

const currentPage = ref(0);
const scrollArea = ref<HTMLElement | null>(null);

const toast = ref({ message: "", visible: false });
let toastTimer: number | undefined;

function say(message: string) {
  toast.value = { message, visible: true };
  if (toastTimer) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    toast.value = { ...toast.value, visible: false };
  }, 1800);
}

function goPage(idx: number) {
  const pages = 4;
  currentPage.value = Math.max(0, Math.min(pages - 1, idx));
}

// ---- 两个小演示 ----
const locked = ref(true);
function toggleLock() {
  locked.value = !locked.value;
  say(locked.value ? "原话已锁入本地手账" : "演示解锁状态");
}

const softened = ref(false);
const TONE_RAW = "原话：「都十点半了你只回个睡了，到底有没有在乎我？」";
const TONE_SOFT = "递出：「昨晚加班到十点半才回家，看到你睡了就没吵你，好想抱抱。」";
function toggleTone() {
  softened.value = !softened.value;
  say(softened.value ? "已调柔成温暖表达" : "切回本地原话");
}

// ---- 滚动联动 ----
let lastY = 0;
let wobbleTimer: number | undefined;

function onScroll() {
  const el = scrollArea.value;
  if (!el) return;
  const dy = el.scrollTop - lastY;
  lastY = el.scrollTop;
  const deg = Math.max(-5, Math.min(5, dy * 0.25));
  el.querySelectorAll<HTMLElement>(".sticker-wobble").forEach((node, i) => {
    const dir = i % 2 === 0 ? 1 : -1;
    node.style.transform =
      `rotate(${deg * dir}deg) translateY(${Math.max(-4, Math.min(4, -dy * 0.12))}px)`;
  });
  if (wobbleTimer) window.clearTimeout(wobbleTimer);
  wobbleTimer = window.setTimeout(() => {
    el.querySelectorAll<HTMLElement>(".sticker-wobble").forEach((node) => {
      node.style.transform = "";
    });
  }, 140);
}

onMounted(() => {
  document.addEventListener("visibilitychange", () => {});
});
onUnmounted(() => {
  if (toastTimer) window.clearTimeout(toastTimer);
  if (wobbleTimer) window.clearTimeout(wobbleTimer);
});
</script>

<template>
  <div class="kraft-workbench relative flex h-[100dvh] w-full flex-col overflow-hidden inset-top inset-bottom">
    <!-- 静态牛皮纸胶带印 -->
    <div class="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
      <div class="absolute -left-4 top-16 h-5 w-24 -rotate-12 bg-cream-card/20" />
      <div class="absolute -right-5 top-1/2 h-5 w-28 rotate-12 bg-cream-card/20" />
      <div class="absolute bottom-24 left-6 h-4 w-20 rotate-6 bg-cream-card/20" />
    </div>

    <!-- 固定顶部精简标签栏 -->
    <header class="relative z-20 flex shrink-0 items-center justify-between gap-2 px-4 pb-1 pt-5">
      <span
        class="paper-shadow-sm -rotate-2 bg-card-pink px-2.5 py-1 text-[11px] font-medium leading-none text-ink-charcoal"
      >
        ♥ 情侣专属手账
      </span>
      <span class="washi-tape teeter-badge px-2.5 py-1 text-[11px] leading-none text-ink-charcoal">
        点击手账翻页查看
      </span>
    </header>

    <!-- 固定高度内无滚轮上下移动 -->
    <main
      ref="scrollArea"
      class="relative z-10 flex min-h-0 flex-1 flex-col justify-between gap-3 overflow-y-auto px-4 pb-3 pt-2 no-scrollbar"
      @scroll.passive="onScroll"
    >
      <!-- 1. 品牌大标题：进入时依次从上方落下并带弹跳效果 -->
      <section class="flex flex-col items-center gap-2 pt-1 text-center">
        <div class="flex items-center justify-center gap-1.5" aria-label="第三把椅子">
          <span
            class="title-tile-drop paper-shadow-md bg-card-yellow px-2.5 py-1.5 text-[25px] font-semibold leading-none text-ink-charcoal"
            style="--tile-rot: -3deg; animation-delay: 0.05s"
            >第</span
          >
          <span
            class="title-tile-drop paper-shadow-md bg-card-pink px-2.5 py-1.5 text-[25px] font-semibold leading-none text-ink-charcoal"
            style="--tile-rot: 2deg; animation-delay: 0.14s"
            >三</span
          >
          <span
            class="title-tile-drop paper-shadow-md bg-card-blue px-2.5 py-1.5 text-[25px] font-semibold leading-none text-ink-charcoal"
            style="--tile-rot: -2deg; animation-delay: 0.23s"
            >把</span
          >
          <span
            class="title-tile-drop paper-shadow-md bg-card-coral px-2.5 py-1.5 text-[25px] font-semibold leading-none text-neutral-950"
            style="--tile-rot: 3deg; animation-delay: 0.32s"
            >椅</span
          >
          <span
            class="title-tile-drop paper-shadow-md bg-card-yellow px-2.5 py-1.5 text-[25px] font-semibold leading-none text-ink-charcoal"
            style="--tile-rot: -2deg; animation-delay: 0.41s"
            >子</span
          >
        </div>
        <p class="font-hand text-[14px] text-ink-charcoal">
          「把带刺的情绪先说给它听，再把温柔递给最爱的你 ♥」
        </p>
      </section>

      <!-- 2. 小巧精致的活页本（左轴装订环 + 4 页可左翻手账纸） -->
      <section class="sticker-wobble flex flex-col gap-2">
        <div class="flex items-center justify-between px-1">
          <span class="font-hand text-[14px] text-ink-charcoal">
            第 {{ currentPage + 1 }} / 4 页 · 活页手账导览
          </span>
          <div class="flex items-center gap-1.5">
            <button
              type="button"
              aria-label="上一页"
              class="paper-btn-tag paper-shadow-sm bg-cream-card px-2 py-0.5 text-[11px] text-ink-charcoal"
              @click="goPage(currentPage - 1)"
            >
              ‹ 上一页
            </button>
            <button
              type="button"
              aria-label="下一页"
              class="paper-btn-tag paper-shadow-sm bg-card-yellow px-2 py-0.5 text-[11px] font-medium text-ink-charcoal"
              @click="goPage(currentPage + 1)"
            >
              下一页 ›
            </button>
          </div>
        </div>

        <!-- 活页本容器 -->
        <div class="binder-scene relative h-[296px] w-full pl-2.5">
          <!-- 封底垫板 -->
          <div
            class="paper-shadow-sm torn-scrap-2 pointer-events-none absolute bottom-0 left-3 right-0 top-1.5 rotate-1 border border-ink-charcoal/15 bg-card-blue/55"
            aria-hidden="true"
          />

          <!-- 左侧金属活页装订环（5 枚） -->
          <div
            class="pointer-events-none absolute bottom-6 left-0 top-6 z-50 flex w-4 flex-col justify-between"
            aria-hidden="true"
          >
            <span
              class="paper-shadow-sm h-2.5 w-4 rounded-full border border-ink-charcoal/40 bg-cream-card"
            />
            <span
              class="paper-shadow-sm h-2.5 w-4 rounded-full border border-ink-charcoal/40 bg-cream-card"
            />
            <span
              class="paper-shadow-sm h-2.5 w-4 rounded-full border border-ink-charcoal/40 bg-cream-card"
            />
            <span
              class="paper-shadow-sm h-2.5 w-4 rounded-full border border-ink-charcoal/40 bg-cream-card"
            />
            <span
              class="paper-shadow-sm h-2.5 w-4 rounded-full border border-ink-charcoal/40 bg-cream-card"
            />
          </div>

          <!-- Page 1: 欢迎入座 -->
          <article
            class="binder-page absolute inset-y-0 left-2 right-0 z-40 flex flex-col justify-between border border-ink-charcoal/20 bg-cream-card py-4 pl-7 pr-4 paper-shadow-md torn-scrap-1"
            :class="{
              'is-turned': currentPage > 0,
              'is-concealed': currentPage !== 0,
            }"
          >
            <div
              class="pointer-events-none absolute bottom-0 left-5 top-0 border-l border-card-coral/40"
              aria-hidden="true"
            />
            <div class="flex items-center justify-between">
              <span
                class="paper-shadow-sm -rotate-2 bg-card-pink px-2 py-0.5 text-[10px] font-medium text-ink-charcoal"
                >欢迎入座 ♥</span
              >
              <span class="font-hand text-[12px] text-pencil-gray">Page 01</span>
            </div>
            <div class="torn-scrap-2 flex items-center justify-center bg-card-yellow/80 p-3">
              <svg
                class="h-20 w-40 text-ink-charcoal"
                viewBox="0 0 200 100"
                fill="none"
                aria-hidden="true"
              >
                <path
                  d="M28 76V46M52 76V46M28 56H52M28 46L32 32H48L52 46"
                  stroke="currentColor"
                  stroke-width="2"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                />
                <path
                  d="M148 76V46M172 76V46M148 56H172M148 46L152 32H168L172 46"
                  stroke="currentColor"
                  stroke-width="2"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                />
                <g class="chair-rock">
                  <path
                    d="M84 78V40M116 78V40M84 54H116M84 40L89 22H111L116 40"
                    stroke="#C84B1E"
                    stroke-width="2.4"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                  <circle class="dot-pulse" cx="100" cy="65" r="3.5" fill="#FF9A6C" />
                </g>
              </svg>
            </div>
            <div class="flex flex-col gap-1">
              <h1 class="text-[15px] font-medium leading-snug text-ink-charcoal">
                两把椅子之间，放着一张情绪缓冲桌
              </h1>
              <div class="flex items-center justify-between">
                <p class="font-hand text-[13px] text-pencil-gray">先说给它听，再温柔递给对方</p>
                <button
                  type="button"
                  class="paper-btn-tag paper-shadow-sm shrink-0 bg-card-yellow px-2 py-0.5 font-hand text-[11px] text-ink-charcoal"
                  @click="goPage(currentPage + 1)"
                >
                  翻下一页 →
                </button>
              </div>
            </div>
          </article>

          <!-- Page 2: 亮点一 原话只留你这边 -->
          <article
            class="binder-page absolute inset-y-0 left-2 right-0 z-30 flex flex-col justify-between border border-ink-charcoal/20 bg-card-blue py-4 pl-7 pr-4 paper-shadow-md torn-scrap-2"
            :class="{
              'is-turned': currentPage > 1,
              'is-concealed': currentPage !== 1,
            }"
          >
            <div
              class="pointer-events-none absolute bottom-0 left-5 top-0 border-l border-card-coral/40"
              aria-hidden="true"
            />
            <div class="flex items-center justify-between">
              <span
                class="paper-shadow-sm rotate-1 bg-cream-card px-2 py-0.5 text-[10px] font-medium text-ink-charcoal"
                >亮点 01 · 私密态</span
              >
              <span class="font-hand text-[12px] text-pencil-gray">Page 02</span>
            </div>
            <div class="torn-scrap-1 flex items-center justify-between gap-2 bg-cream-card p-3">
              <div class="flex flex-col gap-0.5">
                <span class="text-[12px] font-medium text-ink-charcoal">本地私密手账锁</span>
                <span class="font-hand text-[13px] text-pencil-gray">所有牢骚与委屈只留在你的本机</span>
              </div>
              <button
                type="button"
                class="paper-btn-tag paper-shadow-sm shrink-0 bg-card-yellow px-2.5 py-1 text-[11px] font-medium text-ink-charcoal"
                @click="toggleLock"
              >
                {{ locked ? "已锁存" : "点击上锁" }}
              </button>
            </div>
            <div class="flex flex-col gap-1">
              <h2 class="text-[15px] font-medium text-ink-charcoal">原话永远不会给对方看到</h2>
              <div class="flex items-center justify-between gap-2">
                <p class="text-[11px] font-light leading-snug text-ink-charcoal">
                  没有已读压力，也没有被审视的风险。
                </p>
                <button
                  type="button"
                  class="paper-btn-tag paper-shadow-sm shrink-0 bg-cream-card px-2 py-0.5 font-hand text-[11px] text-ink-charcoal"
                  @click="goPage(currentPage + 1)"
                >
                  翻下一页 →
                </button>
              </div>
            </div>
          </article>

          <!-- Page 3: 亮点二 AI 帮你递一句 -->
          <article
            class="binder-page absolute inset-y-0 left-2 right-0 z-20 flex flex-col justify-between border border-ink-charcoal/20 bg-card-pink py-4 pl-7 pr-4 paper-shadow-md torn-scrap-1"
            :class="{
              'is-turned': currentPage > 2,
              'is-concealed': currentPage !== 2,
            }"
          >
            <div
              class="pointer-events-none absolute bottom-0 left-5 top-0 border-l border-card-coral/40"
              aria-hidden="true"
            />
            <div class="flex items-center justify-between">
              <span
                class="paper-shadow-sm -rotate-1 bg-cream-card px-2 py-0.5 text-[10px] font-medium text-ink-charcoal"
                >亮点 02 · 润色递话</span
              >
              <span class="font-hand text-[12px] text-pencil-gray">Page 03</span>
            </div>
            <div class="torn-scrap-2 flex flex-col gap-1.5 bg-cream-card p-3">
              <p class="font-hand text-[13px] leading-snug text-ink-charcoal">
                {{ softened ? TONE_SOFT : TONE_RAW }}
              </p>
              <button
                type="button"
                class="paper-btn-tag paper-shadow-sm self-end bg-card-coral px-2.5 py-0.5 text-[11px] font-medium text-neutral-950"
                @click="toggleTone"
              >
                {{ softened ? "看回原话 ↺" : "点击试着调柔 ↻" }}
              </button>
            </div>
            <div class="flex flex-col gap-1">
              <h2 class="text-[15px] font-medium text-ink-charcoal">把带刺的情绪调成听得进去的话</h2>
              <div class="flex items-center justify-between gap-2">
                <p class="text-[11px] font-light leading-snug text-ink-charcoal">
                  经你亲手确认，才会递到对方椅子上。
                </p>
                <button
                  type="button"
                  class="paper-btn-tag paper-shadow-sm shrink-0 bg-cream-card px-2 py-0.5 font-hand text-[11px] text-ink-charcoal"
                  @click="goPage(currentPage + 1)"
                >
                  翻下一页 →
                </button>
              </div>
            </div>
          </article>

          <!-- Page 4: 亮点三 足迹地图与共同记忆 -->
          <article
            class="binder-page absolute inset-y-0 left-2 right-0 z-10 flex flex-col justify-between border border-ink-charcoal/20 bg-card-yellow py-4 pl-7 pr-4 paper-shadow-md torn-scrap-2"
            :class="{ 'is-concealed': currentPage !== 3 }"
          >
            <div
              class="pointer-events-none absolute bottom-0 left-5 top-0 border-l border-card-coral/40"
              aria-hidden="true"
            />
            <div class="flex items-center justify-between">
              <span
                class="paper-shadow-sm rotate-1 bg-cream-card px-2 py-0.5 text-[10px] font-medium text-ink-charcoal"
                >亮点 03 · 记忆足迹</span
              >
              <span class="font-hand text-[12px] text-pencil-gray">Page 04</span>
            </div>
            <div class="grid grid-cols-2 gap-2">
              <div class="paper-shadow-sm -rotate-1 flex flex-col gap-0.5 bg-cream-card p-2.5">
                <span class="text-[11px] font-medium text-ink-charcoal">约会足迹地图</span>
                <span class="font-hand text-[12px] text-pencil-gray">和解长椅 · 云南菜</span>
              </div>
              <div class="paper-shadow-sm rotate-1 flex flex-col gap-0.5 bg-cream-card p-2.5">
                <span class="text-[11px] font-medium text-ink-charcoal">可确认记忆库</span>
                <span class="font-hand text-[12px] text-pencil-gray">重要约定 · 习惯</span>
              </div>
            </div>
            <div class="flex flex-col gap-1">
              <h2 class="text-[15px] font-medium text-ink-charcoal">把每次沟通收进共同手账本</h2>
              <div class="flex items-center justify-between gap-2">
                <p class="text-[11px] font-light leading-snug text-ink-charcoal">
                  想去的小店与习惯，变成可翻看贴纸。
                </p>
                <button
                  type="button"
                  class="paper-btn-tag paper-shadow-sm shrink-0 bg-cream-card px-2 py-0.5 font-hand text-[11px] text-ink-charcoal"
                  @click="goPage(0)"
                >
                  合回首页 ↺
                </button>
              </div>
            </div>
          </article>
        </div>

        <!-- 指示点 -->
        <div class="flex items-center justify-center gap-2 pt-0.5">
          <button
            v-for="n in 4"
            :key="n"
            type="button"
            :aria-label="`第${n}页`"
            class="paper-shadow-sm transition-all"
            :class="currentPage === n - 1 ? 'h-2 w-5 bg-card-coral' : 'h-2 w-2 bg-cream-card'"
            @click="goPage(n - 1)"
          />
        </div>
      </section>

      <!-- 3. 底部恋爱契约印章区 -->
      <section class="grid grid-cols-2 gap-2.5 pb-1">
        <div
          class="sticker-wobble torn-scrap-1 paper-shadow-sm -rotate-1 flex flex-col gap-0.5 bg-card-pink p-2.5"
        >
          <div class="flex items-center justify-between">
            <span class="text-[12px] font-medium text-ink-charcoal">吵架不隔夜契约</span>
            <span class="text-[11px] text-ink-charcoal">♥</span>
          </div>
          <span class="font-hand text-[12px] leading-snug text-ink-charcoal">原话只留你这边，递出去的只有想念</span>
        </div>

        <div
          class="sticker-wobble torn-scrap-2 paper-shadow-sm rotate-1 flex flex-col gap-0.5 bg-card-blue p-2.5"
        >
          <div class="flex items-center justify-between">
            <span class="text-[12px] font-medium text-ink-charcoal">双人约会路线</span>
            <span class="text-[11px] text-ink-charcoal">♥</span>
          </div>
          <span class="font-hand text-[12px] leading-snug text-ink-charcoal">一键切入约会模式，攒下每段心动足迹</span>
        </div>
      </section>
    </main>

    <!-- 固定底部操作栏 -->
    <footer
      class="relative z-20 flex shrink-0 flex-col gap-2 border-t border-dashed border-ink-charcoal/20 bg-kraft-paper/90 px-4 pb-4 pt-2"
    >
      <button
        type="button"
        class="torn-strip paper-shadow-curl w-full bg-card-coral py-2.5 text-[14px] font-medium text-neutral-950"
        @click="emit('enter')"
      >
        开始入座 · 登录或注册
      </button>
      <div class="flex items-center justify-center gap-4 text-[11px] text-ink-charcoal">
        <button type="button" class="paper-btn-tag underline" @click="emit('pair')">
          直接扫码配对
        </button>
        <span>·</span>
        <button type="button" class="paper-btn-tag underline" @click="emit('skip')">
          先逛逛对话桌
        </button>
      </div>
    </footer>

    <ToastHost :message="toast.message" :visible="toast.visible" />
  </div>
</template>
