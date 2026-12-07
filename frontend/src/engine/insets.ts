/**
 * 系统栏内边距（状态栏 / 导航条 / 挖孔）+ 键盘高度。
 *
 * ## 为什么不用 CSS 的 env(safe-area-inset-*)
 *
 * 那是 iOS Safari 的写法。Android 的 WebView 上它**恒等于 0**——
 * 除非页面进全屏模式，否则拿不到状态栏高度。
 * 所以 Android 这边由原生量（TCInsetsPlugin），这里转成 CSS 变量。
 *
 * ## 变量
 *
 *   --tc-safe-top     状态栏 + 挖孔的高度（CSS px）
 *   --tc-safe-bottom  导航条的高度（CSS px）
 *   --tc-safe-left    左侧挖孔（横屏时）
 *   --tc-safe-right   右侧挖孔（横屏时）
 *   --tc-kb           键盘盖住的高度
 *   --tc-bottom-inset 底部该让开的总量 = max(导航条, 键盘)
 *
 * ## 为什么底部取 max
 *
 * 两种情况会同时想要那块空间：
 *   - 键盘没开：导航条（手势条）在下面
 *   - 键盘开了：键盘盖住了导航条
 *
 * 原生那边报的导航条高度，在键盘弹出时会自动变成 0
 * （系统把导航条藏起来了）；而布局视口是否跟着缩，取决于
 * 系统的 adjustResize。两边配合下来，取 max 就不会算重。
 */
import { Capacitor, registerPlugin } from "@capacitor/core";

interface TCInsetsPlugin {
  get(): Promise<{ top?: number; bottom?: number; left?: number; right?: number }>;
  addListener(
    event: "insets",
    cb: (v: { top?: number; bottom?: number; left?: number; right?: number }) => void,
  ): Promise<{ remove: () => void }>;
}

const TCInsets = registerPlugin<TCInsetsPlugin>("TCInsets");

/** 原生那边报来的底部安全区（导航条）。 */
let safeBottom = 0;

function root(): HTMLElement | null {
  return typeof document === "undefined" ? null : document.documentElement;
}

function setVar(name: string, value: string) {
  root()?.style.setProperty(name, value);
}

/**
 * 键盘盖住了多少。
 *
 * 用 visualViewport 而不是 window.innerHeight——
 * 后者在 adjustResize 下会跟着缩，算出来永远是 0。
 *
 * hidden = 布局视口底部 - 可见视口底部
 *   - 键盘开着且窗口没缩（adjustPan）：hidden = 键盘高度 ✓
 *   - 键盘开着且窗口缩了（adjustResize）：hidden ≈ 0 ✓（布局已经避开）
 *   - 键盘没开：hidden = 0 ✓
 */
function keyboardHidden(): number {
  const vv = window.visualViewport;
  if (!vv) return 0;
  const layoutBottom = window.innerHeight;
  const visibleBottom = vv.offsetTop + vv.height;
  return Math.max(0, layoutBottom - visibleBottom);
}

function applyViewport() {
  const kb = keyboardHidden();
  setVar("--tc-kb", `${kb}px`);
  setVar(
    "--tc-bottom-inset",
    `max(${safeBottom}px, ${kb}px)`,
  );
}

function applyInsets(v: { top?: number; bottom?: number; left?: number; right?: number }) {
  setVar("--tc-safe-top", `${v.top ?? 0}px`);
  setVar("--tc-safe-left", `${v.left ?? 0}px`);
  setVar("--tc-safe-right", `${v.right ?? 0}px`);
  safeBottom = v.bottom ?? 0;
  setVar("--tc-safe-bottom", `${safeBottom}px`);
  applyViewport();
}

/**
 * 装上安全区。返回一个「停掉」的函数。
 *
 * 浏览器里（不在原生壳中）也调用——那时候值都是 0，
 * 但键盘高度照样要算，否则网页预览时输入框会被键盘盖住。
 */
export function setupInsets(): () => void {
  // 初始值：先给 0，别让第一帧闪一下错的位置。
  applyInsets({ top: 0, bottom: 0, left: 0, right: 0 });
  applyViewport();

  // 键盘：visualViewport 的 resize 事件。
  const vv = window.visualViewport;
  vv?.addEventListener("resize", applyViewport);
  vv?.addEventListener("scroll", applyViewport);
  window.addEventListener("resize", applyViewport);

  let off: (() => void) | null = null;
  let cancelled = false;

  if (Capacitor.isNativePlatform()) {
    void (async () => {
      try {
        const first = await TCInsets.get();
        applyInsets(first);
        const h = await TCInsets.addListener("insets", (v) => applyInsets(v));
        if (cancelled) {
          h.remove();
          return;
        }
        off = () => h.remove();
      } catch {
        /* 原生那边还没好——用 0，界面照样能用。 */
      }
    })();
  }

  return () => {
    cancelled = true;
    off?.();
    vv?.removeEventListener("resize", applyViewport);
    vv?.removeEventListener("scroll", applyViewport);
    window.removeEventListener("resize", applyViewport);
  };
}

/**
 * 软键盘把内容顶上去多少。
 *
 * 输入框要跟着顶——不然键盘一弹，输入框被盖住，用户看不到自己打的字。
 */
export function keyboardOffset(): number {
  return keyboardHidden();
}
