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
import { ref, watch } from "vue";

import ToastHost from "@/components/ToastHost.vue";
import {
  accountBaseUrl,
  connectionHint,
  login,
  register,
  setAccountBaseUrl,
  testAccountServer,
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

/**
 * 测试账号（**明文**）。
 *
 * 测试阶段就该省事：装上就能登，不用先注册一遍。
 * 上线前把这段、以及上面那个「填入演示账号」按钮一起删掉。
 */
const TEST_PHONE = "13800000000";
const TEST_PASSWORD = "chair12345";

const mode = ref<"login" | "register">("login");
const phone = ref(TEST_PHONE);
const password = ref(TEST_PASSWORD);
/** 注册时的二次确认。 */
const password2 = ref("");
const nickname = ref("");
const showPwd = ref(false);
const agreed = ref(true);
const busy = ref(false);

/**
 * 表单里的错误条。
 *
 * **常驻**，不是一闪而过的小提示——
 * 「手机号或密码不对」这种话，用户得来得及看清。
 */
const error = ref("");

/**
 * 服务器连接测试的结果。
 *
 * 单独一个状态，不跟表单错误混在一起——
 * 这两件事不是一回事：一个是填错了，一个是连不上。
 */
const serverCheck = ref<{ state: "idle" | "testing" | "ok" | "fail"; detail: string }>({
  state: "idle",
  detail: "",
});

/** 测一下账号服务器通不通。 */
async function testServer() {
  serverCheck.value = { state: "testing", detail: "正在试…" };
  const r = await testAccountServer(serverUrl.value);
  if (r.ok) {
    serverCheck.value = { state: "ok", detail: r.detail };
    return;
  }
  const hint = connectionHint(serverUrl.value);
  serverCheck.value = {
    state: "fail",
    detail: hint ? `${r.detail}。${hint}` : r.detail,
  };
}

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

function switchMode(next: "login" | "register") {
  mode.value = next;
  error.value = "";
}

async function submit() {
  if (busy.value) return;
  error.value = "";

  if (!phone.value.trim()) {
    error.value = "先填手机号";
    return;
  }
  if (password.value.length < 6) {
    error.value = "密码至少 6 位";
    return;
  }
  // 注册要多输一遍——输错了改不回来（没有找回功能）。
  if (mode.value === "register" && password.value !== password2.value) {
    error.value = "两次输入的密码不一样";
    return;
  }
  if (!agreed.value) {
    error.value = "得先同意私密边界公约";
    return;
  }

  if (!accountBaseUrl()) {
    showServer.value = true;
    error.value = "还没配账号服务器地址，登录会连不上";
    return;
  }

  busy.value = true;
  try {
    const r =
      mode.value === "login"
        ? await login(phone.value.trim(), password.value)
        : await register(phone.value.trim(), password.value, nickname.value);
    if (!r.ok) {
      // **留在表单里**，不只是一闪而过的小提示。
      error.value = r.detail || (mode.value === "login" ? "登录失败" : "注册失败");
      return;
    }
    // 令牌在 account.ts 里已经存好了（login/register 内部就存）。
    emit("done");
  } catch (err) {
    error.value = `出了点问题：${(err as Error).message}`;
  } finally {
    busy.value = false;
  }
}

// 用户一改输入，上一条错误就作废了——
// 留着它会让人以为「我改了还是错的」。
watch([phone, password, password2], () => {
  if (error.value) error.value = "";
});

// 地址改了，之前的连通性结果就不作数了。
watch(serverUrl, () => {
  serverCheck.value = { state: "idle", detail: "" };
});
</script>

<template>
  <div class="kraft-workbench relative flex h-[100dvh] w-full flex-col overflow-hidden inset-top inset-bottom">
    <div class="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
      <div class="absolute -left-4 top-20 h-5 w-24 -rotate-12 bg-cream-card/20" />
      <div class="absolute -right-5 bottom-28 h-5 w-28 rotate-12 bg-cream-card/20" />
    </div>

    <!--
      顶栏只有一句话，**没有返回按钮**。

      介绍页只在首次安装 / 升级后出现——登录页的「← 返回」指向一个
      大部分时候根本不存在的地方：按了要么没反应，要么把介绍页翻出来。

      要往回走，用**系统侧滑返回**就行（那边会回到介绍页，
      或者直接退出 App），那是手机该有的手势。
    -->
    <header class="relative z-20 flex shrink-0 items-center justify-end gap-2 px-4 pb-3 pt-7">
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

        <h1 class="text-[16px] font-medium text-ink-charcoal">
          {{ mode === "login" ? "欢迎回到手账桌" : "给自己起个手账名字" }}
        </h1>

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
          <!--
            标签在框的**下面**。

            标签是这格的说明，不是这格的标题——
            先看到要填的地方，再看到这格填什么。
          -->
          <div class="flex flex-col gap-1">
            <input
              id="phoneInput"
              v-model="phone"
              type="tel"
              inputmode="numeric"
              autocomplete="tel"
              placeholder="请输入 11 位手机号"
              :aria-invalid="!!error"
              class="paper-input w-full px-3 py-2 font-hand text-[15px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
              :class="error ? 'border-red-800/60' : ''"
            />
            <label for="phoneInput" class="text-[11px] text-pencil-gray">手机号</label>
          </div>

          <div class="flex flex-col gap-1">
            <div class="relative flex items-center">
              <input
                id="pwdInput"
                v-model="password"
                :type="showPwd ? 'text' : 'password'"
                :autocomplete="mode === 'register' ? 'new-password' : 'current-password'"
                placeholder="请输入至少 6 位密码"
                :aria-invalid="!!error"
                class="paper-input w-full px-3 py-2 pr-14 font-hand text-[15px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
                :class="error ? 'border-red-800/60' : ''"
              />
              <button
                type="button"
                class="paper-btn-tag paper-shadow-sm absolute right-2 bg-card-yellow px-2 py-0.5 text-[10px] text-ink-charcoal"
                @click="showPwd = !showPwd"
              >
                {{ showPwd ? "隐藏" : "显示" }}
              </button>
            </div>
            <label for="pwdInput" class="text-[11px] text-pencil-gray">
              {{ mode === "login" ? "登录密码" : "设个密码" }}
            </label>
          </div>

          <div v-if="mode === 'register'" class="flex flex-col gap-1">
            <input
              id="nickInput"
              v-model="nickname"
              type="text"
              placeholder="例如：林小鹿（仅自己和 AI 可见）"
              class="paper-input w-full px-3 py-2 font-hand text-[15px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
            />
            <label for="nickInput" class="text-[11px] text-pencil-gray">
              手账昵称（只有你和 AI 看得见）
            </label>
          </div>

          <!--
            注册的二次确认。

            输错密码注册 = 用户以为自己注册了，登录时才发现密码不对，
            而且**改不回来**（还没有找回功能）。
          -->
          <div v-if="mode === 'register'" class="flex flex-col gap-1">
            <input
              id="pwd2Input"
              v-model="password2"
              :type="showPwd ? 'text' : 'password'"
              autocomplete="new-password"
              placeholder="确认一下刚才那个"
              :aria-invalid="!!error"
              class="paper-input w-full px-3 py-2 font-hand text-[15px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
              :class="error ? 'border-red-800/60' : ''"
            />
            <label for="pwd2Input" class="text-[11px] text-pencil-gray">再输一遍密码</label>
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

          <!--
            错误条。

            **常驻**，不是一闪而过的小提示：
            「手机号或密码不对」这种话，用户得来得及看清。
            用户一改输入它就消失（watch 在脚本里）——
            留着会让人以为「我改了还是错的」。
          -->
          <div
            v-if="error"
            role="alert"
            class="torn-scrap-1 flex items-start gap-2 border border-red-800/40 bg-card-coral/25 px-3 py-2"
          >
            <span class="text-[13px] font-medium leading-snug text-red-900">!</span>
            <span class="text-[12px] leading-snug text-red-900">{{ error }}</span>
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
        <div class="flex items-center justify-between gap-2">
          <span class="text-[12px] font-medium text-ink-charcoal">账号服务器地址</span>
          <div class="flex items-center gap-1.5">
            <!--
              测试连接。

              「连不上账号服务器」这句话本身不解决问题——
              是地址写错了、服务器没起，还是手机连不到电脑？
              按一下就知道。

              测的是 /v1/health（公开端点，不要令牌），
              所以它验的是「地址对不对 + 服务器在不在 + 手机能不能连上」。
            -->
            <button
              type="button"
              :disabled="serverCheck.state === 'testing'"
              class="paper-btn-tag paper-shadow-sm shrink-0 bg-card-blue px-2.5 py-1 text-[10px] font-medium text-ink-charcoal disabled:opacity-60"
              @click="testServer"
            >
              {{ serverCheck.state === "testing" ? "测着…" : "测试连接" }}
            </button>
            <button
              type="button"
              class="paper-btn-tag shrink-0 px-2 py-1 text-[10px] text-pencil-gray"
              @click="showServer = !showServer"
            >
              {{ showServer ? "收起 ▲" : "设置 ▼" }}
            </button>
          </div>
        </div>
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

        <!-- 连接测试的结果：常驻，说清楚通没通、下一步怎么办 -->
        <p
          v-if="serverCheck.state !== 'idle'"
          class="text-[11px] leading-snug"
          :class="
            serverCheck.state === 'ok'
              ? 'text-emerald-800'
              : serverCheck.state === 'fail'
                ? 'text-red-900'
                : 'text-pencil-gray'
          "
        >
          {{
            serverCheck.state === "ok" ? "✓ " : serverCheck.state === "fail" ? "✗ " : "… "
          }}{{ serverCheck.detail }}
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
