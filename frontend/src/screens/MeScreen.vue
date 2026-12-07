<script setup lang="ts">
/**
 * 我的手账页 —— 个人资料 + 各项设置。
 *
 * ## 为什么是「一级页 + 二级页」
 *
 * 之前所有东西都摊在一页上：模型 Key、提示词、地图供应商、五个开关、
 * 字体字号、称呼、导出备份……一共七八块，滑很久。
 *
 * 手机 App 的规矩是**一级页只放入口**，具体设置进二级页：
 *   我的 → 个人资料 / 陪伴官设定 / 模型与 API / 外观 /
 *          权限与隐私 / 地图与定位 / 数据与备份
 *
 * 一级页要能一眼看完，所以每个入口只留一行摘要。
 *
 * ## 配对状态
 *
 * 顶部那块卡片会跟着配对状态变：
 *   配好了  -> 两张椅子并排，中间一颗心跳的爱心
 *   没配好  -> 一把空椅子 + 一个「去配对」的入口
 *
 * 配对是**可以跳过**的，所以没配对不是错误状态，
 * 只是一个待办——用户想配的时候点一下就行。
 */
import { computed, onMounted, onUnmounted, ref } from "vue";

import BottomNav from "@/components/BottomNav.vue";
import ToastHost from "@/components/ToastHost.vue";
import { EngineClient } from "@/engine/client";
import { currentBinding, type Binding } from "@/engine/binding";
import { checkPermissions, engineConfig } from "@/engine/native";
import { loadPrefs, savePrefs, type FontMode, type Prefs, type SizeMode } from "@/engine/prefs";
import type { ModelConfigView } from "@/engine/types";

const emit = defineEmits<{
  (e: "change", tab: "chat" | "map" | "memory" | "me"): void;
  (e: "pair"): void;
}>();

/** 二级页面。root = 一级页。 */
type Page = "root" | SubPage;
/** 二级页面。 */
type SubPage =
  | "profile"
  | "persona"
  | "model"
  | "appearance"
  | "permissions"
  | "map"
  | "data";

const page = ref<Page>("root");

const toast = ref({ message: "", visible: false });
let toastTimer: number | undefined;
function say(message: string) {
  toast.value = { message, visible: true };
  if (toastTimer) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    toast.value = { ...toast.value, visible: false };
  }, 1800);
}

const prefs = ref<Prefs>(loadPrefs());
const profileName = ref("林小鹿");
const partnerName = ref("苏阿屿");
const myShort = ref("小鹿");
const partnerShort = ref("阿屿");
const connectedDays = ref(128);

/**
 * 模型端点。
 *
 * **不是下拉**——各家服务商的地址和模型名都不一样，
 * 写死几个选项等于替用户做决定（而且「端侧离线」那一档
 * v4.9 已经砍了：手机上跑不动 7B，搬上服务器就不再是「本地」了）。
 *
 * 所以就是两个输入框 + 一个 Key。
 */
const modelBaseUrl = ref("https://api.deepseek.com/v1");
const modelName = ref("deepseek-chat");
const apiKey = ref("");
/** 引擎那边的状态（**永远没有 Key**）。 */
const modelState = ref<ModelConfigView | null>(null);
const savingModel = ref(false);

/** 提示词：自定义性格 + 用户性格。 */
const personaTone = ref("");
const personaUser = ref("");

/** 地图供应商（设备域的定位与路线规划走哪家）。 */
const MAPS = [
  { id: "amap", name: "高德地图" },
  { id: "baidu", name: "百度地图" },
  { id: "tencent", name: "腾讯地图" },
];
const mapProvider = ref("amap");
const routeProvider = ref("amap");

const SWITCHES: { key: string; title: string; desc: string }[] = [
  { key: "relay", title: "「帮你递一句」转达", desc: "关闭后草稿仅留作练习" },
  { key: "location", title: "位置与足迹地图授权", desc: "用于记录约会路线与打卡点" },
  { key: "mic", title: "麦克风语音倾诉", desc: "语音转文字后仅存本机" },
  { key: "nightCare", title: "深夜情绪关怀提醒", desc: "22:30 后轻声询问是否需要倾诉" },
  { key: "lock", title: "面容 / 手账密码锁", desc: "切出后台 30 秒自动上锁" },
];

/** 配对状态。null = 还没查。 */
const binding = ref<Binding | null>(null);
const paired = computed(() => !!binding.value?.bound);

/** 定位权限现状（在「地图与定位」里显示）。 */
const locPerm = ref("");

let client: EngineClient | null = null;

async function ensureClient(): Promise<EngineClient | null> {
  if (client) return client;
  const cfg = await engineConfig();
  if (!cfg) return null;
  client = new EngineClient(cfg.baseUrl, cfg.token);
  return client;
}

async function load() {
  const c = await ensureClient();
  const perms = await checkPermissions();
  locPerm.value = perms["location"] ?? "";
  if (!c) return;
  try {
    const [persona, mp, mc] = await Promise.all([
      c.persona(),
      c.mapProvider(),
      c.modelConfig(),
    ]);
    modelState.value = mc;
    if (mc.base_url) modelBaseUrl.value = mc.base_url;
    if (mc.model) modelName.value = mc.model;
    const p = persona as { tone?: string; user?: string };
    personaTone.value = p.tone ?? "";
    personaUser.value = p.user ?? "";
    const m = mp as {
      selected?: string;
      route_provider?: string;
      available?: string[];
    };
    if (m.selected) mapProvider.value = m.selected;
    if (m.route_provider) routeProvider.value = m.route_provider;
  } catch {
    /* 取不到就先用本地的。 */
  }
}

function toggleSwitch(key: string) {
  prefs.value = {
    ...prefs.value,
    switches: { ...prefs.value.switches, [key]: !prefs.value.switches[key] },
  };
  savePrefs(prefs.value);
}

function setFont(f: FontMode) {
  prefs.value = { ...prefs.value, font: f };
  savePrefs(prefs.value);
}

function setSize(s: SizeMode) {
  prefs.value = { ...prefs.value, size: s };
  savePrefs(prefs.value);
}

async function savePersona() {
  const c = await ensureClient();
  if (!c) {
    say("设备域还没起来");
    return;
  }
  try {
    if (personaTone.value.trim()) {
      await c.setPersonaPrompt(personaTone.value.trim());
    }
    say("提示词已存");
  } catch (err) {
    say(`提示词没存上：${(err as Error).message}`);
  }
}

/**
 * 存模型端点。
 *
 * Key 走设备域 -> 保管库（Windows DPAPI / Android App 私有目录），
 * **不落配置文件、不回显**。存完**当场生效**，不用重启。
 */
async function saveModel() {
  const c = await ensureClient();
  if (!c) {
    say("设备域还没起来");
    return;
  }
  if (!apiKey.value.trim()) {
    say("先填 API Key");
    return;
  }
  savingModel.value = true;
  try {
    const st = await c.setModelConfig(
      modelBaseUrl.value.trim(),
      modelName.value.trim(),
      apiKey.value.trim(),
    );
    modelState.value = st;
    apiKey.value = "";   // 存完就把输入框清掉——不留一份在内存里
    say("存好了，现在就能对话了");
  } catch (err) {
    say(`没存成功：${(err as Error).message}`);
  } finally {
    savingModel.value = false;
  }
}

async function saveMapProvider() {
  const c = await ensureClient();
  if (!c) {
    say("设备域还没起来");
    return;
  }
  try {
    await c.setMapProvider(mapProvider.value, routeProvider.value);
    say("地图供应商已改");
  } catch (err) {
    say(`没改成功：${(err as Error).message}`);
  }
}

/** 一级页的入口。 */
const ENTRIES: { key: SubPage; title: string; hint: string; tone: string }[] = [
  { key: "profile", title: "个人资料", hint: "昵称、双方的称呼", tone: "bg-card-pink" },
  { key: "persona", title: "陪伴官设定", hint: "提示词、它对你的了解", tone: "bg-card-yellow" },
  { key: "model", title: "模型与 API", hint: "用哪家模型、你的 Key", tone: "bg-card-blue" },
  { key: "appearance", title: "外观", hint: "字体、字号", tone: "bg-card-blue" },
  { key: "permissions", title: "权限与隐私", hint: "各项开关", tone: "bg-card-yellow" },
  { key: "map", title: "地图与定位", hint: "定位权限、路线规划用哪家", tone: "bg-card-pink" },
  { key: "data", title: "数据与备份", hint: "导出、迁移、解除配对", tone: "bg-card-coral" },
];

/**
 * 每个入口右边显示什么。
 *
 * **不是标题再写一遍**——那等于没信息。
 * 显示的是「现在是什么状态」，一眼就知道要不要进去看。
 */
const ENTRY_SUMMARY: Record<SubPage, () => string> = {
  profile: () => profileName.value || "还没填",
  persona: () => (personaTone.value.trim() ? "已设定" : "默认"),
  model: () =>
    modelState.value?.configured
      ? modelState.value.active_model || modelName.value
      : "还没配",
  appearance: () =>
    prefs.value.size === "16" ? "护眼大字" : "标准",
  permissions: () => {
    const on = Object.values(prefs.value.switches).filter(Boolean).length;
    return `${on} 项开`;
  },
  map: () =>
    locPerm.value === "granted" ? "定位已开" : locPerm.value === "denied" ? "定位已拒" : "定位未开",
  data: () => "本机",
};

const PAGE_TITLES: Record<SubPage, string> = {
  profile: "个人资料",
  persona: "陪伴官设定",
  model: "模型与 API",
  appearance: "外观",
  permissions: "权限与隐私",
  map: "地图与定位",
  data: "数据与备份",
};

function open(p: SubPage) {
  page.value = p;
}
function back() {
  page.value = "root";
}

// ---------------------------------------------------------------- 滚动联动
//
// 卡片跟着滚动摆一下——跟对话页、介绍页同一套逻辑。
// 少了这个，纸片看着是「贴上去的」；有了这个，是「摊在桌上���」。
let lastY = 0;
let wobbleTimer: number | undefined;

function onScroll(e: Event) {
  const el = e.target as HTMLElement | null;
  if (!el) return;
  const dy = el.scrollTop - lastY;
  lastY = el.scrollTop;
  const deg = Math.max(-4, Math.min(4, dy * 0.2));
  el.querySelectorAll<HTMLElement>(".sticker-wobble").forEach((node, i) => {
    const dir = i % 2 === 0 ? 1 : -1;
    node.style.transform = `rotate(${deg * dir}deg) translateY(${Math.max(-3, Math.min(3, -dy * 0.1))}px)`;
  });
  if (wobbleTimer) window.clearTimeout(wobbleTimer);
  wobbleTimer = window.setTimeout(() => {
    el.querySelectorAll<HTMLElement>(".sticker-wobble").forEach((node) => {
      node.style.transform = "";
    });
  }, 140);
}

onMounted(async () => {
  void load();
  try {
    binding.value = await currentBinding();
  } catch {
    binding.value = null;
  }
});

onUnmounted(() => {
  if (toastTimer) window.clearTimeout(toastTimer);
  if (wobbleTimer) window.clearTimeout(wobbleTimer);
});
</script>

<template>
  <div class="kraft-workbench relative flex h-[100dvh] w-full flex-col overflow-hidden inset-top inset-bottom">
    <div class="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
      <div class="absolute -left-4 top-20 h-5 w-24 -rotate-12 bg-cream-card/20" />
      <div class="absolute -right-5 bottom-32 h-5 w-28 rotate-12 bg-cream-card/20" />
    </div>

    <!-- 固定顶部剪纸导航 -->
    <header class="relative z-20 flex shrink-0 items-center justify-between gap-2 px-4 pb-2 pt-5">
      <button
        v-if="page !== 'root'"
        type="button"
        class="paper-btn-tag paper-shadow-sm -rotate-1 bg-cream-card px-3 py-1 text-[13px] text-ink-charcoal"
        @click="back"
      >
        ← 返回
      </button>
      <div v-else class="flex items-center gap-1" aria-label="我的手账">
        <span
          class="paper-shadow-sm -rotate-2 bg-cream-card px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >我</span
        >
        <span
          class="paper-shadow-sm rotate-2 bg-card-yellow px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >的</span
        >
        <span
          class="paper-shadow-sm -rotate-1 bg-card-pink px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >手</span
        >
        <span
          class="paper-shadow-sm rotate-2 bg-card-blue px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >账</span
        >
      </div>
      <span class="washi-tape rotate-1 px-2 py-0.5 text-[10px] leading-none text-ink-charcoal">
        {{ page === "root" ? "本地锁存 · 全部可调" : PAGE_TITLES[page as SubPage] }}
      </span>
    </header>

    <main
      class="relative z-10 flex min-h-0 flex-1 flex-col gap-3.5 overflow-y-auto px-4 py-2 no-scrollbar"
      @scroll.passive="onScroll"
    >
      <!-- ================= 一级页 ================= -->
      <template v-if="page === 'root'">
        <!--
          顶部：配对状态。

          配好了 -> 两张椅子并排，中间一颗心跳的爱心。
          没配好 -> **一把空椅子**。
        -->
        <section
          v-if="paired"
          class="sticker-wobble torn-scrap-1 paper-shadow-md relative flex flex-col items-center gap-2 bg-card-pink p-4"
        >
          <span class="washi-tape absolute -top-1.5 left-6 h-2.5 w-6 -rotate-12" aria-hidden="true" />
          <span class="washi-tape absolute -top-1.5 right-6 h-2.5 w-6 rotate-12" aria-hidden="true" />
          <div class="flex w-full items-center justify-center gap-4">
            <div class="flex flex-col items-center gap-1">
              <div
                class="avatar-sway relative h-12 w-12 shrink-0"
                style="filter: drop-shadow(2px 2px 3px rgba(58, 42, 24, 0.18))"
              >
                <div
                  class="scissor-circle flex h-12 w-12 items-center justify-center border-2 border-card-yellow bg-cream-card"
                >
                  <span class="font-hand text-[16px] text-ink-charcoal">{{ myShort }}</span>
                </div>
              </div>
              <span class="text-[12px] font-medium text-ink-charcoal">{{ profileName }}</span>
            </div>

            <div class="flex flex-col items-center gap-1">
              <div
                class="heart-beat torn-scrap-2 paper-shadow-sm flex h-10 w-10 items-center justify-center border-2 border-dashed border-cream-card bg-card-coral"
                aria-hidden="true"
              >
                <svg class="h-5 w-5 text-cream-card" viewBox="0 0 24 24" fill="currentColor">
                  <path
                    d="M12 20.3l-1.45-1.32C5.4 14.36 2 11.28 2 7.5 2 4.42 4.42 2 7.5 2c1.74 0 3.41.81 4.5 2.09C13.09 2.81 14.76 2 16.5 2 19.58 2 22 4.42 22 7.5c0 3.78-3.4 6.86-8.55 11.54L12 20.3z"
                  />
                </svg>
              </div>
              <span class="font-hand text-[12px] text-ink-charcoal">已连线 · {{ connectedDays }} 天</span>
            </div>

            <div class="flex flex-col items-center gap-1">
              <div
                class="avatar-sway relative h-12 w-12 shrink-0"
                style="animation-delay: -1.4s; filter: drop-shadow(2px 2px 3px rgba(58, 42, 24, 0.18))"
              >
                <div
                  class="scissor-circle flex h-12 w-12 items-center justify-center border-2 border-cream-card bg-card-blue"
                >
                  <span class="font-hand text-[16px] text-ink-charcoal">{{ partnerShort }}</span>
                </div>
              </div>
              <span class="text-[12px] font-medium text-ink-charcoal">{{ partnerName }}</span>
            </div>
          </div>
        </section>

        <!--
          没配对的样子。

          **空椅子，不是错误**——配对是可以跳过的。
          所以这里不是一张「缺东西」的提示卡，
          而是一把空着的椅子 + 一个想坐就坐的入口。
        -->
        <section
          v-else
          class="sticker-wobble torn-scrap-1 paper-shadow-md relative flex flex-col items-center gap-3 bg-cream-card p-4"
        >
          <span class="washi-tape absolute -top-1.5 left-6 h-2.5 w-6 -rotate-12" aria-hidden="true" />
          <div class="flex items-center gap-3">
            <!-- 空椅子：虚线圆 + 一个「空」 -->
            <div
              class="flex h-14 w-14 shrink-0 items-center justify-center rounded-full border-2 border-dashed border-ink-charcoal/30 bg-card-yellow/50"
            >
              <span class="font-hand text-[20px] text-ink-charcoal/70">空</span>
            </div>
            <div class="flex flex-col gap-0.5">
              <span class="text-[14px] font-medium text-ink-charcoal">这把椅子还空着</span>
              <span class="font-hand text-[12px] leading-snug text-pencil-gray">
                等那个人来。不急，先把自己的事办了。
              </span>
            </div>
          </div>
          <button
            type="button"
            class="torn-strip paper-shadow-md w-full bg-card-coral py-2 text-[13px] font-medium text-neutral-950"
            @click="emit('pair')"
          >
            去配一把椅子
          </button>
        </section>

        <!-- 设置入口 -->
        <section class="sticker-wobble torn-scrap-2 paper-shadow-md flex flex-col gap-1 bg-cream-card p-2.5">
          <button
            v-for="(e, i) in ENTRIES"
            :key="e.key"
            type="button"
            class="flex items-center justify-between gap-2 rounded-none border-b border-dashed border-ink-charcoal/20 px-1.5 py-2.5 text-left last:border-b-0"
            :class="i % 2 === 0 ? '-rotate-0.5' : 'rotate-0.5'"
            @click="open(e.key)"
          >
            <span class="flex flex-col gap-0.5">
              <span class="text-[13px] font-medium text-ink-charcoal">{{ e.title }}</span>
              <span class="font-hand text-[11px] text-pencil-gray">{{ e.hint }}</span>
            </span>
            <span
              class="paper-shadow-sm shrink-0 px-2 py-0.5 text-[10px] text-ink-charcoal"
              :class="e.tone"
              >{{ ENTRY_SUMMARY[e.key]() }} ›</span
            >
          </button>
        </section>
      </template>

      <!-- ================= 二级页 ================= -->

      <!-- 个人资料 -->
      <template v-else-if="page === 'profile'">
        <section
          class="sticker-wobble torn-scrap-1 paper-shadow-md relative flex flex-col gap-2.5 bg-cream-card p-3.5"
        >
          <div class="flex items-center justify-between gap-2">
            <h2 class="text-[14px] font-medium text-ink-charcoal">手账信息编辑</h2>
            <span class="paper-shadow-sm bg-card-pink px-2 py-0.5 text-[10px] text-ink-charcoal">双方称呼</span>
          </div>
          <div class="flex items-center justify-between gap-2">
            <span class="text-[12px] text-pencil-gray">我的手账昵称</span>
            <input
              v-model="profileName"
              type="text"
              class="torn-strip paper-shadow-sm bg-card-coral px-3 py-1 text-[11px] font-medium text-neutral-950 focus:outline-none"
            />
          </div>
          <div class="flex items-center justify-between gap-2">
            <span class="text-[12px] text-pencil-gray">对方座位备注</span>
            <input
              v-model="partnerName"
              type="text"
              class="paper-btn-tag paper-shadow-sm bg-card-blue px-3 py-1 text-[11px] font-medium text-ink-charcoal focus:outline-none"
            />
          </div>
          <div class="flex items-center justify-between gap-2">
            <span class="text-[12px] text-pencil-gray">我在这本里叫什么</span>
            <input
              v-model="myShort"
              type="text"
              class="paper-btn-tag paper-shadow-sm bg-cream-card px-3 py-1 text-[11px] font-medium text-ink-charcoal focus:outline-none"
            />
          </div>
          <div class="flex items-center justify-between gap-2">
            <span class="text-[12px] text-pencil-gray">对方在这本里叫什么</span>
            <input
              v-model="partnerShort"
              type="text"
              class="paper-btn-tag paper-shadow-sm bg-cream-card px-3 py-1 text-[11px] font-medium text-ink-charcoal focus:outline-none"
            />
          </div>
        </section>
      </template>

      <!-- 陪伴官设定 -->
      <template v-else-if="page === 'persona'">
        <section
          class="sticker-wobble torn-scrap-2 paper-shadow-md relative flex flex-col gap-2.5 bg-cream-card p-3.5"
        >
          <div class="flex items-center justify-between gap-2">
            <h2 class="text-[14px] font-medium text-ink-charcoal">提示词</h2>
            <span class="paper-shadow-sm bg-card-pink px-2 py-0.5 text-[10px] text-ink-charcoal">
              你能改的部分
            </span>
          </div>
          <p class="font-hand text-[12px] leading-snug text-pencil-gray">
            改的是「它用什么语气跟你说话」和「它怎么理解你」。
            判断逻辑那些它自己会做，你看不到，也不用管。
          </p>
          <div class="flex flex-col gap-1">
            <label for="personaTone" class="text-[12px] text-ink-charcoal">自定义性格提示词</label>
            <textarea
              id="personaTone"
              v-model="personaTone"
              rows="3"
              placeholder="想让它用什么语气跟你说话"
              class="paper-input w-full resize-none px-3 py-2 font-hand text-[13px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
            />
          </div>
          <div class="flex flex-col gap-1">
            <label for="personaUser" class="text-[12px] text-ink-charcoal">我的性格（AI 可自主归纳）</label>
            <input
              id="personaUser"
              v-model="personaUser"
              type="text"
              placeholder="例如：习惯先说感受再说事"
              class="paper-input w-full px-3 py-2 font-hand text-[13px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
            />
          </div>
          <div class="flex items-center justify-end gap-2">
            <button
              type="button"
              class="torn-strip paper-shadow-sm bg-card-coral px-3.5 py-1 text-[11px] font-medium text-neutral-950"
              @click="savePersona"
            >
              存下
            </button>
          </div>
        </section>
      </template>

      <!-- 模型与 API -->
      <template v-else-if="page === 'model'">
        <section
          class="sticker-wobble torn-scrap-2 paper-shadow-md relative flex flex-col gap-2.5 bg-cream-card p-3.5"
        >
          <span class="washi-tape absolute -top-1.5 right-6 h-2.5 w-6 rotate-12" aria-hidden="true" />
          <div class="flex items-center justify-between gap-2">
            <h2 class="text-[14px] font-medium text-ink-charcoal">模型 API 接入</h2>
            <span
              class="paper-shadow-sm px-2 py-0.5 text-[10px] font-medium text-ink-charcoal"
              :class="modelState?.configured ? 'bg-card-coral' : 'bg-card-yellow'"
            >
              {{ modelState?.configured ? "已配好" : "还没配" }}
            </span>
          </div>

          <div class="flex flex-col gap-1">
            <label for="modelBase" class="text-[12px] text-ink-charcoal">模型服务地址</label>
            <input
              id="modelBase"
              v-model="modelBaseUrl"
              type="url"
              inputmode="url"
              placeholder="https://api.deepseek.com/v1"
              class="paper-input w-full px-3 py-2 font-hand text-[13px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
            />
          </div>

          <div class="flex flex-col gap-1">
            <label for="modelName" class="text-[12px] text-ink-charcoal">模型名</label>
            <input
              id="modelName"
              v-model="modelName"
              type="text"
              placeholder="deepseek-chat"
              class="paper-input w-full px-3 py-2 font-hand text-[13px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
            />
          </div>

          <div class="flex flex-col gap-1">
            <label for="modelKey" class="text-[12px] text-ink-charcoal">API Key</label>
            <div class="flex items-center gap-2">
              <input
                id="modelKey"
                v-model="apiKey"
                type="password"
                placeholder="填你自己的模型 API Key"
                class="paper-input flex-1 px-3 py-2 font-hand text-[13px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
              />
              <button
                type="button"
                :disabled="savingModel"
                class="torn-strip paper-shadow-sm shrink-0 bg-card-coral px-3.5 py-2 text-[11px] font-medium text-neutral-950 disabled:opacity-60"
                @click="saveModel"
              >
                {{ savingModel ? "存着…" : "存入" }}
              </button>
            </div>
          </div>
          <p class="text-[10px] leading-snug text-pencil-gray">
            开源项目不替你付模型钱。Key 只存在这台设备上，不上传任何服务器——
            存进本机的保管库，填完当场生效，不用重启。
          </p>
        </section>
      </template>

      <!-- 外观 -->
      <template v-else-if="page === 'appearance'">
        <section
          class="sticker-wobble torn-scrap-2 paper-shadow-md relative flex flex-col gap-2.5 bg-card-yellow p-3.5"
        >
          <h2 class="text-[14px] font-medium text-ink-charcoal">字体与手账排版</h2>
          <div class="grid grid-cols-3 gap-2">
            <button
              v-for="f in ([['mix', '手写混排'], ['hand', '纯手写体'], ['clean', '极简清晰']] as const)"
              :key="f[0]"
              type="button"
              class="paper-btn-tag paper-shadow-sm py-1.5 text-[11px]"
              :class="
                prefs.font === f[0]
                  ? 'bg-card-coral font-medium text-neutral-950'
                  : 'bg-cream-card text-ink-charcoal'
              "
              @click="setFont(f[0])"
            >
              {{ f[1] }}
            </button>
          </div>
          <div class="flex items-center justify-between gap-2 pt-1">
            <span class="text-[12px] text-ink-charcoal">手账字号大小</span>
            <div class="flex items-center gap-1.5">
              <button
                type="button"
                class="paper-btn-tag paper-shadow-sm px-2.5 py-0.5 text-[11px]"
                :class="
                  prefs.size === '14'
                    ? 'bg-card-coral font-medium text-neutral-950'
                    : 'bg-cream-card text-ink-charcoal'
                "
                @click="setSize('14')"
              >
                标准
              </button>
              <button
                type="button"
                class="paper-btn-tag paper-shadow-sm px-2.5 py-0.5 text-[11px]"
                :class="
                  prefs.size === '16'
                    ? 'bg-card-coral font-medium text-neutral-950'
                    : 'bg-cream-card text-ink-charcoal'
                "
                @click="setSize('16')"
              >
                护眼大字
              </button>
            </div>
          </div>
        </section>
      </template>

      <!-- 权限与隐私 -->
      <template v-else-if="page === 'permissions'">
        <section
          class="sticker-wobble torn-scrap-1 paper-shadow-md relative flex flex-col gap-2.5 bg-card-blue p-3.5"
        >
          <div class="flex items-center justify-between gap-2">
            <h2 class="text-[14px] font-medium text-ink-charcoal">隐私与权限开关</h2>
            <span class="paper-shadow-sm bg-cream-card px-2 py-0.5 text-[10px] text-ink-charcoal">
              {{ SWITCHES.length }} 项可控
            </span>
          </div>

          <div
            v-for="(s, i) in SWITCHES"
            :key="s.key"
            class="flex items-center justify-between gap-2 border-b border-dashed border-ink-charcoal/20 py-1"
            :class="i === SWITCHES.length - 1 ? 'border-b-0' : ''"
          >
            <div class="flex flex-col">
              <span class="text-[12px] text-ink-charcoal">{{ s.title }}</span>
              <span class="text-[10px] text-pencil-gray">{{ s.desc }}</span>
            </div>
            <button
              type="button"
              class="perm-switch paper-shadow-sm px-3 py-1 text-[11px] font-medium"
              :class="
                prefs.switches[s.key]
                  ? 'bg-card-coral text-neutral-950'
                  : 'bg-cream-card text-pencil-gray'
              "
              :aria-pressed="!!prefs.switches[s.key]"
              @click="toggleSwitch(s.key)"
            >
              {{ prefs.switches[s.key] ? "已开启" : "已关闭" }}
            </button>
          </div>
        </section>
      </template>

      <!-- 地图与定位 -->
      <template v-else-if="page === 'map'">
        <section
          class="sticker-wobble torn-scrap-1 paper-shadow-md relative flex flex-col gap-2.5 bg-cream-card p-3.5"
        >
          <div class="flex items-center justify-between gap-2">
            <h2 class="text-[14px] font-medium text-ink-charcoal">地图供应商</h2>
            <span class="paper-shadow-sm bg-card-blue px-2 py-0.5 text-[10px] text-ink-charcoal">
              用自己的 key
            </span>
          </div>
          <p class="font-hand text-[12px] leading-snug text-pencil-gray">
            这一项管的是**设备域的定位和路线规划**走哪家（原生那边采集时用）。
            界面上那张底图用的是高德 JS API，key 在构建时注入，不受这里影响。
          </p>
          <div class="flex flex-wrap gap-1.5">
            <button
              v-for="m in MAPS"
              :key="m.id"
              type="button"
              class="paper-btn-tag paper-shadow-sm px-2.5 py-1 text-[11px]"
              :class="
                mapProvider === m.id
                  ? 'bg-card-coral font-medium text-neutral-950'
                  : 'bg-card-blue/70 text-ink-charcoal'
              "
              @click="mapProvider = m.id"
            >
              {{ m.name }}
            </button>
          </div>
          <div class="flex items-center justify-between gap-2">
            <span class="text-[12px] text-ink-charcoal">路线规划用</span>
            <select
              v-model="routeProvider"
              class="paper-input px-2.5 py-1 font-hand text-[13px] text-ink-charcoal focus:outline-none"
            >
              <option v-for="m in MAPS" :key="m.id" :value="m.id">{{ m.name }}</option>
            </select>
          </div>
          <div class="flex items-center justify-end gap-2">
            <button
              type="button"
              class="torn-strip paper-shadow-sm bg-card-coral px-3.5 py-1 text-[11px] font-medium text-neutral-950"
              @click="saveMapProvider"
            >
              存下
            </button>
          </div>
        </section>

        <section
          class="sticker-wobble torn-scrap-2 paper-shadow-sm flex flex-col gap-1.5 bg-card-blue p-3.5"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="text-[13px] font-medium text-ink-charcoal">系统定位权限</span>
            <span class="paper-shadow-sm bg-cream-card px-2 py-0.5 text-[10px] text-ink-charcoal">
              {{ locPerm === "granted" ? "已开启" : locPerm === "denied" ? "已拒绝" : "未开启" }}
            </span>
          </div>
          <span class="font-hand text-[12px] leading-snug text-pencil-gray">
            权限是**系统那边**的开关，这里只看得见状态。
            要改得去系统设置 —— 点足迹地图页上的授权卡片更快。
          </span>
        </section>
      </template>

      <!-- 数据与备份 -->
      <template v-else-if="page === 'data'">
        <section
          class="sticker-wobble torn-scrap-2 paper-shadow-md relative flex flex-col gap-2.5 bg-cream-card p-3.5"
        >
          <div class="flex items-center gap-2">
            <button
              type="button"
              class="torn-strip paper-shadow-sm flex-1 bg-card-coral py-2 text-[12px] font-medium text-neutral-950"
              @click="say('已导出加密手账备份')"
            >
              导出手账备份
            </button>
            <button
              type="button"
              class="paper-btn-tag paper-shadow-sm flex-1 bg-card-yellow py-2 text-[12px] font-medium text-ink-charcoal"
              @click="say('已中止当前轮')"
            >
              中止当前轮
            </button>
          </div>
          <div
            class="flex items-center justify-between border-t border-dashed border-ink-charcoal/20 pt-1"
          >
            <span class="text-[11px] text-pencil-gray">援助热线：400-161-9995</span>
            <button
              type="button"
              class="paper-btn-tag text-[11px] font-medium text-red-800 line-through"
              @click="say('已安全断开双人连接')"
            >
              撕掉并解除配对
            </button>
          </div>
        </section>
      </template>
    </main>

    <BottomNav active="me" @change="(k) => emit('change', k)" />
    <ToastHost :message="toast.message" :visible="toast.visible" />
  </div>
</template>
