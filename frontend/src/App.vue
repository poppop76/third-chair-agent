<script setup lang="ts">
/**
 * 应用外壳 + 导航。
 *
 * ## 为什么自己写状态机，不引 vue-router
 *
 * 这个 App 只有 7 个屏，其中 4 个是平级的 Tab，3 个是流程屏（介绍 → 登录 → 配对）。
 * 路由库能做的事，这里一个 ref 就能做完，还少一个依赖。
 *
 * ## 屏的分类
 *
 * - **流程屏**：产品介绍 / 登录注册 / 双人配对。走完就往前，不再回来。
 * - **Tab 屏**：对话 / 足迹地图 / 记忆手账 / 我的。随时能切。
 */
import { computed, onMounted, ref } from "vue";

import ChatScreen from "./screens/ChatScreen.vue";
import IntroScreen from "./screens/IntroScreen.vue";
import LoginScreen from "./screens/LoginScreen.vue";
import MapScreen from "./screens/MapScreen.vue";
import MeScreen from "./screens/MeScreen.vue";
import MemoryScreen from "./screens/MemoryScreen.vue";
import PairScreen from "./screens/PairScreen.vue";
import { fontClass, loadPrefs, sizeClass } from "./engine/prefs";

type Tab = "chat" | "map" | "memory" | "me";
type Flow = "intro" | "login" | "pair";

/** 流程屏。null = 已经进 App 了。 */
const flow = ref<Flow | null>("intro");
const tab = ref<Tab>("chat");

/** 字体/字号偏好：全局生效，所以挂在根上。 */
const prefs = ref(loadPrefs());
const rootClass = computed(() => [fontClass(prefs.value.font), sizeClass(prefs.value.size)]);

/**
 * 从 URL 参数直接进某一屏（开发时省得点）。
 * ?screen=map / ?flow=login
 */
onMounted(() => {
  const params = new URLSearchParams(window.location.search);
  const s = params.get("screen");
  if (s === "chat" || s === "map" || s === "memory" || s === "me") {
    flow.value = null;
    tab.value = s;
  }
  const f = params.get("flow");
  if (f === "intro" || f === "login" || f === "pair") {
    flow.value = f;
  }
});

function goTab(next: Tab) {
  flow.value = null;
  tab.value = next;
}
</script>

<template>
  <div
    class="mx-auto flex min-h-[100dvh] w-full max-w-[430px] flex-col overflow-hidden bg-kraft-paper font-clean text-ink-charcoal antialiased selection:bg-card-pink/60"
    :class="rootClass"
  >
    <!-- 流程屏 -->
    <IntroScreen
      v-if="flow === 'intro'"
      @enter="flow = 'login'"
      @pair="flow = 'pair'"
      @skip="flow = null"
    />
    <LoginScreen
      v-else-if="flow === 'login'"
      @done="flow = 'pair'"
      @back="flow = 'intro'"
      @skip="flow = null"
    />
    <PairScreen
      v-else-if="flow === 'pair'"
      @done="flow = null"
      @back="flow = 'login'"
      @skip="flow = null"
    />

    <!-- Tab 屏 -->
    <ChatScreen v-else-if="tab === 'chat'" @change="goTab" />
    <MapScreen v-else-if="tab === 'map'" @change="goTab" />
    <MemoryScreen v-else-if="tab === 'memory'" @change="goTab" />
    <MeScreen v-else @change="goTab" />
  </div>
</template>
