<script setup lang="ts">
/**
 * 双人配对页。
 *
 * ## 产品定下来的规矩
 *
 * - 配对码**定时随机生成**，唯一（两个人拿到同一个码就麻烦了）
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
 *
 * ## 跨设备配对靠「中转站」
 *
 * 码和匹配请求都存在**账号域**（服务器）：
 *   A 申请码 -> B 输入 A 的码 -> A 收到弹窗 -> A 确认 -> 绑定成立
 * 设备域只管本机的记忆，跨不了设备。
 */
import { computed, onMounted, onUnmounted, ref } from "vue";

import ToastHost from "@/components/ToastHost.vue";
import { isLoggedIn } from "@/engine/account";
import {
  currentBinding,
  pending,
  redeem,
  requestCode,
  respond,
  type BindRequest,
  type Binding,
} from "@/engine/binding";
import { onBindRequest, onBindResult } from "@/engine/pairWatcher";

const emit = defineEmits<{
  (e: "done"): void;    // 配好了 → 进对话
  (e: "back"): void;   // 返回登录
  (e: "skip"): void;   // 暂不匹配
}>();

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
const invite = ref<{ code: string; uri: string; expires_at: string } | null>(null);
const busy = ref(false);
const partnerCode = ref("");
const binding = ref<Binding | null>(null);

/** 待确认的匹配请求（非空就弹窗）。 */
const asking = ref<BindRequest | null>(null);
let pollTimer: number | undefined;

/**
 * 我发起的匹配，现在是什么状态。
 *
 * B 用 A 的码发起之后，就只能干等着——**结果要等 A 点确认**。
 * 所以这里显示「等待对方确认」，收到结果再变。
 */
const awaiting = ref<{ state: string } | null>(null);

/**
 * 现在是不是「还在等对方拍板」。
 *
 * 只有这个状态才把输入框锁住——
 * 被拒了（declined）就要能重新填码再试，
 * 配好了（accepted）整个区块都会换掉。
 */
const waiting = computed(() => awaiting.value?.state === "redeemed");

/** 倾听风格（陪伴官怎么接你的话）。 */
const TONES = [
  { key: "温柔接住", desc: "先安抚委屈", cls: "torn-scrap-1 bg-card-pink -rotate-0" },
  { key: "清醒梳理", desc: "理清真实诉求", cls: "torn-scrap-2 bg-card-blue rotate-1" },
  { key: "轻声幽默", desc: "轻松化解僵局", cls: "torn-scrap-1 bg-card-yellow -rotate-1" },
];
const tone = ref(TONES[0]!.key);

const paired = computed(() => !!binding.value?.bound);

/** 对方头像里的那个字（名字首字）。 */
const peerInitial = computed(() => {
  const n = asking.value?.peer_name?.trim();
  return n ? n.slice(0, 1) : "？";
});

/**
 * 匹配码的本地缓存。
 *
 * ## 为什么必须缓存
 *
 * 服务器规定：**重新签发时，之前那个码立刻失效**。
 * 而码的**明文只有签发那一次能拿到**（之后服务器只存摘要）。
 *
 * 所以每次进配对页都重新申请的话：
 * 用户把码发给对方 -> 页面刷新 / 重进 -> 码变了 -> 对方手里那个废了。
 *
 * 缓存住就不会。过期了（24 小时）或者被用掉了，
 * 点「连接」会失败——那时候提示重新换一个就行。
 */
const CODE_KEY = "tc_bind_code";

function cachedCode(): { code: string; uri: string; expires_at: string } | null {
  try {
    const raw = window.localStorage.getItem(CODE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed?.code) return null;
    // 过期了就当没有
    if (parsed.expires_at && new Date(parsed.expires_at).getTime() < Date.now()) {
      window.localStorage.removeItem(CODE_KEY);
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

function cacheCode(c: { code: string; uri: string; expires_at: string }) {
  try {
    window.localStorage.setItem(CODE_KEY, JSON.stringify(c));
  } catch {
    /* 存不了就只在本次会话里有效。 */
  }
}

/**
 * 申请匹配码。
 *
 * 码由**服务器**签发（账号域）——它要保证全局唯一，
 * 本机生成做不到这件事。
 */
async function newInvite(force = false) {
  if (busy.value) return;
  if (!force) {
    const cached = cachedCode();
    if (cached) {
      invite.value = cached;
      return;
    }
  }
  busy.value = true;
  try {
    const c = await requestCode();
    if (!c) {
      say("没拿到匹配码，先登录试试");
      return;
    }
    invite.value = c;
    cacheCode(c);
  } finally {
    busy.value = false;
  }
}

async function copyCode() {
  if (!invite.value?.code) {
    say("还没有匹配码");
    return;
  }
  try {
    await navigator.clipboard.writeText(invite.value.code);
    say("匹配码已复制");
  } catch {
    say("复制失败，长按选中吧");
  }
}

/** 扫码：先要相机权限。 */
async function scan() {
  if (!invite.value?.uri) return;
  say("扫码器还没接上，先用匹配码吧");
}

/** 输入对方的码，发起匹配。 */
async function connect() {
  const code = partnerCode.value.trim();
  if (!code) {
    say("先填对方的匹配码");
    return;
  }
  busy.value = true;
  // 上一次的等待状态清掉——
  // 上一轮被拒了，这一轮要能重新填码、重新发起。
  awaiting.value = null;
  try {
    const r = await redeem(code);
    if (!r.ok) {
      // **不要自动换码。**
      //
      // 服务器规定「重新签发时旧码立刻失效」——
      // 我这边自动换一个，对方手里那个就废了，
      // 然后对方也失败、也换……两个人永远对不上。
      //
      // 所以只说清楚，让**人**决定换不换。
      say(
        r.message === "匹配码不对或已失效"
          ? "这个码不对或已经失效了——可能已经被用过了，或者对方拿的是旧码。点「换一个」重新生成，然后把新码发给对方。"
          : r.message || "发起失败",
      );
      return;
    }
    // 发起成功了，接下来只能等对方拍板。
    awaiting.value = { state: "redeemed" };
    say(r.message || "已发起，等对方确认");
  } finally {
    busy.value = false;
  }
}

/** 确认 / 拒绝。 */
async function answer(accept: boolean) {
  const req = asking.value;
  if (!req) return;
  const r = await respond(req.id, accept);
  asking.value = null;
  if (!r.ok) {
    say(r.message || "操作失败");
    return;
  }
  if (accept) {
    say("配对成功");
    await refreshBinding();
  } else {
    say("已拒绝");
  }
}

/** 查绑定关系。 */
async function refreshBinding() {
  const b = await currentBinding();
  binding.value = b;
}

/**
 * 查一次待确认的匹配请求，有就弹窗。
 *
 * 「待确认」= 对方拿了我的码，在等我点头。
 */
async function checkPendingOnce() {
  try {
    const reqs = await pending();
    if (reqs.length && !asking.value) {
      asking.value = reqs[0]!;
    }
  } catch {
    /* 查不到就等下一轮轮询。 */
  }
}

/**
 * 轮询待确认的匹配请求（**兜底**）。
 *
 * 主路径是 SSE 推送——推送到了，弹窗立刻就出来。
 * 轮询每 4 秒问一次服务器，专门接住「推送漏了」的情况：
 * 手机切后台、网断了重连、App 被系统杀掉重开。
 */
function startPolling() {
  stopPolling();
  pollTimer = window.setInterval(async () => {
    if (!isLoggedIn() || paired.value) return;
    await checkPendingOnce();
  }, 4000);
}

function stopPolling() {
  if (pollTimer) window.clearInterval(pollTimer);
  pollTimer = undefined;
}

// 对方点「确认配对」或「拒绝」之后，只有**发起方**会收到结果。
// watcher 是全局的（在 App.vue），这里订阅转发过来的事件。
let offResult: (() => void) | null = null;
// 有人来连我了 -> 立刻弹窗。
// 轮询（4 秒）只是兜底，推送已经到了就不该让人等。
let offRequest: (() => void) | null = null;

onMounted(async () => {
  offRequest = onBindRequest((r) => {
    // 已经有弹窗了就不重复弹；已经配好了也不该再弹。
    if (asking.value || paired.value) return;
    asking.value = r;
  });

  offResult = onBindResult((r) => {
    if (r.state === "accepted") {
      awaiting.value = { state: "accepted" };
      void refreshBinding();
      say("配对成功");
    } else if (r.state === "declined") {
      awaiting.value = { state: "declined" };
      say("对方拒绝了这次配对");
    }
  });

  if (!isLoggedIn()) {
    say("要先登录才能配对");
    return;
  }
  await refreshBinding();
  if (!paired.value) {
    await newInvite();
    // **立刻查一次**，不要等 4 秒轮询的第一轮。
    //
    // 从别的屏被推过来进配对页时，推送事件已经在路上被消费掉了
    //（那时候配对页还没挂载，没人有空订阅），
    // 所以这里查一次兜底——否则用户会看到「什么都没有」，
    // 然后莫名其妙地等 4 秒弹窗才出来。
    await checkPendingOnce();
    startPolling();
  }
});

onUnmounted(() => {
  if (toastTimer) window.clearTimeout(toastTimer);
  stopPolling();
  offResult?.();
  offRequest?.();
});
</script>

<template>
  <div class="kraft-workbench relative flex h-[100dvh] w-full flex-col overflow-hidden inset-top inset-bottom">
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
      class="relative z-10 flex min-h-0 flex-1 flex-col justify-between gap-3 overflow-y-auto px-4 pb-4 pt-3 no-scrollbar"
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

      <!-- 已经配好了：直接显示对方 -->
      <section
        v-if="paired"
        class="sticker-wobble torn-scrap-1 paper-shadow-md flex flex-col items-center gap-2 bg-card-yellow p-5"
      >
        <span class="text-[13px] font-medium text-ink-charcoal">已经连上了</span>
        <span class="font-hand text-[20px] text-ink-charcoal">{{ binding?.peer?.name ?? "对方" }}</span>
        <span class="text-[11px] text-pencil-gray">从 {{ binding?.bound_at?.slice(0, 10) }} 起</span>
        <button
          type="button"
          class="torn-strip paper-shadow-sm mt-2 bg-card-coral px-4 py-2 text-[12px] font-medium text-neutral-950"
          @click="emit('done')"
        >
          开始对话
        </button>
      </section>

      <!-- 1. 手账票据袋抽卡 -->
      <section v-else class="sticker-wobble flex flex-col gap-3">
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
                印章密钥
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
                  @click="newInvite(true)"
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
                扫码入座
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
              :disabled="waiting"
              placeholder="例如 8 位码"
              class="paper-input flex-1 px-3 py-2 font-hand text-[16px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal disabled:opacity-60"
            />
            <button
              type="button"
              class="torn-strip paper-shadow-sm shrink-0 bg-card-coral px-4 py-2 text-[12px] font-medium text-neutral-950 disabled:opacity-60"
              :disabled="waiting"
              @click="connect"
            >
              连接座位
            </button>
          </div>

          <!--
            我发起之后，就只能等对方拍板了。
            结果**要等对方点了接受或拒绝**才有——发起不算数。
          -->
          <div
            v-if="awaiting"
            class="torn-scrap-2 paper-shadow-md flex flex-col items-center gap-2 bg-card-blue p-4"
          >
            <div
              class="heart-beat torn-scrap-1 flex h-10 w-10 items-center justify-center bg-card-rose"
              aria-hidden="true"
            >
              <svg class="h-5 w-5 text-cream-card" viewBox="0 0 24 24" fill="currentColor">
                <path
                  d="M12 20.3l-1.45-1.32C5.4 14.36 2 11.28 2 7.5 2 4.42 4.42 2 7.5 2c1.74 0 3.41.81 4.5 2.09C13.09 2.81 14.76 2 16.5 2 19.58 2 22 4.42 22 7.5c0 3.78-3.4 6.86-8.55 11.54L12 20.3z"
                />
              </svg>
            </div>
            <span class="text-[13px] font-medium text-ink-charcoal">
              {{
                awaiting.state === "accepted"
                  ? "配对成功"
                  : awaiting.state === "declined"
                    ? "对方拒绝了这次配对"
                    : "等待对方确认…"
              }}
            </span>
            <span class="text-center font-hand text-[12px] text-pencil-gray">
              {{
                awaiting.state === "redeemed"
                  ? "对方点了「确认配对」，这里就会变"
                  : awaiting.state === "declined"
                    ? "可以换一个码再试一次"
                    : "两个人的座位已经连上了"
              }}
            </span>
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
          @click="paired ? emit('done') : say('还没配上呢')"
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

    <!--
      对方来连我了：弹窗确认。

      **只能选拒绝或接受**——背景只是变暗，点了不会关。
      不是忘了做「以后再说」，是**故意不给**：
      有人来连你却没看见，等对方等到睡着，是很糟的体验。
    -->
    <Teleport to="body">
      <div v-if="asking" class="fixed inset-0 z-50 flex items-center justify-center p-6">
        <div class="absolute inset-0 bg-neutral-950/35" />
        <section
          class="sticker-wobble torn-scrap-1 paper-shadow-md relative flex w-full max-w-[320px] flex-col items-center gap-3 bg-cream-card px-6 pb-5 pt-9"
        >
          <span
            class="washi-tape absolute -top-1.5 left-1/2 h-3 w-12 -translate-x-1/2 -rotate-3"
            aria-hidden="true"
          />

          <!-- 对方头像：剪纸圆 + 名字首字 -->
          <div
            class="avatar-sway relative h-16 w-16 shrink-0"
            style="filter: drop-shadow(2px 2px 3px rgba(58, 42, 24, 0.18))"
          >
            <div
              class="scissor-circle flex h-16 w-16 items-center justify-center border-2 border-card-pink bg-card-yellow"
            >
              <span class="font-hand text-[24px] text-ink-charcoal">{{ peerInitial }}</span>
            </div>
          </div>

          <!-- 对方名字 -->
          <span class="text-[16px] font-medium text-ink-charcoal">
            {{ asking.peer_name ?? "对方" }}
          </span>

          <!-- 等待的爱心 -->
          <div
            class="heart-beat torn-scrap-2 flex h-11 w-11 items-center justify-center border-2 border-dashed border-cream-card bg-card-coral"
            aria-hidden="true"
          >
            <svg class="h-5 w-5 text-cream-card" viewBox="0 0 24 24" fill="currentColor">
              <path
                d="M12 20.3l-1.45-1.32C5.4 14.36 2 11.28 2 7.5 2 4.42 4.42 2 7.5 2c1.74 0 3.41.81 4.5 2.09C13.09 2.81 14.76 2 16.5 2 19.58 2 22 4.42 22 7.5c0 3.78-3.4 6.86-8.55 11.54L12 20.3z"
              />
            </svg>
          </div>

          <!-- 说清楚这是什么事 -->
          <p class="text-center text-[12px] font-light leading-relaxed text-ink-charcoal">
            {{ asking.peer_name ?? "对方" }} 想和你配对。<br />
            连上以后，你们可以互递悄悄话、共享约会足迹。<br />
            随时可以解除。
          </p>

          <!-- 两个按钮 -->
          <div class="flex w-full items-center justify-end gap-2 pt-1">
            <button
              type="button"
              class="paper-btn-tag paper-shadow-sm bg-cream-card px-3 py-1.5 text-[12px] text-pencil-gray"
              @click="answer(false)"
            >
              拒绝
            </button>
            <button
              type="button"
              class="torn-strip paper-shadow-sm bg-card-coral px-4 py-1.5 text-[12px] font-medium text-neutral-950"
              @click="answer(true)"
            >
              确认配对
            </button>
          </div>
        </section>
      </div>
    </Teleport>

    <ToastHost :message="toast.message" :visible="toast.visible" />
  </div>
</template>
