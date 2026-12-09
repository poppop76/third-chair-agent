<script setup lang="ts">
/**
 * 左右滑动的开关。
 *
 * ## 样式不变，交互改成点
 *
 * 原来是**按住拖**：拖到哪儿就是哪儿，拖一半松手弹回去。
 * 但真机上这个手势很别扭——控件小、目标窄，
 * 拖到一半容易误触，而且用户得先看懂「要拖」才知道能开。
 *
 * 现在：**点一下就切**。样子还是那个会滑过去的开关，
 * 所以「现在是开还是关」照样一眼看得见。
 */
import { computed } from "vue";

const props = withDefaults(
  defineProps<{
    modelValue: boolean;
    disabled?: boolean;
    label?: string;
  }>(),
  { disabled: false, label: "" },
);

const emit = defineEmits<{ (e: "update:modelValue", v: boolean): void }>();

const TRACK_W = 44;
const KNOB = 18;

const pos = computed(() => (props.modelValue ? 1 : 0));

function knobLeft(): number {
  return pos.value * (TRACK_W - KNOB - 4) + 2;
}

function toggle() {
  if (props.disabled) return;
  emit("update:modelValue", !props.modelValue);
}
</script>

<template>
  <button
    type="button"
    role="switch"
    :aria-checked="modelValue"
    :aria-label="label"
    :disabled="disabled"
    class="relative shrink-0 rounded-full transition-colors disabled:opacity-50"
    :style="{
      width: `${TRACK_W}px`,
      height: `${KNOB + 8}px`,
      background: modelValue ? '#1F9D55' : '#C9C2B4',
    }"
    @click="toggle"
  >
    <span
      class="pointer-events-none absolute top-1/2 block rounded-full bg-white shadow-[0_1px_3px_rgba(0,0,0,0.35)] transition-[left] duration-150"
      :style="{
        width: `${KNOB}px`,
        height: `${KNOB}px`,
        left: `${knobLeft()}px`,
        transform: 'translateY(-50%)',
      }"
    />
  </button>
</template>

