/**
 * 全局提示（Toast）。
 *
 * ## 为什么从各页面的 say() 提到全局
 *
 * 之前每个页面各有一份 say() + 一个 ToastHost：
 *   - 位置都在**下面**（bottom-28），压在输入框和底栏上面
 *   - 只有一种样式（11px 的小纸片），错误和成功长得一样
 *   - 1.8 秒后自己消失，重要信息来不及看
 *
 * 现在：全局一份，**放在上面**（状态栏下面），按级别分样式，
 * 错误停留更久、能点掉。
 */
import { ref } from "vue";

export type ToastKind = "error" | "warn" | "success" | "info";

export interface ToastItem {
  id: number;
  text: string;
  kind: ToastKind;
}

/** 当前在显示的提示。App.vue 的 ToastHost 读它。 */
export const items = ref<ToastItem[]>([]);
let seq = 0;

/** 每种提示停多久（毫秒）。错误停最久——它最容易被人忽略。 */
const DURATION: Record<ToastKind, number> = {
  error: 5000,
  warn: 4000,
  success: 2600,
  info: 3000,
};

/**
 * 弹一条提示。
 *
 * @param kind 级别。默认 info。
 */
export function showToast(text: string, kind: ToastKind = "info"): void {
  if (!text) return;
  const id = ++seq;
  items.value = [...items.value, { id, text, kind }];
  window.setTimeout(() => dismissToast(id), DURATION[kind]);
}

/** 点掉某一条。 */
export function dismissToast(id: number): void {
  items.value = items.value.filter((t) => t.id !== id);
}

/** 全清（切屏时用）。 */
export function clearToasts(): void {
  items.value = [];
}

/** 便捷写法。 */
export const toast = {
  error: (t: string) => showToast(t, "error"),
  warn: (t: string) => showToast(t, "warn"),
  success: (t: string) => showToast(t, "success"),
  info: (t: string) => showToast(t, "info"),
};
