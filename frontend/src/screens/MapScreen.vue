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
 * ## 点位：现在还是演示坐标
 *
 * 设备的观察数据只给**聚合值**（哪天出去多远、待了多久），
 * **不给坐标**——原始坐标不上云是产品的隐私承诺。
 *
 * 所以真地图上的点位暂时是演示坐标。要显示真实位置点，
 * 得让设备域开一个**只在本机**的端点（原始坐标本来就在本机 48 小时缓冲里）。
 */
import { computed, onMounted, onUnmounted, ref } from "vue";

import BottomNav from "@/components/BottomNav.vue";
import ToastHost from "@/components/ToastHost.vue";
import { loadAmap, type AMapInstance } from "@/engine/amap";
import { EngineClient } from "@/engine/client";
import { engineConfig } from "@/engine/native";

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

const DEMO_PINS: Pin[] = [
  {
    key: "p1",
    title: "云南菜小馆",
    tag: "19:20 · 约会起点",
    note: "上次你说加班太累，想这周六一起去喝热乎乎的菌汤。",
    kind: "约会心愿",
    lng: 116.397428,
    lat: 39.90923,
    x: 4,
    y: 8,
    tone: "yellow",
  },
  {
    key: "p2",
    title: "银杏路木长椅",
    tag: "20:05 · 散步终点",
    note: "吵架后各自冷静二十分钟，最后在这里买了两杯热可可和好。",
    kind: "约会心愿",
    lng: 116.403,
    lat: 39.9165,
    x: 80,
    y: 9,
    tone: "pink",
  },
  {
    key: "p3",
    title: "十点半地铁口",
    tag: "22:38 · 情绪记录",
    note: "加班晚归看到你睡了有点小委屈，但没有发脾气，先写进了第三把椅子。",
    kind: "情绪打卡",
    lng: 116.392,
    lat: 39.9042,
    x: 24,
    y: 34,
    tone: "blue",
  },
  {
    key: "p4",
    title: "江边落日双人座",
    tag: "约会模式 · 推荐路线",
    note: "约会模式已解锁：晚风吹过江面时，最适合并肩坐着喝一杯热拿铁。",
    kind: "约会心愿",
    lng: 116.4135,
    lat: 39.9155,
    x: 62,
    y: 72,
    tone: "coral",
  },
];

const FILTERS = ["全部", "约会心愿", "情绪打卡"];

const pins = ref<Pin[]>(DEMO_PINS);
const filter = ref("全部");
const dateMode = ref(false);
const selected = ref<Pin | null>(DEMO_PINS[0]!);
const demo = ref(true);
const routeSummary = ref("全程 3.2km · 28min");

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

onMounted(async () => {
  void initMap();

  const cfg = await engineConfig();
  if (!cfg) return;
  try {
    const c = new EngineClient(cfg.baseUrl, cfg.token);
    const obs = (await c.observation()) as {
      mine?: { days?: { date: string; driving_km?: number; outings?: number }[] };
    };
    const days = obs.mine?.days ?? [];
    if (days.length) {
      const today = days[days.length - 1]!;
      const km = today.driving_km ?? 0;
      routeSummary.value = `今日 ${km.toFixed(1)}km · ${today.outings ?? 0} 次外出`;
      demo.value = false;
    }
  } catch {
    /* 观察数据取不到，保留演示数据。 */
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
            class="paper-shadow-sm pointer-events-none absolute left-12 top-28 -rotate-3 bg-cream-card/95 px-1.5 py-0.5 font-hand text-[9px] text-ink-charcoal"
            >19:20 · 1.4km</span
          >
          <span
            class="paper-shadow-sm pointer-events-none absolute right-14 top-24 rotate-3 bg-cream-card/95 px-1.5 py-0.5 font-hand text-[9px] text-ink-charcoal"
            >20:05 · 1.8km</span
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
            class="pushpin-btn flex h-7 w-7 items-center justify-center rounded-full bg-card-coral text-[11px] font-semibold text-neutral-950"
            @click="say('已回到当前位置')"
          >
            ◎
          </button>
        </div>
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
        点位还是演示坐标——设备只给聚合值，原始坐标不上云。
      </p>
    </main>

    <BottomNav active="map" @change="(k) => emit('change', k)" />
    <ToastHost :message="toast.message" :visible="toast.visible" />
  </div>
</template>
