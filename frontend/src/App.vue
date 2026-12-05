<script setup lang="ts">
/**
 * 应用外壳。
 *
 * 浏览器里跑的时候外面套一圈「桌面」底色，手机区域居中；
 * 打进 APK（Capacitor）之后外层就是全屏，多余的底色被 safe-area 吃掉。
 */
import ChatScreen from "./screens/ChatScreen.vue";
</script>

<template>
  <div
    class="mx-auto flex min-h-[100dvh] w-full max-w-[430px] flex-col overflow-hidden bg-kraft-paper font-clean text-ink-charcoal antialiased selection:bg-card-pink/60 shadow-[0_0_0_1px_rgba(58,42,24,0.08)]"
  >
    <ChatScreen />
  </div>
</template>
