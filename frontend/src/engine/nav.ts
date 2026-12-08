/**
 * 跨屏的「去某个设置页」请求。
 *
 * ## 为什么需要它
 *
 * 对话页降级时会提示「去「我的 → 模型与 API」填一下」——
 * 但让用户自己找过去，等于把活推给用户。
 *
 * 这个模块就是一个**一次性的跳转请求**：
 *   1. 别的屏调 `requestMePage("model")`；
 *   2. 「我的」页 watch 到它，跳过去，然后把请求清空。
 *
 * ## 为什么不走路由
 *
 * 这个 App 没有 vue-router（见 App.vue 的说明：8 个屏，ref 就够）。
 * 这里也一样——一个 ref 加上一个 watch。
 */
import { ref } from "vue";

/** 「我的」页的二级页面。跟 MeScreen 的 SubPage 对齐。 */
export type MePage =
  | "profile"
  | "persona"
  | "personality"
  | "model"
  | "appearance"
  | "permissions"
  | "map"
  | "data";

/** 待处理的跳转请求。空串 = 没有。 */
export const mePageRequest = ref<MePage | "">("");

/** 请求「我的」页跳到某个二级页。 */
export function requestMePage(page: MePage): void {
  mePageRequest.value = page;
}
