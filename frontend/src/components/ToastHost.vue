<script setup lang="ts">
/** 轻提示。原型里是个浮在底部的小纸片，1.8 秒后自己淡掉。 */
defineProps<{ message: string; visible: boolean }>();
</script>

<template>
  <Transition
    enter-active-class="transition-opacity duration-200"
    enter-from-class="opacity-0"
    leave-active-class="transition-opacity duration-200"
    leave-to-class="opacity-0"
  >
    <div
      v-if="visible"
      class="paper-shadow-md pointer-events-none fixed bottom-28 left-1/2 z-40 -translate-x-1/2 whitespace-nowrap bg-cream-card px-3.5 py-1.5 text-[11px] text-ink-charcoal"
    >
      {{ message }}
    </div>
  </Transition>
</template>
