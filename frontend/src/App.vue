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
import { computed, onMounted, onUnmounted, ref } from "vue";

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
import { notifySystem } from "./engine/native";
import { startPairWatcher } from "./engine/pairWatcher";
import { fontClass, loadPrefs, sizeClass } from "./engine/prefs";
import { items as toastItems } from "./engine/toast";
import { APP_VERSION } from "./version";

type Tab = "chat" | "map" | "memory" | "me";
/** 屏。`main` 表示在 Tab 区里。 */
type Screen = "launch" | "intro" | "login" | "pair" | "main";

const screen = ref<Screen>("launch");
const tab = ref<Tab>("chat");

/**
 * 返回栈。
 *
 * 每一项是「返回时要去哪」。不是「从哪来」——
 * 因为配对页的返回目标是主界面（Tab 区），不是来处。
 */
const backStack = ref<Screen[]>([]);

/** 字体/字号偏好：全局生效，所以挂在根上。 */
const prefs = ref(loadPrefs());
const rootClass = computed(() => [fontClass(prefs.value.font), sizeClass(prefs.value.size)]);

/** 「已经看过哪一版的介绍页」。 */
const INTRO_SEEN_KEY = "tc_intro_seen";

/** 开发通道（?flow= / ?screen=）指定过要去哪。 */
const devOverride = ref(false);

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
function goto(next: Screen, backTo: Screen[] = []) {
  screen.value = next;
  backStack.value = backTo;
}

/** 返回键。栈空了就退出 App。 */
function back() {
  const prev = backStack.value[backStack.value.length - 1];
  if (!prev) {
    void exitApp();
    return;
  }
  backStack.value = backStack.value.slice(0, -1);
  screen.value = prev;
}

function goTab(next: Tab) {
  tab.value = next;
  screen.value = "main";
  // 切 Tab 不进返回栈——在「我的」里翻到「对话」不该能退回去。
  backStack.value = [];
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
  goto("main");
}

// ---------------------------------------------------------------- 配对推送

let stopWatcher: (() => void) | null = null;
let stopInsets: (() => void) | null = null;
let stopBack: (() => void) | null = null;

onMounted(() => {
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
    <!-- 启动页 -->
    <LaunchScreen v-if="screen === 'launch'" @done="decideStart" />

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
    <MeScreen v-else @change="goTab" @pair="openPair" />
  </div>
</template>
