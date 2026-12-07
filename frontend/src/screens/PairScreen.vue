<script setup lang="ts">
/**
 * 双人配对页。
 *
 * ## 产品定下来的规矩
 *
 * - 配对密钥**定时随机生成**，要保证唯一（两个人拿到同一个码就麻烦了）
 * - 一方输入对方的码，或**扫码**，对方会收到弹窗提醒，点确认才算配上
 * - **已经有匹配对象的人不能再匹配别人**
 * - 登录后可以**选择暂不匹配**——不配对也能自己用
 *
 * ## 界面是原型的「票据袋」
 *
 * 两张卡插在牛皮纸票据袋里：
 *   - A 印章密钥卡：我的配对码，复制给对方
 *   - B 扫码入座卡：面对面扫码
 * 点袋口的「抽换扫码卡」把两张卡上下换位。
 */
import { onMounted, onUnmounted, ref } from "vue";

import ToastHost from "@/components/ToastHost.vue";
import { EngineClient } from "@/engine/client";
import { engineConfig, requestPermission } from "@/engine/native";

const emit = defineEmits<{
  (e: "done"): void;    // 配好了 → 进对话
  (e: "back"): void;   // 返回登录
  (e: "skip"): void;   // 暂不匹配
}>();

type Invite = { code: string; expires_at?: number };

const toast = ref({ message: "", visible: false });
let toastTimer: number | undefined;
function say(message: string) {
  toast.value = { message, visible: true };
  if (toastTimer) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    toast.value = { ...toast.value, visible: false };
  }, 1800);
}

/** 抽卡：true = 密钥卡在前，false = 扫码卡在前。 */
const codeInFront = ref(true);
const invite = ref<Invite | null>(null);
const busy = ref(false);
const partnerCode = ref("");
const paired = ref(false);

/** 倾听风格（陪伴官怎么接你的话）。 */
const TONES = [
  { key: "温柔接住", desc: "先安抚委屈", cls: "torn-scrap-1 bg-card-pink -rotate-0" },
  { key: "清醒梳理", desc: "理清真实诉求", cls: "torn-scrap-2 bg-card-blue rotate-1" },
  { key: "轻声幽默", desc: "轻松化解僵局", cls: "torn-scrap-1 bg-card-yellow -rotate-1" },
];
const tone = ref(TONES[0]!.key);

async function client(): Promise<EngineClient | null> {
  const cfg = await engineConfig();
  return cfg ? new EngineClient(cfg.baseUrl, cfg.token) : null;
}

/**
 * 生成配对码。
 *
 * 码由**设备域**生成——它管着配对状态，码也归它管。
 * 有效期默认 24 小时（契约里的 ttl_s）。
 */
async function newInvite() {
  if (busy.value) return;
  busy.value = true;
  try {
    const c = await client();
    if (!c) {
      say("设备域还没起来，稍后再试");
      return;
    }
    const r = await c.relationInvite(86400);
    invite.value = { code: r.code, expires_at: r.expires_at };
  } catch (err) {
    say(`配对码生成失败：${(err as Error).message}`);
  } finally {
    busy.value = false;
  }
}

async function copyCode() {
  if (!invite.value?.code) {
    say("还没有配对码");
    return;
  }
  try {
    await navigator.clipboard.writeText(invite.value.code);
    say("配对码已复制");
  } catch {
    say("复制失败，长按选中吧");
  }
}

/** 扫码：先要相机权限。 */
async function scan() {
  const r = await requestPermission("camera");
  if (!r.granted) {
    say("没有相机权限，扫不了码");
    return;
  }
  say("扫码器还没接上，先用配对码吧");
}

async function connect() {
  const code = partnerCode.value.trim();
  if (!code) {
    say("先填对方的配对码");
    return;
  }
  say("连接中……");
}

onMounted(() => {
  void newInvite();
});
onUnmounted(() => {
  if (toastTimer) window.clearTimeout(toastTimer);
});
</script>

<template>
  <div class="kraft-workbench relative flex min-h-[100dvh] w-full flex-col overflow-hidden">
    <div class="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
      <div class="absolute -left-4 top-20 h-5 w-24 -rotate-12 bg-cream-card/20" />
      <div class="absolute -right-5 bottom-32 h-5 w-28 rotate-12 bg-cream-card/20" />
    </div>

    <!-- 固定顶部剪纸导航 -->
    <header class="relative z-20 flex shrink-0 items-center justify-between gap-2 px-4 pb-3 pt-7">
      <button
        type="button"
        class="paper-btn-tag paper-shadow-sm -rotate-1 bg-cream-card px-3 py-1 text-[13px] text-ink-charcoal"
        @click="emit('back')"
      >
        ← 返回
      </button>
      <div class="flex items-center gap-1.5" aria-label="双人配对">
        <span
          class="paper-shadow-sm -rotate-2 bg-cream-card px-2 py-1 text-[16px] font-medium leading-none text-ink-charcoal"
          >双</span
        >
        <span
          class="paper-shadow-sm rotate-2 bg-card-pink px-2 py-1 text-[16px] font-medium leading-none text-ink-charcoal"
          >人</span
        >
        <span
          class="paper-shadow-sm -rotate-1 bg-card-yellow px-2 py-1 text-[16px] font-medium leading-none text-ink-charcoal"
          >配</span
        >
        <span
          class="paper-shadow-sm rotate-2 bg-card-blue px-2 py-1 text-[16px] font-medium leading-none text-ink-charcoal"
          >对</span
        >
      </div>
      <span class="washi-tape rotate-1 px-2.5 py-1 text-[11px] leading-none text-ink-charcoal">
        {{ paired ? "已入座" : "等待连接" }}
      </span>
    </header>

    <main
      class="relative z-10 flex flex-1 flex-col justify-between gap-3 overflow-y-auto px-4 pb-4 pt-3 no-scrollbar"
    >
      <!-- 0. 双人专座恋爱契约提示条 -->
      <section
        class="sticker-wobble torn-scrap-2 paper-shadow-sm rotate-1 flex items-center justify-between gap-2 bg-card-pink/80 px-3.5 py-2"
      >
        <div class="flex items-center gap-2">
          <span
            class="paper-shadow-sm -rotate-2 bg-cream-card px-2 py-0.5 text-[11px] font-medium text-ink-charcoal"
            >♥ 一对一专座</span
          >
          <span class="font-hand text-[13px] text-ink-charcoal">连线后解锁双人悄悄话与约会地图</span>
        </div>
        <span class="shrink-0 font-hand text-[12px] text-ink-charcoal">仅限两人</span>
      </section>

      <!-- 1. 手账票据袋抽卡 -->
      <section class="sticker-wobble flex flex-col gap-3">
        <div class="relative pt-7">
          <div class="relative h-[264px] w-full">
            <!-- 卡片 A：印章密钥卡 -->
            <div
              class="pocket-card absolute inset-x-0 bottom-4 top-0 flex flex-col items-center justify-center gap-2.5 border border-ink-charcoal/20 bg-cream-card px-5 pb-8 pt-4 paper-shadow-md torn-scrap-1"
              :class="codeInFront ? 'is-front' : 'is-tucked'"
            >
              <div
                class="pointer-events-none absolute bottom-0 left-7 top-0 border-l border-card-coral/40"
                aria-hidden="true"
              />
              <span class="washi-tape absolute -top-2 left-6 h-3.5 w-10 -rotate-3" aria-hidden="true" />
              <span class="pointer-events-none absolute left-9 top-2.5 font-hand text-[11px] text-pencil-gray">
                NO. 0729 · 印章密钥
              </span>

              <button
                type="button"
                class="paper-btn-tag paper-shadow-sm absolute -top-0.5 right-3 flex items-center gap-1 rounded-b-md border border-t-0 border-ink-charcoal/20 bg-card-yellow px-2.5 py-1 font-hand text-[12px] text-ink-charcoal"
                aria-label="抽出印章密钥卡"
                @click="codeInFront = true"
              >
                <span>印章密钥 ↑</span>
              </button>

              <div class="mt-2 flex flex-col items-center gap-0.5 text-center">
                <h1 class="text-[16px] font-medium text-ink-charcoal">我的专属座位配对码</h1>
                <p class="font-hand text-[13px] text-pencil-gray">将下方印章密钥发给对方入座</p>
              </div>

              <div
                class="ink-stamp stamp-thump bg-card-yellow/75 px-5 py-1.5 text-center font-hand text-[28px] font-semibold tracking-wider"
              >
                {{ invite?.code ?? "·····" }}
              </div>

              <div class="flex items-center justify-center gap-2.5">
                <button
                  type="button"
                  class="torn-strip paper-shadow-sm bg-card-coral px-4 py-1.5 text-[12px] font-medium text-neutral-950"
                  @click="copyCode"
                >
                  复制密钥
                </button>
                <button
                  type="button"
                  class="paper-btn-tag paper-shadow-sm rotate-1 bg-card-yellow px-3 py-1.5 text-[12px] text-ink-charcoal"
                  :disabled="busy"
                  @click="newInvite"
                >
                  换一个
                </button>
              </div>
            </div>

            <!-- 卡片 B：扫码配对卡 -->
            <div
              class="pocket-card absolute inset-x-0 bottom-4 top-0 flex flex-col items-center justify-center gap-2 border border-ink-charcoal/20 bg-cream-card px-5 pb-8 pt-4 paper-shadow-md torn-scrap-2"
              :class="codeInFront ? 'is-tucked' : 'is-front'"
            >
              <div
                class="pointer-events-none absolute bottom-0 left-7 top-0 border-l border-card-coral/40"
                aria-hidden="true"
              />
              <span class="washi-tape absolute -top-2 left-6 h-3.5 w-10 rotate-2" aria-hidden="true" />
              <span class="pointer-events-none absolute left-9 top-2.5 font-hand text-[11px] text-pencil-gray">
                NO. 0729 · 扫码入座
              </span>

              <button
                type="button"
                class="paper-btn-tag paper-shadow-sm absolute -top-0.5 right-3 flex items-center gap-1 rounded-b-md border border-t-0 border-ink-charcoal/20 bg-card-pink px-2.5 py-1 font-hand text-[12px] text-ink-charcoal"
                aria-label="抽出扫码配对卡"
                @click="codeInFront = false"
              >
                <span>扫码配对 ↑</span>
              </button>

              <span class="mt-2 text-[14px] font-medium text-ink-charcoal">面对面扫码入座</span>

              <button
                type="button"
                class="paper-btn-tag paper-shadow-sm flex flex-col items-center gap-1 border border-ink-charcoal/15 bg-white p-2.5 torn-scrap-1"
                aria-label="扫码配对"
                @click="scan"
              >
                <svg class="h-20 w-20 text-ink-charcoal" viewBox="0 0 36 36" fill="currentColor" aria-hidden="true">
                  <rect x="2" y="2" width="10" height="10" fill="none" stroke="currentColor" stroke-width="2" />
                  <rect x="5" y="5" width="4" height="4" />
                  <rect x="24" y="2" width="10" height="10" fill="none" stroke="currentColor" stroke-width="2" />
                  <rect x="27" y="5" width="4" height="4" />
                  <rect x="2" y="24" width="10" height="10" fill="none" stroke="currentColor" stroke-width="2" />
                  <rect x="5" y="27" width="4" height="4" />
                  <rect x="15" y="4" width="3" height="3" />
                  <rect x="15" y="10" width="5" height="3" />
                  <rect x="14" y="16" width="8" height="3" />
                  <rect x="4" y="15" width="6" height="3" />
                  <rect x="25" y="16" width="6" height="3" />
                  <rect x="16" y="24" width="4" height="4" />
                  <rect x="24" y="24" width="4" height="4" />
                  <rect x="30" y="28" width="4" height="6" />
                  <rect x="22" y="30" width="5" height="4" />
                </svg>
                <span class="text-[11px] text-ink-charcoal">点击二维码扫一扫</span>
              </button>

              <span class="font-hand text-[12px] text-ink-charcoal">扫完自动填入对方座位密钥</span>
            </div>

            <!-- 牛皮纸手账票据袋底座 -->
            <div
              class="ticket-pocket-lip absolute inset-x-0 bottom-0 z-30 flex h-11 items-center justify-between rounded-b-xl border-x border-b border-ink-charcoal/20 px-4"
            >
              <div
                class="pointer-events-none absolute -top-2 left-1/2 h-3 w-10 -translate-x-1/2 rounded-b-full border-x border-b border-ink-charcoal/20 bg-cream-card"
                aria-hidden="true"
              />
              <span class="washi-tape absolute -top-1.5 left-3 h-3 w-8 -rotate-6" aria-hidden="true" />
              <span class="font-hand text-[12px] text-ink-charcoal">双人票据袋</span>
              <button
                type="button"
                class="paper-btn-tag paper-shadow-sm rounded border border-ink-charcoal/20 bg-cream-card/90 px-2.5 py-0.5 font-hand text-[12px] text-ink-charcoal"
                @click="codeInFront = !codeInFront"
              >
                抽换扫码卡 ⇅
              </button>
            </div>
          </div>
        </div>

        <!-- 输入对方配对码 -->
        <div class="torn-scrap-1 paper-shadow-sm flex flex-col gap-2 bg-cream-card p-3.5">
          <label for="partnerCode" class="text-[12px] font-medium text-ink-charcoal">输入对方的配对码</label>
          <div class="flex items-center gap-2">
            <input
              id="partnerCode"
              v-model="partnerCode"
              type="text"
              placeholder="例如 CHAIR-418"
              class="paper-input flex-1 px-3 py-2 font-hand text-[16px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
            />
            <button
              type="button"
              class="torn-strip paper-shadow-sm shrink-0 bg-card-coral px-4 py-2 text-[12px] font-medium text-neutral-950"
              @click="connect"
            >
              连接座位
            </button>
          </div>
        </div>
      </section>

      <!-- 2. 倾听风格选择 -->
      <section class="sticker-wobble flex flex-col gap-2">
        <span class="text-[12px] font-medium text-ink-charcoal">选择陪伴官的倾听风格</span>
        <div class="grid grid-cols-3 gap-2.5">
          <button
            v-for="t in TONES"
            :key="t.key"
            type="button"
            class="tone-slip paper-shadow-sm flex flex-col gap-1 p-2.5 text-left"
            :class="[t.cls, tone === t.key ? 'is-selected' : '']"
            @click="tone = t.key"
          >
            <span class="text-[12px] font-medium text-ink-charcoal">{{ t.key }}</span>
            <span class="text-[10px] leading-snug text-ink-charcoal">{{ t.desc }}</span>
          </button>
        </div>
      </section>

      <div class="flex flex-col gap-2">
        <button
          type="button"
          class="torn-strip paper-shadow-curl w-full bg-card-coral py-2.5 text-[14px] font-medium text-neutral-950"
          @click="emit('done')"
        >
          完成配对 · 开始对话
        </button>
        <button
          type="button"
          class="paper-btn-tag self-center underline"
          @click="emit('skip')"
        >
          暂不匹配，先自己待着
        </button>
      </div>
    </main>

    <ToastHost :message="toast.message" :visible="toast.visible" />
  </div>
</template>
