<script setup lang="ts">
/**
 * 应用外壳 + 导航。
 *
 * ## 为什么自己写状态机，不引 vue-router
 *
 * 这个 App 只有 8 个屏，其中 4 个是平级的 Tab，4 个是流程屏。
 * 路由库能做的事，这里几个 ref 就能做完，还少一个依赖。
 *
 * ## 屏的分类
 *
 * - **启动屏**：打开 App 的那一秒。只演一遍就消失。
 * - **流程屏**：产品介绍 / 登录注册 / 双人配对。走完就往前。
 * - **Tab 屏**：对话 / 足迹地图 / 记忆手账 / 我的。随时能切。
 *
 * ## 启动时去哪一屏
 *
 * 不是每次都一样。判据在 `decideStart()`：
 *
 *   没登录 -> 介绍页（**只在第一次装 / 升级后**出现）-> 登录页
 *   已登录 -> 直接进 App（回上次待的地方）
 *
 * 介绍页的展示条件：本地记的「看过的版本」跟当前版本对不上才出现。
 * 天天打开的老用户不该每次都被科普一遍。
 *
 * ## 返回键
 *
 * 规则写在 `backStack` 里——**每一项是「返回时要去哪」**，不是「从哪来」。
 * 这样「配对页返回到主界面」这种不符合直觉的规则也能直说。
 *
 *   介绍页 -> []            退到最外头 = 退出 App
 *   登录页 -> [介绍页]      退回介绍页
 *   配对页 -> [主界面]      退回 Tab 区
 *   主界面 -> []            退出 App
 */
import { computed, onMounted, onUnmounted, ref, watch } from "vue";

import LaunchScreen from "./components/LaunchScreen.vue";
import ToastHost from "./components/ToastHost.vue";
import ChatScreen from "./screens/ChatScreen.vue";
import IntroScreen from "./screens/IntroScreen.vue";
import LoginScreen from "./screens/LoginScreen.vue";
import MapScreen from "./screens/MapScreen.vue";
import MeScreen from "./screens/MeScreen.vue";
import MemoryScreen from "./screens/MemoryScreen.vue";
import PairScreen from "./screens/PairScreen.vue";
import { isLoggedIn } from "./engine/account";
import { currentBinding } from "./engine/binding";
import { exitApp, setBackHandler, setupBackButton } from "./engine/back";
import { setupInsets } from "./engine/insets";
import {
  ensureBackgroundCollection,
  notifySystem,
  processStartedAt,
} from "./engine/native";
import { startPairWatcher } from "./engine/pairWatcher";
import { mePageRequest, meSubPage, type MePage } from "./engine/nav";
import { fontClass, loadPrefs, sizeClass } from "./engine/prefs";
import { items as toastItems } from "./engine/toast";
import { APP_VERSION } from "./version";

type Tab = "chat" | "map" | "memory" | "me";
/** 屏。`main` 表示在 Tab 区里。 */
type Screen = "launch" | "intro" | "login" | "pair" | "main";

/**
 * 返回栈的每一项 = **返回时要去哪**。
 *
 * - `"intro"` / `"login"` / `"pair"`：流程屏
 * - `"main:chat"`：某个 Tab
 * - `"main:me:model"`：某个 Tab 里的某个设置子页
 *
 * ## 为什么设置子页也要进栈
 *
 * 系统返回键必须能退子页——不然在「模型与 API」里按返回，
 * 整个 App 直接退出（用户以为按返回只是退出这一页）。
 *
 * ## 为什么写成 "main:me" 这种带前缀的字符串
 *
 * 因为 Tab 和屏要**一起**记（回到 Tab 的同时要回到某个子页）。
 * 用一个字符串比用嵌套对象省事，解析也就一行。
 */
type Ret =
  | "intro"
  | "login"
  | "pair"
  | "main"
  | `main:${Tab}`
  | `main:${Tab}:${MePage}`;

const screen = ref<Screen>("launch");
const tab = ref<Tab>("chat");

/**
 * 返回栈。
 *
 * 每一项是「返回时要去哪」。不是「从哪来」——
 * 因为配对页的返回目标是主界面（Tab 区），不是来处。
 */
const backStack = ref<Ret[]>([]);

/** 字体/字号偏好：全局生效，所以挂在根上。 */
const prefs = ref(loadPrefs());
const rootClass = computed(() => [fontClass(prefs.value.font), sizeClass(prefs.value.size)]);

/** 「已经看过哪一版的介绍页」。 */
const INTRO_SEEN_KEY = "tc_intro_seen";

/** 开发通道（?flow= / ?screen=）指定过要去哪。 */
const devOverride = ref(false);

/**
 * 「刚才切到后台过」的时刻（毫秒），记在 **localStorage** 里。
 *
 * ## 为什么要记在 localStorage，不放内存里
 *
 * 系统为了省内存会把 Activity 重建 —— **网页整个重载**，
 * 内存里的标志位就没了。于是从后台回来还是会重播启动动画。
 *
 * 记在 localStorage 里就不会丢。
 *
 * 但光有时刻还不够：进程被杀后重开，localStorage 里还留着上次的时刻。
 * 所以还要跟「进程启动时刻」比一下（见 processStartedAt）：
 *   切到后台的时刻 **晚于** 进程启动的时刻 -> 是回来的，不是新的。
 */
const RESUME_FLAG = "tc_bg_at";

/** 启动页要不要跳过（从后台回来时跳过）。 */
const skipLaunch = ref(false);

/**
 * 上次停在哪儿（Tab + 设置子页）。
 *
 * ## 为什么要记
 *
 * 用户说「退出后再打开，并不是原来的界面，变成了聊天界面，
 * 就像重新点开就是重新启动软件一样」。
 *
 * 退出有两种：
 *   - 退到后台（moveTaskToBack）—— 进程还在，界面自然还在；
 *   - 进程被系统杀了 —— 再打开是**全新启动**，状态全没。
 *
 * 第二种也常见（内存不够、用户划掉任务）。所以要把
 * 「停在哪儿」记下来，下次打开直接回到那儿。
 */
const LAST_PLACE_KEY = "tc_last_place";

function savePlace(): void {
  try {
    localStorage.setItem(
      LAST_PLACE_KEY,
      JSON.stringify({ tab: tab.value, sub: meSubPage.value }),
    );
  } catch {
    /* 存不了就算了。 */
  }
}

function loadPlace(): { tab: Tab; sub: MePage } | null {
  try {
    const raw = localStorage.getItem(LAST_PLACE_KEY);
    if (!raw) return null;
    const d = JSON.parse(raw) as { tab?: string; sub?: string };
    const t = d.tab as Tab;
    if (!["chat", "map", "memory", "me"].includes(t)) return null;
    return { tab: t, sub: (d.sub || "") as MePage };
  } catch {
    return null;
  }
}

function markBackgrounded(): void {
  try {
    localStorage.setItem(RESUME_FLAG, String(Date.now()));
  } catch {
    /* 存不了就存不了（最多多播一次动画）。 */
  }
}

function backgroundedAt(): number {
  try {
    return Number(localStorage.getItem(RESUME_FLAG) ?? "0") || 0;
  } catch {
    return 0;
  }
}

function introSeen(): boolean {
  try {
    return window.localStorage.getItem(INTRO_SEEN_KEY) === APP_VERSION;
  } catch {
    return true; // 存不了就别烦用户了
  }
}

function markIntroSeen() {
  try {
    window.localStorage.setItem(INTRO_SEEN_KEY, APP_VERSION);
  } catch {
    /* 存不了就下次再展示一次，无所谓。 */
  }
}

/** 去某一屏，并指定「返回时去哪」。 */
function goto(next: Screen, backTo: Ret[] = []) {
  screen.value = next;
  backStack.value = backTo;
}

/**
 * 返回键。
 *
 * 栈空了就退出 App；栈里有东西就退到那里。
 */
function back() {
  const prev = backStack.value[backStack.value.length - 1];
  if (!prev) {
    void exitApp();
    return;
  }
  backStack.value = backStack.value.slice(0, -1);
  if (prev === "intro" || prev === "login" || prev === "pair") {
    screen.value = prev;
    return;
  }
  if (prev === "main") {
    screen.value = "main";
    return;
  }
  const parts = prev.split(":");
  tab.value = parts[1] as Tab;
  screen.value = "main";
  meSubPage.value = (parts[2] as MePage) || "";
}

/** 打开「我的」里的某个子页。返回时回到 fromTab 原来所在的地方。 */
function openMeSub(page: MePage, fromTab: Tab = tab.value) {
  backStack.value = [...backStack.value, `main:${fromTab}` as Ret];
  tab.value = "me";
  screen.value = "main";
  meSubPage.value = page;
  savePlace();
}

/**
 * 退出设置子页（子页里的「‹ 返回」按钮）。
 *
 * 走**同一个**返回栈——不然「按钮返回」和「系统返回键」会退到不同地方，
 * 用户会觉得这 App 精神分裂。
 */
function closeMeSub() {
  const last = backStack.value[backStack.value.length - 1];
  if (last && last.startsWith("main:")) {
    backStack.value = backStack.value.slice(0, -1);
    const parts = last.split(":");
    tab.value = parts[1] as Tab;
  }
  meSubPage.value = "";
  screen.value = "main";
}

function goTab(next: Tab) {
  tab.value = next;
  screen.value = "main";
  // 切 Tab 不进返回栈——在「我的」里翻到「对话」不该能退回去。
  backStack.value = [];
  // 换 Tab 就退出设置子页（子页属于「我的」）。
  meSubPage.value = "";
  savePlace();
}

/** 去配对页。返回时回主界面。 */
function openPair() {
  goto("pair", ["main"]);
}

/**
 * 登录成功之后去哪。
 *
 * 刚登录进来的用户还没配对 -> 让他去配对（可以跳过）。
 * 已经配好了 -> 直接进 App。
 */
async function afterLogin() {
  try {
    const b = await currentBinding();
    if (b?.bound) goto("main");
    else goto("pair", ["main"]);
  } catch {
    goto("pair", ["main"]);
  }
}

/**
 * 启动时去哪一屏。
 *
 * 已登录 -> 直接进 App（配没配对都进；没配对的话，
 * 「我的」页顶上会有一个「还没配对」的卡片，点它能去配）。
 * 没登录 -> 介绍页（只在该展示的时候）-> 登录页。
 */
async function decideStart() {
  // 开发通道指定过要去哪就别自作主张。
  // （不然 ?flow=login 会被这里改回去，调试的时候很迷惑。）
  //
  // 注意是 **.value** —— ref 对象本身永远为真，
  // 写成 `if (devOverride)` 的话这里恒成立，App 会永远停在启动页。
  if (devOverride.value) return;
  if (!isLoggedIn()) {
    goto(introSeen() ? "login" : "intro");
    return;
  }
  // 回到上次待着的地方（没记过就在对话页）。
  const place = loadPlace();
  if (place) {
    tab.value = place.tab;
    meSubPage.value = place.sub;
    // **不是新开的**——不重播启动动画。
    skipLaunch.value = true;
  }
  goto("main");
}

/**
 * 从后台回到前台。
 *
 * 两件事：
 *   1. **后台采集得还活着**——系统为了省内存可能把服务杀了，
 *      回来就得起一次（不然用户「在公司待了一上午」却只有几个点）。
 *   2. 什么提示都不弹——回来就是回到刚才那屏。
 */
async function onResume(): Promise<void> {
  void ensureBackgroundCollection();
}

// ---------------------------------------------------------------- 配对推送

let stopWatcher: (() => void) | null = null;
let stopInsets: (() => void) | null = null;
let stopBack: (() => void) | null = null;

onMounted(async () => {
  // 记着「切到后台过」这件事。
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") markBackgrounded();
    else void onResume();
  });

  // 从后台回来的：**不重播启动动画**，直接回到刚才那屏。
  const bgAt = backgroundedAt();
  const procStart = await processStartedAt();
  if (bgAt > 0 && (procStart === 0 || bgAt > procStart)) {
    skipLaunch.value = true;
    void decideStart();
  }

  stopInsets = setupInsets();
  stopBack = setupBackButton();
  setBackHandler(() => {
    // 返回键这条链路跨了原生和网页两条边界。
    // 两边都留一句日志（网页这边的会出现在 logcat 的 chromium 标签里），
    // 出问题时能一眼看出「到底谁没接住」。
    console.log("[TCBack] 返回键 ->", screen.value);
    back();
    return true;
  });

  // 开发通道：?screen=map / ?flow=login 直接进某一屏。
  const params = new URLSearchParams(window.location.search);
  const s = params.get("screen");
  if (s === "chat" || s === "map" || s === "memory" || s === "me") {
    tab.value = s;
    screen.value = "main";
    devOverride.value = true;
  }
  const f = params.get("flow");
  if (f === "intro" || f === "login" || f === "pair") {
    screen.value = f;
    devOverride.value = true;
  }

  // 别的屏请求「去某个设置页」（比如对话页降级时的「去填一下」）。
  // 请求**带上来源 Tab**，返回时才回得去原处。
  watch(mePageRequest, (v) => {
    if (!v) return;
    const from = tab.value;
    mePageRequest.value = "";
    openMeSub(v, from);
  });

  // 足迹这种数据该在后台默默记着，用户不该记得去点一下地图。
  void ensureBackgroundCollection();

  stopWatcher = startPairWatcher({
    onRequest: (r) => {
      if (!isLoggedIn()) return;
      void notifySystem(
        "有人来连你了",
        `${r.peer_name ?? "对方"} 想和你配对，点一下去确认。`,
      );
      openPair();
    },
    onResult: (r) => {
      if (!isLoggedIn()) return;
      if (r.state === "accepted") {
        void notifySystem("配对成功", "对方接受了你的配对请求。");
      } else if (r.state === "declined") {
        void notifySystem("配对没成", "对方拒绝了这次配对。");
      }
    },
  });
});

onUnmounted(() => {
  stopWatcher?.();
  stopInsets?.();
  stopBack?.();
  setBackHandler(null);
});
</script>

<template>
  <div
    class="mx-auto flex h-[100dvh] w-full max-w-[430px] flex-col overflow-hidden bg-kraft-paper font-clean text-ink-charcoal antialiased selection:bg-card-pink/60"
    :class="rootClass"
  >
    <!--
      全局提示条。

      放在**上面**（状态栏下面），按级别分样式。
      之前每页各有一个小 toast 在**下面**，1.8 秒就没了，
      错误和成功长得一模一样——用户根本看不出出了什么事。
    -->
    <ToastHost :items="toastItems" />
    <!--
      启动页。

      **从后台回来时跳过**（skipLaunch）—— 那是「回到刚才那个 App」，
      不是「重新启动」。
    -->
    <LaunchScreen v-if="screen === 'launch' && !skipLaunch" @done="decideStart" />

    <!-- 流程屏 -->
    <IntroScreen
      v-else-if="screen === 'intro'"
      @enter="markIntroSeen(); goto('login', ['intro'])"
    />
    <LoginScreen
      v-else-if="screen === 'login'"
      @done="afterLogin"
      @back="back"
    />
    <PairScreen
      v-else-if="screen === 'pair'"
      @done="goto('main')"
      @back="back"
      @skip="goto('main')"
    />

    <!-- Tab 屏 -->
    <ChatScreen v-else-if="tab === 'chat'" @change="goTab" />
    <MapScreen v-else-if="tab === 'map'" @change="goTab" />
    <MemoryScreen v-else-if="tab === 'memory'" @change="goTab" />
    <MeScreen
      v-else
      @change="goTab"
      @pair="openPair"
      @open-sub="openMeSub"
      @close-sub="closeMeSub"
    />
  </div>
</template>
