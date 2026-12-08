<script setup lang="ts">
/**
 * 左右滑动的开关。
 *
 * ## 为什么不用普通的「开/关」按钮
 *
 * 那种按钮点了就切，**没有中间状态**——用户点了才知道切没切成。
 * 滑动开关把「拖到哪儿就是哪儿」摆出来：
 * 拖一半松手就弹回去，一眼就知道没生效。
 *
 * ## 交互
 *
 *   - 按住 knob 拖：knob 跟着手指走
 *   - 松手：过了阈值就切换，没过就弹回去
 *   - 点一下 knob：直接切换（照顾懒得拖的人）
 *   - 键盘：空格/回车切换
 */
import { computed, ref } from "vue";

const props = withDefaults(
  defineProps<{
    modelValue: boolean;
    disabled?: boolean;
    label?: string;
  }>(),
  { disabled: false, label: "" },
);

const emit = defineEmits<{ (e: "update:modelValue", v: boolean): void }>();

/** 拖动中：knob 的位置（0~1）。 */
const drag = ref<number | null>(null);
/** 按下时的位置和起点。 */
const startX = ref(0);
const startPos = ref(0);

const TRACK_W = 44;
const KNOB = 18;
/** 过了这个比例就算「开」。 */
const THRESHOLD = 0.55;

const pos = computed(() => {
  if (drag.value !== null) return drag.value;
  return props.modelValue ? 1 : 0;
});

function knobLeft(): number {
  return pos.value * (TRACK_W - KNOB - 4) + 2;
}

function onPointerDown(e: PointerEvent) {
  if (props.disabled) return;
  (e.target as HTMLElement).setPointerCapture?.(e.pointerId);
  startX.value = e.clientX;
  startPos.value = pos.value;
  drag.value = pos.value;
}

function onPointerMove(e: PointerEvent) {
  if (drag.value === null) return;
  const dx = e.clientX - startX.value;
  const next = startPos.value + dx / (TRACK_W - KNOB - 4);
  drag.value = Math.max(0, Math.min(1, next));
}

function onPointerUp() {
  if (drag.value === null) return;
  const moved = drag.value;
  drag.value = null;
  // 拖过了阈值就切换；没超过就弹回去。
  if (moved >= THRESHOLD) emit("update:modelValue", true);
  else if (moved <= 1 - THRESHOLD) emit("update:modelValue", false);
  else emit("update:modelValue", props.modelValue);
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
    class="relative shrink-0 touch-none rounded-full transition-colors disabled:opacity-50"
    :style="{
      width: `${TRACK_W}px`,
      height: `${KNOB + 8}px`,
      background: modelValue ? '#1F9D55' : '#C9C2B4',
    }"
    @pointerdown="onPointerDown"
    @pointermove="onPointerMove"
    @pointerup="onPointerUp"
    @pointercancel="onPointerUp"
    @keydown.space.prevent="toggle"
    @keydown.enter.prevent="toggle"
  >
    <span
      class="pointer-events-none absolute top-1/2 block rounded-full bg-white shadow-[0_1px_3px_rgba(0,0,0,0.35)] transition-[left]"
      :style="{
        width: `${KNOB}px`,
        height: `${KNOB}px`,
        left: `${knobLeft()}px`,
        transform: 'translateY(-50%)',
        transition: drag === null ? 'left 160ms ease' : 'none',
      }"
    />
  </button>
</template>
