// -*- coding: utf-8 -*-
/**
 * 从 @lobehub/icons 抽出厂商 logo 的 SVG 路径，生成一个自包含的 TS 文件。
 *
 * ## 为什么要「抽出来」而不是直接 import
 *
 * 1. **不引运行时依赖**：那个包是 React 组件（要 react + react/jsx-runtime），
 *    我们是 Vue。而且它有几千个图标，直接 import 会把整个包拖进 bundle。
 * 2. **离线可用**：路径数据进到仓库里，打包时直接进 APK，不联网。
 * 3. **可复现**：这个脚本留在仓库里，换版本时重跑一次就行。
 *
 * ## 商标这事
 *
 * 这些 logo 是**各家自己的商标**。用它们只是为了「说明这一行是哪家」，
 * 属于指称性使用（nominative use），不代表合作或背书。
 * 数据包本身是 MIT 许可。
 */
import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, "..");
const PKG = join(ROOT, "node_modules", "@lobehub", "icons", "es");

/** 我们的厂商 id -> 图标包里的目录名。 */
const MAP = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  deepseek: "DeepSeek",
  moonshot: "Moonshot",
  zhipu: "ChatGLM",
  qwen: "Qwen",
  doubao: "Doubao",
  minimax: "MiniMax",
  baichuan: "Baichuan",
  tencent: "Hunyuan",
  baidu: "Baidu",
  iflytek: "Spark",
  siliconflow: "SiliconCloud",
  groq: "Groq",
  mistral: "Mistral",
  xai: "XAI",
  openrouter: "OpenRouter",
  azure: "Azure",
  // 地图那栏用的（跟模型那栏的「腾讯混元」不是同一个 logo）
  tencentmap: "Tencent",
};

/** 从一个 .mjs 里抽出 viewBox 和路径。 */
function extract(file) {
  const src = readFileSync(file, "utf8");
  const viewBox = (src.match(/viewBox:\s*"([^"]+)"/) ?? [])[1] ?? "0 0 24 24";
  // 路径：`d: "..."`，颜色：紧跟其后的 `fill: "#..."`（没有就是 currentColor）。
  const paths = [];
  const re = /d:\s*"([^"]+)"(?:,\s*fill:\s*"([^"]+)")?/g;
  let m;
  while ((m = re.exec(src)) !== null) {
    paths.push({ d: m[1], fill: m[2] ?? "" });
  }
  return { viewBox, paths };
}

const out = {};
const missing = [];
for (const [id, dir] of Object.entries(MAP)) {
  const color = join(PKG, dir, "components", "Color.mjs");
  const mono = join(PKG, dir, "components", "Mono.mjs");
  const file = existsSync(color) ? color : existsSync(mono) ? mono : "";
  if (!file) {
    missing.push(`${id} (${dir})`);
    continue;
  }
  const { viewBox, paths } = extract(file);
  if (!paths.length) {
    missing.push(`${id} (${dir}) —— 没抽出路径`);
    continue;
  }
  out[id] = { viewBox, paths };
}

const header = `/**
 * 厂商 logo（官方）。
 *
 * ## 这是**自动生成**的，别手改
 *
 * 用 \`node tools/extract-vendor-logos.mjs\` 重新生成。
 *
 * ## 商标
 *
 * 这些 logo 是各家公司自己的商标。这里用它们只是为了**说明这一行是哪家**
 * （指称性使用），不代表合作、背书或授权。
 * 数据来自 @lobehub/icons（MIT），路径数据已内联，运行时零依赖。
 */
export interface VendorLogo {
  viewBox: string;
  /** 一条或多条路径。没有颜色就是跟随文字颜色。 */
  paths: { d: string; fill: string }[];
}

export const VENDOR_LOGOS: Record<string, VendorLogo> = {`;

const body = Object.entries(out)
  .map(([id, v]) => {
    const paths = v.paths
      .map((p) => `    { d: ${JSON.stringify(p.d)}, fill: ${JSON.stringify(p.fill)} },`)
      .join("\n");
    return `  ${id}: {\n    viewBox: ${JSON.stringify(v.viewBox)},\n    paths: [\n${paths}\n    ],\n  },`;
  })
  .join("\n");

const file = join(ROOT, "src", "components", "settings", "vendorLogos.ts");
writeFileSync(file, `${header}${body}\n};\n`, "utf8");
console.log(`已生成 ${Object.keys(out).length} 个厂商的 logo -> ${file}`);
if (missing.length) {
  console.log(`没找到的（保留原来的字母徽标）：${missing.join(", ")}`);
}
