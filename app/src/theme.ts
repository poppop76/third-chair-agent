/**
 * 设计令牌 —— **全部来自原型**（7 屏单文件 HTML）。
 *
 * 为什么单独一个文件：
 *   原型是 Tailwind 写的，颜色散在 class 里；搬到 RN 之后
 *   如果再散着写，改一次颜色要翻十几个文件。
 *   所以先把「这套手账长什么样」固定下来。
 *
 * 视觉语言一句话：**一张纸，撕的边，贴的胶带，按歪的便签。**
 */

/** 颜色（与原型的 tailwind.config 完全一致）。 */
export const colors = {
  /** 纸（App 的底）。 */
  kraftPaper: "#FFFFFF",
  /** 奶��卡纸（最常用的一种）。 */
  creamCard: "#F5EFE0",
  /** 墨黑（正文）。 */
  inkCharcoal: "#3A3A3A",
  /** 铅笔灰（次要文字）。 */
  pencilGray: "#4A4A4A",
  /** 粉纸（对方的情绪）。 */
  cardPink: "#F8C8DC",
  /** 蓝纸（中性）。 */
  cardBlue: "#C8D8F0",
  /** 黄纸（便签）。 */
  cardYellow: "#F8E8C0",
  /** 珊瑚（强调色：主按钮、当前页）。 */
  cardCoral: "#FF9A6C",
  /** 玫瑰（强调色 2：心形按钮）。 */
  cardRose: "#FF7EB6",
  /** 工作台的木色（只在原型预览框里出现，App 里不用）。 */
  desk: "#D9C9A8",
  /** 撕纸的毛边。 */
  paperEdge: "rgba(255, 255, 255, 0.65)",
  /** 纸的投影颜色。 */
  inkShadow: "rgba(58, 42, 24, 0.16)",
} as const;

/** 纸的几种色，组件里按名字取。 */
export type Tone =
  | "white"
  | "cream"
  | "pink"
  | "blue"
  | "yellow"
  | "coral"
  | "rose";

export const toneColor: Record<Tone, string> = {
  white: colors.kraftPaper,
  cream: colors.creamCard,
  pink: colors.cardPink,
  blue: colors.cardBlue,
  yellow: colors.cardYellow,
  coral: colors.cardCoral,
  rose: colors.cardRose,
};

/**
 * 字体。
 *
 * 原型用两套：hand（Caveat + Ma Shan Zheng）与 clean（Inter + Noto Sans SC）。
 * 这里只打包**手写体**：
 *   - Caveat：拉丁字母的手写（数字、英文）
 *   - MaShanZheng：中文手写（正文里那些手写体）
 * 而**正文中文字**用系统字体（Android 自带 Noto Sans CJK）——
 *   打包一套 Noto Sans SC 要 10MB，不值；
 *   而「手写混排 / 纯手写 / 极简清晰」是**用户可切换**的（见「我的」页），
 *   所以默认走系统字体，用户选了手写体才用打包的字体。
 */
export const fonts = {
  /** 手写（中文）。 */
  hand: "mashanzheng",
  /** 手写（拉丁）。 */
  handLatin: "caveat",
  /** 正文。 */
  clean: undefined, // 系统默认
} as const;

/**
 * 投影。
 *
 * 原型是 box-shadow，RN 里 Android 用 shadow* + elevation。
 * 两边都写上：iOS 走 shadow*，Android 走 elevation。
 */
export const shadow = {
  sm: {
    shadowColor: colors.inkShadow,
    shadowOffset: { width: 2, height: 2 },
    shadowOpacity: 1,
    shadowRadius: 3,
    elevation: 2,
  },
  md: {
    shadowColor: colors.inkShadow,
    shadowOffset: { width: 3, height: 3 },
    shadowOpacity: 1,
    shadowRadius: 4,
    elevation: 3,
  },
  curl: {
    shadowColor: colors.inkShadow,
    shadowOffset: { width: 2, height: 4 },
    shadowOpacity: 1,
    shadowRadius: 5,
    elevation: 4,
  },
} as const;

/**
 * 动效。
 *
 * 原型用的是同一套「回弹」曲线：
 *   cubic-bezier(0.34, 1.56, 0.64, 1) —— 轻轻过冲再回来。
 * RN 没有 cubic-bezier，但 spring 的 config 能逼近：
 *   damping 14 / stiffness 180 / mass 0.7 —— 按下去立刻缩、弹回来带一点过冲。
 */
export const motion = {
  /** 按下去的回弹（原型 140ms cubic-bezier(0.34,1.56,0.64,1)）。 */
  press: { damping: 14, stiffness: 180, mass: 0.7 },
  /** 纸片落下的回弹（原型 220/450ms cubic-bezier(0.22,1,0.36,1)）。 */
  drop: { damping: 18, stiffness: 140, mass: 0.9 },
  /** 翻页的稳一点（原型 1.6s ease-in-out）。 */
  flip: { damping: 20, stiffness: 60, mass: 1 },
  /** 时长（毫秒）。 */
  duration: {
    press: 140,
    drop: 450,
    unfold: 250,
    flyAway: 360,
  },
} as const;

/** 间距（4 的倍数，跟原型的 Tailwind 一致）。 */
export const space = {
  xs: 4,
  sm: 8,
  md: 12,
  lg: 16,
  xl: 24,
  xxl: 32,
} as const;

/** 圆角。 */
export const radius = {
  sm: 4,
  md: 8,
  lg: 12,
  xl: 16,
  pill: 999,
} as const;
