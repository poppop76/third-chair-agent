<script setup lang="ts">
/**
 * 地图 API 设置。
 *
 * 一家有几把 key，按槽位分开填：
 *
 *   android       定位 SDK
 *   web           Web 服务（算路 / 地理编码 / POI）
 *   js            Web 端(JS API)，地图底图
 *   js_security   JS 安全密钥（选填）
 *
 * 各家的「服务平台」类型不能混用——
 * 拿 JS 的 key 去调 Web 服务接口会被拒。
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

/**
 * 测试结果（贴在这一栏的按钮边上，不弹到顶上）。
 */
const testResult = ref<Record<string, { ok: boolean; text: string }>>({});

/** 试一下这把 key 能不能用。 */
async function testKey(p: MapProviderEntryView, slot: string) {
  const c = await ensureClient();
  if (!c) return;
  busy.value = true;
  const k = `${p.id}:${slot}`;
  try {
    const r = await c.testProvider("map", p.id, slot);
    testResult.value = {
      ...testResult.value,
      [k]: { ok: true, text: r.message ?? "连上了" },
    };
  } catch (err) {
    testResult.value = {
      ...testResult.value,
      [k]: { ok: false, text: `用不了：${(err as Error).message}` },
    };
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
      </div>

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
              <span class="flex items-center gap-1.5 text-[12px] text-ink-charcoal">
                {{ s.title }}
                <span
                  v-if="s.optional"
                  class="paper-shadow-sm bg-ink-charcoal/10 px-1.5 py-0.5 text-[9px] text-ink-charcoal/70"
                  >选填</span
                >
              </span>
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
              <!--
                「试」只给 Web 服务那把。

                JS 的 key 调不了 Web 服务接口（高德会回
                USERKEY_PLAT_NOMATCH），拿它去探 Web 服务
                一定是错的。JS 的 key 对不对，看地图出不出来就知道。
              -->
              <button
                v-if="s.slot === 'web'"
                type="button"
                :disabled="busy || !s.has_key"
                class="paper-btn-tag shrink-0 px-2 py-1.5 text-[10px] text-ink-charcoal disabled:opacity-40"
                @click="testKey(p, s.slot)"
              >
                试
              </button>
              <span
                v-if="testResult[`${p.id}:${s.slot}`]"
                class="flex min-w-0 items-center gap-1 text-[10px]"
                :class="
                  testResult[`${p.id}:${s.slot}`].ok ? 'text-[#1F9D55]' : 'text-red-700'
                "
              >
                <span class="shrink-0 text-[11px] font-bold" aria-hidden="true">{{
                  testResult[`${p.id}:${s.slot}`].ok ? "✓" : "✕"
                }}</span>
                <span class="truncate">{{ testResult[`${p.id}:${s.slot}`].text }}</span>
              </span>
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


  </div>
</template>
