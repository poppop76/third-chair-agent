<script setup lang="ts">
/**
 * 足迹地图页。
 *
 * ## 底图：真地图，失败就退回纸片拼贴
 *
 * 有高德 JS API 的 key 时，相框里是**真地图**；
 * 没 key / 没网 / key 失效时，退回原型的纸片拼贴示意——
 * **不能白屏**。
 *
 * ## 点位：现在还没有
 *
 * 设备的观察数据只给**聚合值**（哪天出去多远、待了多久），
 * **不给坐标**——原始坐标不上云是产品的隐私承诺。
 *
 * 所以这里**不摆演示点位**。摆了就等于在正式界面里
 * 显示用户没去过的地方。
 *
 * 真点位要等三件事接上：原生采集 -> 设备域算停留 -> 界面钉出来。
 * 在那之前，这页就一张空地图 + 一句「还没有足迹」。
 */
import { computed, onMounted, onUnmounted, ref } from "vue";

import BottomNav from "@/components/BottomNav.vue";
import ToastHost from "@/components/ToastHost.vue";
import { amapLocate, loadAmap, type AMapInstance, type Located } from "@/engine/amap";
import { EngineClient } from "@/engine/client";
import {
  checkPermissions,
  engineConfig,
  requestPermission,
} from "@/engine/native";

const emit = defineEmits<{
  (e: "change", tab: "chat" | "map" | "memory" | "me"): void;
}>();

/** 地图上的一枚贴纸坐标。 */
type Pin = {
  key: string;
  title: string;
  tag: string;
  note: string;
  /** 约会心愿 / 情绪打卡 */
  kind: string;
  /** 真地图用的经纬度 */
  lng: number;
  lat: number;
  /** 纸片示意用的相框内百分比位置 */
  x: number;
  y: number;
  tone: "yellow" | "pink" | "blue" | "coral";
};


const FILTERS = ["全部", "约会心愿", "情绪打卡"];

const pins = ref<Pin[]>([]);
const filter = ref("全部");
const dateMode = ref(false);
const selected = ref<Pin | null>(null);
const demo = ref(true);
const routeSummary = ref("还没有记录");

/**
 * 定位权限的现状。
 *
 * - unknown  还没查
 * - granted  有
 * - denied   用户拒绝过
 * - prompt   可以弹窗申请
 */
const locPerm = ref<"unknown" | "granted" | "denied" | "prompt">("unknown");
/** 观察层有数据没有。 */
const hasDays = ref(false);

/** 我现在在哪。坐标是 GCJ02（跟底图一套）。 */
const myPos = ref<Located | null>(null);
/** 正在定位。 */
const locating = ref(false);
/** 定位失败的原因。 */
const locateError = ref("");

// ---- 真地图 ----
const mapEl = ref<HTMLElement | null>(null);
const amap = ref<AMapInstance | null>(null);
const mapReady = ref(false);
/**
 * 地图动过的次数。
 *
 * 贴纸钉在**地点**上，不在屏幕上——地图一平移一缩放，
 * 贴纸的像素位置就得重算。这个计数器用来触发重渲染。
 */
const mapTick = ref(0);

const toast = ref({ message: "", visible: false });
let toastTimer: number | undefined;
function say(message: string) {
  toast.value = { message, visible: true };
  if (toastTimer) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    toast.value = { ...toast.value, visible: false };
  }, 1800);
}

const visiblePins = computed(() => {
  let list = pins.value;
  if (filter.value !== "全部") {
    list = list.filter((p) => p.kind === filter.value);
  }
  if (!dateMode.value) {
    // 约会模式的隐藏打卡点，只在约会模式开着时出现。
    list = list.filter((p) => p.key !== "p4");
  }
  return list;
});

/**
 * 贴纸的位置。
 *
 * 真地图上要用**经纬度转屏幕像素**——贴纸要钉在地点上，
 * 不能按百分比摆（那会随缩放漂移）。
 */
function pinStyle(p: Pin) {
  // 读一下 mapTick —— 地图动过就重新算位置（见 initMap 里的事件绑定）。
  void mapTick.value;
  if (amap.value) {
    try {
      const pt = amap.value.lngLatToContainer([p.lng, p.lat]);
      return { left: `${pt.x}px`, top: `${pt.y}px` };
    } catch {
      /* 地图还没就绪，先按百分比摆。 */
    }
  }
  return { left: `${p.x}%`, top: `${p.y}%` };
}

function pick(p: Pin) {
  selected.value = p;
}

/**
 * 「我在这儿」贴纸的位置。
 *
 * 跟别的贴纸一样要用经纬度转屏幕像素——
 * 钉在**地点**上，不是钉在屏幕上。
 */
function myPosStyle() {
  void mapTick.value;
  if (amap.value && myPos.value) {
    try {
      const pt = amap.value.lngLatToContainer([myPos.value.lng, myPos.value.lat]);
      return { left: `${pt.x}px`, top: `${pt.y}px` };
    } catch {
      /* 地图还没就绪。 */
    }
  }
  return { left: "50%", top: "50%" };
}

function toggleDateMode() {
  dateMode.value = !dateMode.value;
  say(dateMode.value ? "约会模式已开启" : "约会模式已关闭");
}

/** 加载真地图。失败就留在纸片示意上。 */
async function initMap() {
  try {
    const A = await loadAmap();
    if (!A.Map || !mapEl.value) return;
    const map = new A.Map(mapEl.value, {
      zoom: 14,
      center: [116.4, 39.911],
      viewMode: "2D",
    });
    amap.value = map;
    mapReady.value = true;

    // 地图一动，贴纸就跟着挪。
    const onMove = () => {
      mapTick.value++;
    };
    map.on?.("mapmove", onMove);
    map.on?.("zoomchange", onMove);
  } catch (err) {
    // 没 key / 没网 / key 失效——纸片示意顶上，不白屏。
    say((err as Error).message);
  }
}

/**
 * 真的问一次「我在哪」。
 *
 * 定位完把地图挪过去，钉一个「我在这儿」的贴纸。
 */
async function locate() {
  if (locating.value) return;
  locating.value = true;
  locateError.value = "";
  try {
    const pos = await amapLocate();
    myPos.value = pos;
    // 地图挪过去。挪不动就算了（贴纸还是会在正确的位置上）。
    try {
      amap.value?.setCenter?.([pos.lng, pos.lat]);
      amap.value?.setZoom?.(15);
    } catch {
      /* 地图还没就绪。 */
    }
    say(`定位到了 · 精度 ${Math.round(pos.accuracy)} 米`);
  } catch (err) {
    locateError.value = (err as Error).message;
    say(`定位没成功：${locateError.value}`);
  } finally {
    locating.value = false;
  }
}

/**
 * 查定位权限。
 *
 * **只查，不弹。** 一进 App 就弹系统对话框是骚扰——
 * 用户还不知道这 App 要定位干嘛。
 * 弹窗的时机是「他点了要这个功能」。
 */
async function refreshPermission() {
  const st = await checkPermissions();
  const v = st["location"];
  if (v === "granted") locPerm.value = "granted";
  else if (v === "denied") locPerm.value = "denied";
  else locPerm.value = "prompt";
  // **有权限就直接定位一次。**
  // 之前是「权限开了也不定位」——地图停在写死的北京坐标上。
  if (locPerm.value === "granted") {
    void locate();
  }
}

/**
 * 申请定位权限 —— **系统的那个弹窗**。
 *
 * 什么时候弹：用户在这页上点了「要记录足迹」，
 * 说明他已经知道为什么要定位了。这时候弹系统对话框才不突兀。
 */
async function askLocation() {
  const r = await requestPermission("location");
  if (r.granted) {
    locPerm.value = "granted";
    // 权限拿到了就**马上定位一次**——不然用户点了授权却什么都没发生。
    void locate();
    say("定位开了，采集器会自己在后台记");
  } else {
    locPerm.value = "denied";
    say("没拿到定位权限，足迹就记不了");
  }
}

onMounted(async () => {
  void initMap();
  void refreshPermission();

  const cfg = await engineConfig();
  if (!cfg) return;
  try {
    const c = new EngineClient(cfg.baseUrl, cfg.token);
    const obs = (await c.observation()) as {
      mine?: { days?: { date: string; driving_km?: number; outings?: number }[] };
    };
    const days = obs.mine?.days ?? [];
    hasDays.value = days.length > 0;
    if (days.length) {
      const today = days[days.length - 1]!;
      const km = today.driving_km ?? 0;
      routeSummary.value = `今日 ${km.toFixed(1)}km · ${today.outings ?? 0} 次外出`;
      demo.value = false;
    }
  } catch {
    /* 观察数据取不到——下面会显示「还没有记录」。 */
  }
});

onUnmounted(() => {
  if (toastTimer) window.clearTimeout(toastTimer);
  try {
    amap.value?.destroy();
  } catch {
    /* 忽略。 */
  }
});
</script>

<template>
  <div class="kraft-workbench relative flex h-[100dvh] w-full flex-col overflow-hidden inset-top inset-bottom">
    <div class="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
      <div class="absolute -left-4 top-20 h-5 w-24 -rotate-12 bg-cream-card/20" />
      <div class="absolute -right-5 bottom-32 h-5 w-28 rotate-12 bg-cream-card/20" />
    </div>

    <!-- 固定顶部剪纸导航 + 约会模式切换 -->
    <header class="relative z-20 flex shrink-0 items-center justify-between gap-2 px-4 pb-2 pt-5">
      <div class="flex items-center gap-1" aria-label="足迹地图">
        <span
          class="paper-shadow-sm -rotate-2 bg-cream-card px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >足</span
        >
        <span
          class="paper-shadow-sm rotate-2 bg-card-yellow px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >迹</span
        >
        <span
          class="paper-shadow-sm -rotate-1 bg-card-blue px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >地</span
        >
        <span
          class="paper-shadow-sm rotate-2 bg-card-pink px-1.5 py-0.5 text-[12px] font-medium leading-none text-ink-charcoal"
          >图</span
        >
      </div>

      <button
        type="button"
        :aria-pressed="dateMode"
        class="paper-btn-tag paper-shadow-sm rotate-1 flex items-center gap-1.5 bg-card-pink px-3 py-1 text-[11px] font-medium text-ink-charcoal"
        @click="toggleDateMode"
      >
        <span
          class="h-2 w-2 rounded-full"
          :class="dateMode ? 'bg-card-rose' : 'bg-ink-charcoal/40'"
        />
        <span>约会模式：{{ dateMode ? "开" : "关" }}</span>
      </button>
    </header>

    <main class="relative z-10 flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-4 py-2 no-scrollbar">
      <!-- 筛选条 + 路线耗时 -->
      <div class="flex items-center justify-between gap-2">
        <div class="flex items-center gap-1.5">
          <button
            v-for="f in FILTERS"
            :key="f"
            type="button"
            class="map-filter paper-btn-tag paper-shadow-sm px-2.5 py-1 text-[11px]"
            :class="
              filter === f
                ? '-rotate-1 bg-card-yellow font-medium text-ink-charcoal'
                : 'rotate-1 bg-cream-card text-pencil-gray'
            "
            @click="filter = f"
          >
            {{ f }}
          </button>
        </div>
        <span class="washi-tape px-2 py-0.5 text-[10px] text-ink-charcoal">{{ routeSummary }}</span>
      </div>

      <!--
        权限卡片。

        **不主动弹系统对话框**——一进 App 就弹是骚扰。
        这里只说清楚「为什么需要」和「现在什么状态」，
        用户点了按钮，系统那个弹窗才出来。
      -->
      <section
        v-if="locPerm !== 'granted' || locateError || myPos"
        class="sticker-wobble torn-scrap-2 paper-shadow-md flex flex-col gap-2.5 p-3.5"
        :class="locPerm !== 'granted' ? 'bg-card-yellow' : 'bg-cream-card'"
      >
        <div class="flex items-center justify-between gap-2">
          <span class="text-[13px] font-medium text-ink-charcoal">
            {{
              locPerm !== "granted"
                ? "要记足迹，先得知道你在哪"
                : locateError
                  ? "没定位上"
                  : "找到你了"
            }}
          </span>
          <span class="paper-shadow-sm bg-cream-card px-2 py-0.5 text-[10px] text-ink-charcoal">
            {{
              locPerm === "granted"
                ? myPos
                  ? `精度 ${Math.round(myPos.accuracy)} 米`
                  : "已开启"
                : locPerm === "denied"
                  ? "已拒绝"
                  : "未开启"
            }}
          </span>
        </div>
        <p class="font-hand text-[12px] leading-snug text-ink-charcoal">
          {{
            locPerm === "denied"
              ? "定位被拒绝了，足迹就记不了。到系统设置里可以再打开。"
              : locateError
                ? `定位没成功：${locateError}`
                : "开了定位，App 才认得出「你们在同一个地方待了多久」。原始坐标只留在这台设备上。"
          }}
        </p>
        <button
          v-if="locPerm === 'prompt'"
          type="button"
          class="torn-strip paper-shadow-sm self-start bg-card-coral px-4 py-1.5 text-[12px] font-medium text-neutral-950"
          @click="askLocation"
        >
          打开定位权限
        </button>
        <button
          v-else-if="locPerm === 'denied'"
          type="button"
          class="torn-strip paper-shadow-sm self-start bg-cream-card px-4 py-1.5 text-[12px] font-medium text-ink-charcoal"
          @click="say('到系统设置 → 应用 → 权限 → 定位里打开')"
        >
          去系统设置里开
        </button>
        <button
          v-else
          type="button"
          :disabled="locating"
          class="torn-strip paper-shadow-sm self-start bg-card-coral px-4 py-1.5 text-[12px] font-medium text-neutral-950 disabled:opacity-60"
          @click="locate"
        >
          {{ locating ? "在找…" : "重新定位" }}
        </button>
      </section>

      <!-- 装进剪纸相框里的地图 -->
      <section
        class="sticker-wobble torn-scrap-1 paper-shadow-md relative bg-cream-card p-2.5"
      >
        <span class="washi-tape absolute -top-1.5 left-8 z-20 h-3 w-8 -rotate-6" aria-hidden="true" />
        <span class="washi-tape absolute -top-1.5 right-8 z-20 h-3 w-8 rotate-6" aria-hidden="true" />

        <!--
          真地图。

          **容器不能用 v-show 藏起来**——display:none 时容器尺寸是 0，
          地图初始化拿到的宽高都是 0，坐标换算（lngLatToContainer）全错，
          贴纸就会飞到地图外面去。
          所以容器始终占位，纸片示意改成盖在上面。
        -->
        <div
          ref="mapEl"
          class="relative h-[268px] w-full overflow-hidden border border-dashed border-ink-charcoal/20"
        ></div>

        <!-- 纸片示意（地图加载中、或加载不了时顶上来） -->
        <div
          v-if="!mapReady"
          class="absolute inset-0 overflow-hidden border border-dashed border-ink-charcoal/20"
          style="background-color: #f4f5f6"
        >
          <svg
            class="pointer-events-none absolute inset-0 h-full w-full"
            viewBox="0 0 340 268"
            fill="none"
            aria-hidden="true"
          >
            <path
              d="M-10 210 C75 190, 145 235, 225 210 C280 190, 320 210, 355 200 L355 250 C305 260, 250 240, 190 258 C115 274, 55 235, -10 252 Z"
              fill="#DCE9F5"
            />
            <path d="M0 70H340M0 150H340M92 0V268M232 0V268" stroke="#E3E6EA" stroke-width="5" />
            <path d="M40 0L140 268M295 0L245 268" stroke="#E8EAEE" stroke-width="3" />
            <path
              d="M64 76 Q 118 148, 168 158 T 264 82"
              stroke="#D95B26"
              stroke-width="2.5"
              stroke-linecap="round"
              class="route-dash"
            />
            <circle r="4.5" fill="#FF9A6C" stroke="#3A3A3A" stroke-width="1.5">
              <animateMotion
                dur="4.2s"
                repeatCount="indefinite"
                path="M64 76 Q 118 148, 168 158 T 264 82"
              />
            </circle>
          </svg>

          <span
            class="paper-shadow-sm pointer-events-none absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 bg-cream-card/95 px-2 py-1 font-hand text-[11px] text-ink-charcoal"
            >底图还没加载出来</span
          >
        </div>

        <!-- 贴纸坐标（真地图和示意图共用） -->
        <button
          v-for="p in visiblePins"
          :key="p.key"
          type="button"
          class="map-pin absolute z-10 flex -translate-x-1/2 -translate-y-full flex-col items-center gap-1"
          :style="pinStyle(p)"
          @click="pick(p)"
        >
          <span
            class="paper-shadow-sm px-2 py-0.5 text-[11px] font-medium"
            :class="[
              p.tone === 'yellow' ? 'bg-card-yellow -rotate-2 text-ink-charcoal' : '',
              p.tone === 'pink' ? 'bg-card-pink rotate-2 text-ink-charcoal' : '',
              p.tone === 'blue' ? 'bg-card-blue -rotate-1 text-ink-charcoal' : '',
              p.tone === 'coral' ? 'bg-card-coral rotate-1 text-neutral-950' : '',
            ]"
            >{{ p.title }}</span
          >
          <span
            class="paper-shadow-sm h-3 w-3 rounded-full border-2"
            :class="[
              p.tone === 'yellow' ? 'border-cream-card bg-card-coral' : '',
              p.tone === 'pink' ? 'border-ink-charcoal bg-card-pink' : '',
              p.tone === 'blue' ? 'border-ink-charcoal bg-card-blue' : '',
              p.tone === 'coral' ? 'border-cream-card bg-card-rose' : '',
            ]"
          />
        </button>

      <!--
        「我在这儿」。

        贴纸钉在**地点**上（经纬度转屏幕像素），
        不是钉在屏幕上——地图一动它就跟着动。
      -->
      <div
        v-if="myPos"
        class="pointer-events-none absolute z-20 -translate-x-1/2 -translate-y-1/2"
        :style="myPosStyle()"
      >
        <span
          class="map-pin paper-shadow-sm flex h-4 w-4 items-center justify-center rounded-full border-2 border-cream-card bg-card-blue"
          aria-hidden="true"
        >
          <span class="h-1.5 w-1.5 rounded-full bg-cream-card" />
        </span>
      </div>

      <!-- 实体图钉控制钮 -->
        <div class="absolute bottom-5 right-1.5 z-20 flex flex-col gap-1.5">
          <button
            type="button"
            aria-label="放大"
            class="pushpin-btn flex h-7 w-7 items-center justify-center rounded-full border border-ink-charcoal/25 bg-cream-card text-[13px] font-semibold text-ink-charcoal"
            @click="say('放大地图相框')"
          >
            +
          </button>
          <button
            type="button"
            aria-label="缩小"
            class="pushpin-btn flex h-7 w-7 items-center justify-center rounded-full border border-ink-charcoal/25 bg-cream-card text-[13px] font-semibold text-ink-charcoal"
            @click="say('缩小地图相框')"
          >
            −
          </button>
          <button
            type="button"
            aria-label="回到定位"
            :disabled="locating"
            class="pushpin-btn flex h-7 w-7 items-center justify-center rounded-full bg-card-coral text-[11px] font-semibold text-neutral-950 disabled:opacity-60"
            @click="locate"
          >
            ◎
          </button>
        </div>
      </section>

      <!--
        没有足迹的时候说清楚为什么。

        **不要拿编的地点顶上**——那是用户没去过的地方。

        放在地图框**外面**：放里面会盖住高德的版权署名。
      -->
      <section
        v-if="!pins.length"
        class="sticker-wobble torn-scrap-1 paper-shadow-sm flex flex-col gap-1.5 bg-cream-card p-3.5"
      >
        <span class="text-[13px] font-medium text-ink-charcoal">
          {{ hasDays ? "这一天还没留下可钉的点" : "还没有足迹" }}
        </span>
        <span class="font-hand text-[12px] leading-snug text-pencil-gray">
          {{
            hasDays
              ? "停留点和路线还在算，算好了就钉上来"
              : locPerm === "granted"
                ? "定位开着，等采集器记下第一段停留"
                : "先在上面把定位权限打开"
          }}
        </span>
      </section>

      <!-- 约会模式专属横幅 -->
      <section
        v-if="dateMode"
        class="torn-scrap-1 paper-shadow-md -rotate-1 flex items-center justify-between gap-2 bg-card-pink p-3"
      >
        <div class="flex flex-col gap-0.5">
          <span class="text-[12px] font-medium text-ink-charcoal">约会模式已开启 · 共享心动路线</span>
          <span class="font-hand text-[12px] text-ink-charcoal">
            已自动串联 19:20 云南菜 → 20:05 银杏长椅 → 江边落日座
          </span>
        </div>
        <button
          type="button"
          class="torn-strip paper-shadow-sm shrink-0 bg-card-coral px-2.5 py-1 text-[10px] font-medium text-neutral-950"
          @click="say('已生成约会邀请纸条')"
        >
          邀他同行
        </button>
      </section>

      <!-- 选中坐标的详情卡 -->
      <section
        v-if="selected"
        class="sticker-wobble torn-scrap-2 paper-shadow-md rotate-1 relative flex flex-col gap-1.5 bg-card-blue p-3.5"
      >
        <div class="flex items-center justify-between gap-2">
          <h2 class="text-[14px] font-medium text-ink-charcoal">{{ selected.title }}</h2>
          <span
            class="paper-shadow-sm bg-card-yellow px-2 py-0.5 text-[10px] font-medium text-ink-charcoal"
            >{{ selected.tag }}</span
          >
        </div>
        <p class="text-[12px] font-light leading-relaxed text-ink-charcoal">{{ selected.note }}</p>
        <div class="flex items-center justify-end gap-2 pt-1">
          <button
            type="button"
            class="paper-btn-tag paper-shadow-sm -rotate-1 bg-cream-card px-2.5 py-1 text-[11px] text-ink-charcoal"
            @click="say('已补记一笔手账心情')"
          >
            补记心情
          </button>
          <button
            type="button"
            class="torn-strip paper-shadow-sm bg-card-coral px-3.5 py-1 text-[11px] font-medium text-neutral-950"
            @click="say('已润色成邀约，准备递出')"
          >
            递给他一起去
          </button>
        </div>
      </section>

      <p v-if="demo" class="px-1 text-[10px] text-pencil-gray">
        点位只在本机算——设备域给的是聚合值，原始坐标不上云。
      </p>
    </main>

    <BottomNav active="map" @change="(k) => emit('change', k)" />
    <ToastHost :message="toast.message" :visible="toast.visible" />
  </div>
</template>
