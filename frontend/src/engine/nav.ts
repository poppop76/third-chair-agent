/**
 * 跨屏导航：设置子页 + 「去某个设置页」的请求。
 *
 * ## 为什么设置子页的状态要提到这里
 *
 * 因为**系统返回键**也要能退子页。
 *
 * 返回键在原生侧（MainActivity → TCBackPlugin → 网页），
 * 网页侧决定「退到哪」。如果子页的状态藏在 MeScreen 内部，
 * App.vue 就不知道该退到哪——只能整个退出 App。
 *
 * 所以：状态放在这里，App.vue 和 MeScreen 都看它。
 */
import { ref } from "vue";

/** 「我的」页的二级页面。 */
export type MePage =
  | "profile"
  | "persona"
  | "personality"
  | "model"
  | "appearance"
  | "permissions"
  | "map"
  | "data";

/** 当前打开的设置子页。空串 = 在「我的」主页面。 */
export const meSubPage = ref<MePage | "">("");

/** 待处理的跳转请求（跳过去之后要清空）。 */
export const mePageRequest = ref<MePage | "">("");

/** 请求「我的」页跳到某个二级页。 */
export function requestMePage(page: MePage): void {
  mePageRequest.value = page;
}
