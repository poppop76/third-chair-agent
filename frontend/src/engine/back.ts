/**
 * 系统返回键。
 *
 * ## 为什么自己写
 *
 * Capacitor 自带的 App 插件能做这件事，但我们没装它。
 * 而这个 App 的返回规则是**有讲究**的：
 *
 *   登录页 -> 退回介绍页（介绍页只在首次/升级后出现）
 *   配对页 -> 退回主界面（Tab 区）
 *   主界面 -> 退出 App
 *
 * 规则写在网页里更合适——它知道现在在哪个屏。
 * 所以原生只负责「把按键转过来」，这里转给业务。
 */
import { Capacitor, registerPlugin } from "@capacitor/core";

interface TCBackPlugin {
  /**
   * **第一个参数是事件名。**
   *
   * 之前这里只传了回调（`addListener(cb)`），原生那边收到的事件名是
   * 一个函数——序列化过去就成了乱码，监听器挂在了没人叫的事件上。
   * 于是 `notifyListeners("back")` 永远找不到人，
   * 原生等 600ms 就 `finish()`——**App 被销毁，不是退到后台**。
   *
   * 症状：侧滑返回没反应、直接退出；再打开是全新启动。
   */
  addListener(eventName: string, cb: () => void): Promise<{ remove: () => void }>;
  exitApp(): Promise<void>;
}

const TCBack = registerPlugin<TCBackPlugin>("TCBack");

/**
 * 返回键的处理函数。
 *
 * 返回 true = 处理了（退了某一屏）；false = 不想管，交给原生退出。
 */
let handler: (() => boolean) | null = null;

/** 设定返回键的处理函数。传 null 表示不管（原生会自己退出 App）。 */
export function setBackHandler(fn: (() => boolean) | null): void {
  handler = fn;
}

/**
 * 退出 App。
 *
 * 原生那边一旦把按键转给网页，就不会再自己 finish()，
 * 所以「在主界面按返回 = 退出」这条得由网页来喊。
 */
export async function exitApp(): Promise<void> {
  if (!Capacitor.isNativePlatform()) {
    // 浏览器里退不掉——就当退出了（页面还在，但用户按了返回）。
    window.history.back();
    return;
  }
  try {
    await TCBack.exitApp();
  } catch {
    /* 退不了就算了。 */
  }
}

/**
 * 装上返回键。返回一个「停掉」的函数。
 */
export function setupBackButton(): () => void {
  if (!Capacitor.isNativePlatform()) return () => {};

  let off: (() => void) | null = null;
  let cancelled = false;

  void (async () => {
    try {
      const h = await TCBack.addListener("back", () => {
        const fn = handler;
        if (!fn) return;
        try {
          fn();
        } catch {
          /* 处理失败就别管了。 */
        }
      });
      if (cancelled) {
        h.remove();
        return;
      }
      off = () => h.remove();
    } catch {
      /* 原生那边没这个插件——返回键退回默认行为（退出）。 */
    }
  })();

  return () => {
    cancelled = true;
    off?.();
  };
}
