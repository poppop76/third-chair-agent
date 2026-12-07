/**
 * 本地偏好（只存在本机）。
 *
 * 字体、字号、开关这些**跟着设备走**，不上云——
 * 换设备时靠数据迁移一起搬（见「我的」页的导出手账备份）。
 */

export type FontMode = "mix" | "hand" | "clean";
export type SizeMode = "14" | "16";

export type Prefs = {
  /** 手写混排 / 纯手写体 / 极简清晰 */
  font: FontMode;
  /** 标准 / 护眼大字 */
  size: SizeMode;
  /** 各项权限与功能开关 */
  switches: Record<string, boolean>;
};

const KEY = "tc_prefs";

const DEFAULTS: Prefs = {
  font: "mix",
  size: "14",
  switches: {
    relay: true,
    location: true,
    mic: false,
    nightCare: true,
    lock: true,
  },
};

export function loadPrefs(): Prefs {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (!raw) return { ...DEFAULTS, switches: { ...DEFAULTS.switches } };
    const parsed = JSON.parse(raw) as Partial<Prefs>;
    return {
      font: parsed.font ?? DEFAULTS.font,
      size: parsed.size ?? DEFAULTS.size,
      switches: { ...DEFAULTS.switches, ...(parsed.switches ?? {}) },
    };
  } catch {
    return { ...DEFAULTS, switches: { ...DEFAULTS.switches } };
  }
}

export function savePrefs(prefs: Prefs) {
  try {
    window.localStorage.setItem(KEY, JSON.stringify(prefs));
  } catch {
    /* 存不了就只在本次会话里生效。 */
  }
}

/**
 * 字体模式对应的 class。
 *
 * - mix   手写混排（默认）：正文用系统字体，手写的地方用手写体
 * - hand  纯手写：正文也用手写体
 * - clean 极简清晰：全部用系统字体
 */
export function fontClass(font: FontMode): string {
  if (font === "hand") return "font-hand-all";
  if (font === "clean") return "font-clean-all";
  return "";
}

/** 字号模式对应的 class。 */
export function sizeClass(size: SizeMode): string {
  return size === "16" ? "text-scale-lg" : "";
}
