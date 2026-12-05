<script setup lang="ts">
/**
 * 剪纸圆头像。
 *
 * 原型里是一个 clip-path 剪出来的粉色圆（scissor-circle），
 * 里面画一张带笑脸的纸片——「桌边那把空椅子」。
 */
</script>

<template>
  <div
    class="relative h-11 w-11 shrink-0"
    style="filter: drop-shadow(2px 2px 3px rgba(58,42,24,0.18));"
    aria-hidden="true"
  >
    <div
      class="scissor-circle flex h-11 w-11 items-center justify-center border-2 border-cream-card bg-card-pink"
    >
      <svg class="h-6 w-6 text-ink-charcoal" viewBox="0 0 24 24" fill="currentColor">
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
  </div>
</template>
