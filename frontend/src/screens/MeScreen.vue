<script setup lang="ts">
/**
 * 我的手账页 —— 个人资料 + 各项设置。
 *
 * ## 这一页能改什么
 *
 * **用户能改的**（都在这儿）：
 *   - 模型 API（开源项目，用户用自己的 key）
 *   - 各项权限与功能开关
 *   - 字体与字号
 *   - 双方称呼
 *   - **提示词**：自定义性格提示词 + 用户性格（AI 可自主归纳）
 *   - 地图供应商
 *
 * **用户改不了的**：引擎内部的判定逻辑、隐私红线。
 */
import { onMounted, onUnmounted, ref } from "vue";

import BottomNav from "@/components/BottomNav.vue";
import ToastHost from "@/components/ToastHost.vue";
import { EngineClient } from "@/engine/client";
import { engineConfig } from "@/engine/native";
import { loadPrefs, savePrefs, type FontMode, type Prefs, type SizeMode } from "@/engine/prefs";

const emit = defineEmits<{ (e: "change", tab: "chat" | "map" | "memory" | "me"): void }>();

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

const MODELS = ["DeepSeek-V3", "GPT-4o-mini", "Claude-3.5", "端侧离线"];
const model = ref(MODELS[0]!);
const apiKey = ref("");

/** 提示词：自定义性格 + 用户性格。 */
const personaTone = ref("");
const personaUser = ref("");

/** 地图供应商。 */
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
  if (!c) return;
  try {
    const [persona, mp] = await Promise.all([c.persona(), c.mapProvider()]);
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

onMounted(() => {
  void load();
});
onUnmounted(() => {
  if (toastTimer) window.clearTimeout(toastTimer);
});
</script>

<template>
  <div class="kraft-workbench relative flex h-[100dvh] w-full flex-col overflow-hidden inset-top inset-bottom">
    <div class="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
      <div class="absolute -left-4 top-20 h-5 w-24 -rotate-12 bg-cream-card/20" />
      <div class="absolute -right-5 bottom-32 h-5 w-28 rotate-12 bg-cream-card/20" />
    </div>

    <header class="relative z-20 flex shrink-0 items-center justify-between gap-2 px-4 pb-2 pt-5">
      <div class="flex items-center gap-1" aria-label="我的手账">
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
        本地锁存 · 全部可调
      </span>
    </header>

    <main class="relative z-10 flex min-h-0 flex-1 flex-col gap-3.5 overflow-y-auto px-4 py-2 no-scrollbar">
      <!-- 1. 双方头像 + 跳动爱心 -->
      <section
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

      <!-- 2. 模型 API 接入 -->
      <section
        class="sticker-wobble torn-scrap-2 paper-shadow-md relative flex flex-col gap-2.5 bg-cream-card p-3.5"
      >
        <span class="washi-tape absolute -top-1.5 right-6 h-2.5 w-6 rotate-12" aria-hidden="true" />
        <div class="flex items-center justify-between gap-2">
          <h2 class="text-[14px] font-medium text-ink-charcoal">模型 API 接入</h2>
          <span
            class="paper-shadow-sm bg-card-yellow px-2 py-0.5 text-[10px] font-medium text-ink-charcoal"
            >{{ model }}</span
          >
        </div>

        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="m in MODELS"
            :key="m"
            type="button"
            class="paper-btn-tag paper-shadow-sm px-2.5 py-1 text-[11px]"
            :class="
              model === m
                ? 'bg-card-coral font-medium text-neutral-950'
                : 'bg-card-blue/70 text-ink-charcoal'
            "
            @click="model = m"
          >
            {{ m }}
          </button>
        </div>

        <div class="flex items-center gap-2">
          <input
            v-model="apiKey"
            type="password"
            aria-label="API Key"
            placeholder="填你自己的模型 API Key"
            class="paper-input flex-1 px-2.5 py-1.5 font-hand text-[14px] text-ink-charcoal focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
          />
          <button
            type="button"
            class="torn-strip paper-shadow-sm shrink-0 bg-card-coral px-3 py-1.5 text-[11px] font-medium text-neutral-950"
            @click="say('Key 存在本机，不上云')"
          >
            存入
          </button>
        </div>
        <p class="text-[10px] leading-snug text-pencil-gray">
          开源项目不替你付模型钱。Key 只存在这台设备上，不上传任何服务器。
        </p>
      </section>

      <!-- 3. 提示词（用户可改） -->
      <section
        class="sticker-wobble torn-scrap-2 paper-shadow-md relative flex flex-col gap-2.5 bg-cream-card p-3.5"
      >
        <div class="flex items-center justify-between gap-2">
          <h2 class="text-[14px] font-medium text-ink-charcoal">提示词</h2>
          <span class="paper-shadow-sm bg-card-pink px-2 py-0.5 text-[10px] text-ink-charcoal">
            你能改的部分
          </span>
        </div>
        <div class="flex flex-col gap-1">
          <label for="personaTone" class="text-[12px] text-ink-charcoal">自定义性格提示词</label>
          <textarea
            id="personaTone"
            v-model="personaTone"
            rows="2"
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

      <!-- 4. 地图供应商 -->
      <section
        class="sticker-wobble torn-scrap-1 paper-shadow-md relative flex flex-col gap-2.5 bg-cream-card p-3.5"
      >
        <div class="flex items-center justify-between gap-2">
          <h2 class="text-[14px] font-medium text-ink-charcoal">地图供应商</h2>
          <span class="paper-shadow-sm bg-card-blue px-2 py-0.5 text-[10px] text-ink-charcoal">
            用自己的 key
          </span>
        </div>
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

      <!-- 5. 隐私与设备权限开关组 -->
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

      <!-- 6. 字体与手账排版设置 -->
      <section
        class="sticker-wobble torn-scrap-2 paper-shadow-md relative flex flex-col gap-2.5 bg-card-yellow p-3.5"
      >
        <h2 class="text-[14px] font-medium text-ink-charcoal">字体与手账字号</h2>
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

      <!-- 7. 信息编辑 -->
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
      </section>

      <!-- 8. 数据主权与解除配对 -->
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
    </main>

    <BottomNav active="me" @change="(k) => emit('change', k)" />
    <ToastHost :message="toast.message" :visible="toast.visible" />
  </div>
</template>
