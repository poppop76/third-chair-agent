<script setup lang="ts">
/**
 * 登录注册页。
 *
 * ## 产品定下来的规矩
 *
 * - **手机号 + 密码**，不要手机验证码（费用原因）
 * - 登录一次长期不用重登（refresh 令牌 30~90 天，每次刷新轮换）
 * - 隐私状态是**标签**，不是开关——聊天记录本来就存在本地
 *
 * ## 原型的交互
 *
 * - 欢迎语可以「换一句」
 * - 「填入演示账号」
 * - 登录 / 注册两个 tab（注册多一个昵称字段）
 * - 密码显示/隐藏
 */
import { ref } from "vue";

import ToastHost from "@/components/ToastHost.vue";
import {
  accountBaseUrl,
  login,
  register,
  setAccountBaseUrl,
} from "@/engine/account";

const emit = defineEmits<{
  (e: "done"): void;   // 登录成功 → 进配对
  (e: "back"): void;  // 返回产品介绍
}>();

const QUOTES = [
  "「今天也辛苦啦，先坐下来喘口气」",
  "「有的话想说就说，没有也没关系」",
  "「这把椅子一直在这儿，不着急」",
];

const quote = ref(QUOTES[0]);
function nextQuote() {
  const i = QUOTES.indexOf(quote.value);
  quote.value = QUOTES[(i + 1) % QUOTES.length];
}

const mode = ref<"login" | "register">("login");
const phone = ref("");
const password = ref("");
const nickname = ref("");
const showPwd = ref(false);
const agreed = ref(true);
const busy = ref(false);

/**
 * 账号域服务器地址。
 *
 * 开源项目不替用户部署服务器——他们填自己的。
 * （等有了官方部署，这个入口可以退成「高级设置」。）
 */
const serverUrl = ref(accountBaseUrl());
// 默认收起：测试阶段地址已经填好了，不用每次都展开去点「记下」。
const showServer = ref(false);

function saveServer() {
  const u = serverUrl.value.trim().replace(/\/+$/, "");
  setAccountBaseUrl(u);
  serverUrl.value = u;
  showServer.value = false;
  say(u ? "服务器地址已记下" : "没填地址，登录会连不上");
}

const toast = ref({ message: "", visible: false });
let toastTimer: number | undefined;

function say(message: string) {
  toast.value = { message, visible: true };
  if (toastTimer) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    toast.value = { ...toast.value, visible: false };
  }, 1800);
}

function fillDemo() {
  phone.value = "13800000000";
  password.value = "demo1234";
  nickname.value = "林小鹿";
  say("已填入演示账号");
}

function switchMode(next: "login" | "register") {
  mode.value = next;
}

async function submit() {
  if (busy.value) return;
  if (!phone.value.trim()) {
    say("先填手机号");
    return;
  }
  if (password.value.length < 6) {
    say("密码至少 6 位");
    return;
  }
  if (!agreed.value) {
    say("得先同意私密边界公约");
    return;
  }

  if (!accountBaseUrl()) {
    showServer.value = true;
    say("先填账号服务器地址");
    return;
  }

  busy.value = true;
  try {
    const r =
      mode.value === "login"
        ? await login(phone.value.trim(), password.value)
        : await register(phone.value.trim(), password.value, nickname.value);
    if (!r.ok) {
      say(r.detail || "登录失败");
      return;
    }
    // 令牌在 account.ts 里已经存好了（login/register 内部就存）。
    emit("done");
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="kraft-workbench relative flex h-[100dvh] w-full flex-col overflow-hidden inset-top inset-bottom">
    <div class="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
      <div class="absolute -left-4 top-20 h-5 w-24 -rotate-12 bg-cream-card/20" />
      <div class="absolute -right-5 bottom-28 h-5 w-28 rotate-12 bg-cream-card/20" />
    </div>

    <!--
      顶栏只留一个返回。

      **页面标题不写在这里**——顶栏那点空间留给「回去」，
      标题写进内容的第一屏（下面那块），这样标题跟表单是挨着的，
      不用先看到「登 录」两个贴纸才知道这是干嘛的。
    -->
    <header class="relative z-20 flex shrink-0 items-center justify-between gap-2 px-4 pb-3 pt-7">
      <button
        type="button"
        class="paper-btn-tag paper-shadow-sm -rotate-1 bg-cream-card px-3 py-1 text-[13px] text-ink-charcoal"
        @click="emit('back')"
      >
        ← 返回
      </button>
      <span class="washi-tape rotate-1 px-2.5 py-1 text-[11px] leading-none text-ink-charcoal">
        私密手账 · 只有你看得见
      </span>
    </header>

    <main
      class="relative z-10 flex min-h-0 flex-1 flex-col justify-between gap-5 overflow-y-auto px-4 pb-8 pt-6 no-scrollbar"
    >
      <!-- 0. 页面标题：写在内容里，不在顶栏 -->
      <section class="flex flex-col gap-1.5">
        <h1 class="text-[23px] font-medium leading-tight text-ink-charcoal">
          {{ mode === "login" ? "回来啦，坐下吧" : "先给自己留个位子" }}
        </h1>
        <p class="font-hand text-[13px] leading-snug text-pencil-gray">
          {{
            mode === "login"
              ? "这台手机记得你 —— 手机号加密码就行，不用验证码"
              : "手机号加密码就好，不用验证码。名字只有你和 AI 看得见"
          }}
        </p>
      </section>

      <!-- 1. 顶部情绪便签欢迎条 -->
      <section
        class="sticker-wobble torn-scrap-2 paper-shadow-md rotate-1 flex items-center justify-between gap-3 bg-card-yellow p-3.5"
      >
        <div class="flex items-center gap-3">
          <div
            class="scissor-circle flex h-10 w-10 shrink-0 items-center justify-center border-2 border-cream-card bg-card-pink"
          >
            <svg class="h-5 w-5 text-ink-charcoal" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <circle cx="9" cy="10" r="1.4" />
              <circle cx="15" cy="10" r="1.4" />
              <path
                d="M8.5 14.5c1 1.4 2.2 2 3.5 2s2.5-.6 3.5-2"
                fill="none"
                stroke="currentColor"
                stroke-width="1.8"
                stroke-linecap="round"
              />
            </svg>
          </div>
          <div class="flex flex-col gap-0.5">
            <span class="text-[13px] font-medium text-ink-charcoal">第三把椅子正在等你</span>
            <p class="font-hand text-[13px] text-pencil-gray">{{ quote }}</p>
          </div>
        </div>
        <button
          type="button"
          class="paper-btn-tag paper-shadow-sm shrink-0 bg-cream-card px-2 py-1 text-[10px] text-ink-charcoal"
          @click="nextQuote"
        >
          换一句
        </button>
      </section>

      <!-- 2. 主登录/注册卡纸 -->
      <section
        class="sticker-wobble torn-scrap-1 paper-shadow-md relative flex flex-col gap-3.5 bg-cream-card p-4"
      >
        <span class="washi-tape absolute -top-1.5 left-6 h-3 w-8 -rotate-6" aria-hidden="true" />
        <span class="washi-tape absolute -top-1.5 right-6 h-3 w-8 rotate-6" aria-hidden="true" />

        <div class="flex items-center justify-between gap-2">
          <h1 class="text-[16px] font-medium text-ink-charcoal">
            {{ mode === "login" ? "欢迎回到手账桌" : "给自己起个手账名字" }}
          </h1>
          <button
            type="button"
            class="paper-btn-tag paper-shadow-sm rotate-1 bg-card-blue px-2 py-0.5 text-[10px] text-ink-charcoal"
            @click="fillDemo"
          >
            填入演示账号
          </button>
        </div>

        <div class="flex items-center gap-2.5">
          <button
            type="button"
            class="paper-btn-tag paper-shadow-sm px-3 py-1 text-[12px]"
            :class="
              mode === 'login'
                ? '-rotate-1 bg-card-yellow font-medium text-ink-charcoal'
                : 'rotate-1 bg-card-blue/75 text-pencil-gray'
            "
            @click="switchMode('login')"
          >
            密码登录
          </button>
          <button
            type="button"
            class="paper-btn-tag paper-shadow-sm px-3 py-1 text-[12px]"
            :class="
              mode === 'register'
                ? '-rotate-1 bg-card-yellow font-medium text-ink-charcoal'
                : 'rotate-1 bg-card-blue/75 text-pencil-gray'
            "
            @click="switchMode('register')"
          >
            新用户注册
          </button>
        </div>

        <form class="flex flex-col gap-3" @submit.prevent="submit">
          <div class="flex flex-col gap-1">
            <label for="phoneInput" class="text-[12px] font-medium text-ink-charcoal">手机号</label>
            <input
              id="phoneInput"
              v-model="phone"
              type="tel"
              inputmode="numeric"
              autocomplete="tel"
              placeholder="请输入 11 位手机号"
              class="paper-input w-full px-3 py-2 font-hand text-[15px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
            />
          </div>

          <div class="flex flex-col gap-1">
            <label for="pwdInput" class="text-[12px] font-medium text-ink-charcoal">登录密码</label>
            <div class="relative flex items-center">
              <input
                id="pwdInput"
                v-model="password"
                :type="showPwd ? 'text' : 'password'"
                autocomplete="current-password"
                placeholder="请输入至少 6 位密码"
                class="paper-input w-full px-3 py-2 pr-14 font-hand text-[15px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
              />
              <button
                type="button"
                class="paper-btn-tag paper-shadow-sm absolute right-2 bg-card-yellow px-2 py-0.5 text-[10px] text-ink-charcoal"
                @click="showPwd = !showPwd"
              >
                {{ showPwd ? "隐藏" : "显示" }}
              </button>
            </div>
          </div>

          <div v-if="mode === 'register'" class="flex flex-col gap-1">
            <label for="nickInput" class="text-[12px] font-medium text-ink-charcoal">手账昵称</label>
            <input
              id="nickInput"
              v-model="nickname"
              type="text"
              placeholder="例如：林小鹿（仅自己和 AI 可见）"
              class="paper-input w-full px-3 py-2 font-hand text-[15px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
            />
          </div>

          <div class="flex items-center justify-between pt-0.5 text-[11px] text-pencil-gray">
            <label class="inline-flex cursor-pointer items-center gap-1.5">
              <input
                v-model="agreed"
                type="checkbox"
                class="rounded border-ink-charcoal/40 text-ink-charcoal focus:ring-0"
              />
              <span>同意私密边界公约</span>
            </label>
            <button
              type="button"
              class="paper-btn-tag underline"
              @click="say('密码找回还没开放，暂时只能重新注册')"
            >
              忘记密码？
            </button>
          </div>

          <button
            type="submit"
            :disabled="busy"
            class="torn-strip paper-shadow-curl w-full bg-card-coral py-2.5 text-[14px] font-medium text-neutral-950 disabled:opacity-60"
          >
            {{ busy ? "正在…" : mode === "login" ? "登录并进入配对" : "注册并进入配对" }}
          </button>
        </form>
      </section>

      <!-- 3. 账号服务器地址（开源项目：用户填自己的） -->
      <section class="sticker-wobble torn-scrap-1 paper-shadow-sm flex flex-col gap-2 bg-cream-card p-3.5">
        <button
          type="button"
          class="flex items-center justify-between gap-2 text-left"
          @click="showServer = !showServer"
        >
          <span class="text-[12px] font-medium text-ink-charcoal">账号服务器地址</span>
          <span class="text-[11px] text-pencil-gray">{{ showServer ? "收起 ▲" : "设置 ▼" }}</span>
        </button>
        <div v-if="showServer" class="flex flex-col gap-2">
          <input
            v-model="serverUrl"
            type="url"
            inputmode="url"
            placeholder="http://127.0.0.1:8099"
            class="paper-input w-full px-3 py-2 font-hand text-[14px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
          />
          <button
            type="button"
            class="torn-strip paper-shadow-sm self-end bg-card-coral px-3.5 py-1 text-[11px] font-medium text-neutral-950"
            @click="saveServer"
          >
            记下
          </button>
        </div>
        <p v-else class="text-[11px] text-pencil-gray">
          {{ serverUrl || "还没配——登录会连不上" }}
        </p>
      </section>

      <!-- 4. 端侧安全贴纸条 -->
      <section class="sticker-wobble grid grid-cols-2 gap-2.5 pb-2">
        <div class="torn-scrap-2 paper-shadow-sm -rotate-1 flex flex-col gap-0.5 bg-card-blue p-3">
          <span class="text-[12px] font-medium text-ink-charcoal">端侧本地锁存</span>
          <span class="text-[10px] leading-snug text-ink-charcoal">原话不经第三方中转，对方永不可见</span>
        </div>
        <div class="torn-scrap-1 paper-shadow-sm rotate-1 flex flex-col gap-0.5 bg-card-pink p-3">
          <span class="text-[12px] font-medium text-ink-charcoal">可随时注销</span>
          <span class="text-[10px] leading-snug text-ink-charcoal">一键撕掉本地与云端记录，不留痕迹</span>
        </div>
      </section>
    </main>

    <ToastHost :message="toast.message" :visible="toast.visible" />
  </div>
</template>
