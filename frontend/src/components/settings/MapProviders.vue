<script setup lang="ts">
/**
 * 地图 API 设置。
 *
 * ## 为什么要按「槽位」分
 *
 * 同一家要**两把**（甚至三把）key，而且「服务平台」类型不同：
 *
 *   js            Web 端(JS API) 的 key —— 地图底图用它
 *   js_security   JS 安全密钥 —— 2021 年后的 JS key 必须配
 *   web           Web 服务（算路 / 地理编码 / POI）的 key
 *
 * 拿定位 SDK 的 key 去调 Web 服务接口，会被回 INVALID_USER_KEY。
 * 所以这里按槽位分开填，每一把都写清楚「去哪儿申请」。
 *
 * ## 有一把 key 改不了
 *
 * **Android 定位 SDK 的 key**（`AMAP_KEY` 那些）是编译期进 APK 的——
 * 它绑包名 + 签名 SHA1，运行时改没有意义。
 * 这里如实说明，不假装能改。
 */
import { computed, onMounted, ref } from "vue";
import { showToast } from "@/engine/toast";

import { EngineClient } from "@/engine/client";
import { engineConfig } from "@/engine/native";
import { resetAmapKeys } from "@/engine/amap";
import VendorIcon from "@/components/VendorIcon.vue";
import type { MapProviderEntryView, ProvidersView } from "@/engine/types";

const view = ref<ProvidersView | null>(null);
/** 正在填的 Key：key = `${providerId}:${slot}`。 */
const keyDrafts = ref<Record<string, string>>({});
const busy = ref(false);

const providers = computed<MapProviderEntryView[]>(
  () => view.value?.map.providers ?? [],
);

/** 地图厂商的图标 id（跟模型那栏的 id 不是一套）。 */
const MAP_ICON: Record<string, string> = {
  amap: "amap",
  baidu: "baidu",
  tencent: "tencentmap",
};
const activeId = computed(() => view.value?.map.active ?? "");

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
  if (!c) {
    showToast("设备域还没起来", "error");
    return;
  }
  try {
    view.value = await c.providers();
  } catch (err) {
    showToast(`地图设置没取到：${(err as Error).message}`, "error");
  }
}

onMounted(load);

function draftKey(pid: string, slot: string): string {
  return keyDrafts.value[`${pid}:${slot}`] ?? "";
}

function setDraftKey(pid: string, slot: string, v: string) {
  keyDrafts.value = { ...keyDrafts.value, [`${pid}:${slot}`]: v };
}

/** 存一把 Key。 */
async function saveKey(p: MapProviderEntryView, slot: string) {
  const c = await ensureClient();
  if (!c) return;
  const v = draftKey(p.id, slot).trim();
  if (!v) {
    showToast("还没填 Key", "warn");
    return;
  }
  busy.value = true;
  try {
    await c.setProviderKey("map", p.id, v, slot);
    setDraftKey(p.id, slot, "");
    // 地图 key 变了，运行时缓存要丢掉——不然改了不生效。
    resetAmapKeys();
    await load();
    showToast("存好了", "success");
  } catch (err) {
    showToast(`没存上：${(err as Error).message}`, "error");
  } finally {
    busy.value = false;
  }
}

/** 删一把 Key。 */
async function removeKey(p: MapProviderEntryView, slot: string) {
  const c = await ensureClient();
  if (!c) return;
  busy.value = true;
  try {
    await c.deleteProviderKey("map", p.id, slot);
    resetAmapKeys();
    await load();
    showToast("删了", "info");
  } catch (err) {
    showToast(`没删掉：${(err as Error).message}`, "error");
  } finally {
    busy.value = false;
  }
}

/** 试一下这把 key 能不能用。 */
async function testKey(p: MapProviderEntryView, slot: string) {
  const c = await ensureClient();
  if (!c) return;
  busy.value = true;
  try {
    const r = await c.testProvider("map", p.id, slot);
    showToast(r.message ?? "连上了", "success");
  } catch (err) {
    showToast(`用不了：${(err as Error).message}`, "error");
  } finally {
    busy.value = false;
  }
}

/** 选用哪家（定位与算路默认跟它走）。 */
async function activate(p: MapProviderEntryView) {
  const c = await ensureClient();
  if (!c) return;
  busy.value = true;
  try {
    view.value = await c.activateProvider("map", p.id);
    showToast(`现在用 ${p.name}`, "success");
  } catch (err) {
    showToast(`切不过去：${(err as Error).message}`, "error");
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="flex flex-col gap-3.5">
    <section
      class="sticker-wobble torn-scrap-2 paper-shadow-md relative flex flex-col gap-2.5 bg-cream-card p-3.5"
    >
      <span class="washi-tape absolute -top-1.5 right-6 z-20 h-3 w-8 rotate-12" aria-hidden="true" />
      <div class="flex items-center justify-between gap-2">
        <h2 class="text-[14px] font-medium text-ink-charcoal">地图 API</h2>
        <span class="paper-shadow-sm bg-card-blue px-2 py-0.5 text-[10px] text-ink-charcoal">
          每家几把钥匙
        </span>
      </div>
      <p class="font-hand text-[12px] leading-snug text-pencil-gray">
        同一个控制台里，「Web端(JS)」和「Web服务」是<strong class="font-medium">两种不同的 key</strong>，
        拿错了会被回「key 不合法」。分开填。
      </p>

      <ul class="flex flex-col gap-3">
        <li
          v-for="p in providers"
          :key="p.id"
          class="paper-shadow-sm flex flex-col gap-2 bg-cream-card/90 p-2.5"
          :class="activeId === p.id ? 'ring-2 ring-card-coral' : ''"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="flex min-w-0 items-center gap-2">
              <VendorIcon :id="MAP_ICON[p.id] ?? p.id" :size="26" />
              <span class="truncate text-[13px] font-medium text-ink-charcoal">{{ p.name }}</span>
              <span
                v-if="activeId === p.id"
                class="paper-shadow-sm shrink-0 bg-card-coral px-1.5 py-0.5 text-[9px] font-medium text-neutral-950"
                >在用</span
              >
            </span>
            <span class="flex shrink-0 items-center gap-1.5">
              <button
                v-if="activeId !== p.id"
                type="button"
                class="paper-btn-tag px-2 py-0.5 text-[10px] text-ink-charcoal/70"
                @click="activate(p)"
              >
                用这家
              </button>
            </span>
          </div>

          <span v-if="p.note" class="text-[10px] leading-snug text-pencil-gray">
            {{ p.note }}
          </span>

          <!-- 每个槽位一把 key -->
          <div
            v-for="s in p.slots"
            :key="s.slot"
            class="flex flex-col gap-1 border-t border-dashed border-ink-charcoal/15 pt-2"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="text-[12px] text-ink-charcoal">{{ s.title }}</span>
              <span
                v-if="s.has_key"
                class="paper-shadow-sm bg-card-blue/70 px-1.5 py-0.5 text-[9px] text-ink-charcoal"
                >已配</span
              >
            </div>
            <span v-if="s.hint" class="text-[10px] leading-snug text-pencil-gray">
              {{ s.hint }}
            </span>
            <div class="flex items-center gap-1.5">
              <input
                :value="draftKey(p.id, s.slot)"
                type="password"
                :placeholder="s.has_key ? '已配一把（留空表示不改）' : '填这一把 key'"
                class="paper-input min-w-0 flex-1 px-2.5 py-1.5 font-hand text-[12px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
                @input="setDraftKey(p.id, s.slot, ($event.target as HTMLInputElement).value)"
              />
              <button
                type="button"
                :disabled="busy"
                class="torn-strip paper-shadow-sm shrink-0 bg-card-coral px-2.5 py-1.5 text-[10px] font-medium text-neutral-950 disabled:opacity-60"
                @click="saveKey(p, s.slot)"
              >
                存
              </button>
              <button
                type="button"
                :disabled="busy || !s.has_key"
                class="paper-btn-tag shrink-0 px-2 py-1.5 text-[10px] text-ink-charcoal disabled:opacity-40"
                @click="testKey(p, s.slot)"
              >
                试
              </button>
              <button
                type="button"
                :disabled="busy || !s.has_key"
                aria-label="删掉这把 key"
                class="shrink-0 px-1 text-[11px] text-red-800/60 disabled:opacity-30"
                @click="removeKey(p, s.slot)"
              >
                ✕
              </button>
            </div>
          </div>
        </li>
      </ul>
    </section>

    <section
      class="sticker-wobble torn-scrap-1 paper-shadow-sm flex flex-col gap-1.5 bg-card-blue p-3.5"
    >
      <span class="text-[13px] font-medium text-ink-charcoal">还有一把改不了</span>
      <span class="font-hand text-[12px] leading-snug text-ink-charcoal">
        <strong class="font-medium">Android 定位 SDK 的 key</strong>（AMAP_KEY / BAIDU_KEY / TENCENT_KEY）
        是编译期打进 APK 的——它绑包名 + 签名 SHA1，运行时改没有意义。
        要换得改 local.properties 重新打包。
      </span>
      <span class="font-hand text-[12px] leading-snug text-ink-charcoal">
        不配也没关系：App 会退回<strong class="font-medium">系统定位</strong>（零依赖零 key），
        足迹、停留、行程照样记，只是精度差一点。
      </span>
    </section>
  </div>
</template>
