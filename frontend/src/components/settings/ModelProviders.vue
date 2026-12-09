<script setup lang="ts">
/**
 * 模型供应商管理。
 *
 * ## 为什么是「列表页 + 详情页」两级
 *
 * 一屏塞十几家厂商的地址、Key、模型清单，谁都看不动。
 * 手机 App 的规矩是：列表只回答「有哪些、现在用哪家」，
 * 细节（地址、Key、模型）进详情页。
 *
 * ## 为什么地址预填
 *
 * 地址是**厂商的公开信息**，不是用户的秘密。内置在代码里，
 * 新用户不用先去官网注册才知道有哪几家 —— 选一家、填 Key，完事。
 *
 * ## Key 怎么显示
 *
 * Key 存在本机的保管库里，界面上**默认藏起来**（显示成星号），
 * 右上角一个「显示」开关——点一下才真的把 Key 取出来。
 *
 * 这跟浏览器里那些「显示/隐藏 Key」的做法一样，因为引擎那边
 * 现在**能回显**了（`GET /v1/providers/keys`）。
 * 之前不能回显，是因为那会儿没有这条口子。
 */
import { computed, onMounted, ref } from "vue";
import { showToast } from "@/engine/toast";

import { EngineClient } from "@/engine/client";
import SlideSwitch from "@/components/SlideSwitch.vue";
import VendorIcon from "@/components/VendorIcon.vue";
import { engineConfig } from "@/engine/native";
import type { ModelProviderView, ProvidersView } from "@/engine/types";

const view = ref<ProvidersView | null>(null);
/** 现在打开的是哪一家的详情（空串 = 在列表页）。 */
const detailId = ref("");

/** 详情页正在编辑的内容（从列表里拷一份出来）。 */
const editBaseUrl = ref("");
const editName = ref("");
/** 新填的 Key（存完就清空——不留一份在内存里）。 */
const apiKey = ref("");
/**
 * 保管库里**已经存着**的那把 Key（点「显示」才取出来）。
 */
const storedKey = ref("");
/** Key 显示不显示。 */
const keyVisible = ref(false);
/** 自定义模型名（用户手加的）。 */
const newModel = ref("");
/** 模型列表的搜索词。 */
const modelSearch = ref("");

const busy = ref(false);

const providers = computed<ModelProviderView[]>(
  () => view.value?.model.providers ?? [],
);
const activeId = computed(() => view.value?.model.active ?? "");

/**
 * **配好了的**（存过 Key 的那些）。
 *
 * 上面那一栏放的就是它们——配好的才值得单独列出来，
 * 剩下的只是「还没配的清单」。
 */
const configured = computed(() => providers.value.filter((p) => p.has_key));

/** 正在看详情的那家。 */
const detail = computed(
  () => providers.value.find((p) => p.id === detailId.value) ?? null,
);

/** 详情页里过滤后的模型清单。 */
const visibleModels = computed(() => {
  const list = detail.value?.models ?? [];
  const q = modelSearch.value.trim().toLowerCase();
  if (!q) return list;
  return list.filter((m) => m.id.toLowerCase().includes(q));
});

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
    showToast(`供应商清单没取到：${(err as Error).message}`, "error");
  }
}

onMounted(load);

// --------------------------------------------------------------------------
// 列表
// --------------------------------------------------------------------------

/** 存清单（地址、开关、顺序、模型清单）。 */
async function saveAll(next: ProvidersView) {
  const c = await ensureClient();
  if (!c) return;
  busy.value = true;
  try {
    view.value = await c.saveProviders(
      "model",
      next.model.providers.map((p) => ({
        id: p.id,
        name: p.name,
        base_url: p.base_url,
        enabled: p.enabled,
        order: p.order,
        models: p.models.map((m) => ({ id: m.id, enabled: m.enabled })),
      })),
      next.model.active,
    );
    showToast("存好了", "success");
  } catch (err) {
    showToast(`没存成功：${(err as Error).message}`, "error");
  } finally {
    busy.value = false;
  }
}

/** 启用 / 停用一家（上面的滑动开关用）。 */
async function setEnabled(p: ModelProviderView, enabled: boolean) {
  if (!view.value) return;
  const next: ProvidersView = {
    ...view.value,
    model: {
      ...view.value.model,
      providers: view.value.model.providers.map((x) =>
        x.id === p.id ? { ...x, enabled } : x,
      ),
    },
  };
  await saveAll(next);
}

/** 把某家设为当前生效的。 */
async function activate(p: ModelProviderView) {
  const c = await ensureClient();
  if (!c) return;
  busy.value = true;
  try {
    view.value = await c.activateProvider("model", p.id);
    showToast(`现在用 ${p.name}`, "success");
  } catch (err) {
    showToast(`切不过去：${(err as Error).message}`, "error");
  } finally {
    busy.value = false;
  }
}


// --------------------------------------------------------------------------
// 详情
// --------------------------------------------------------------------------

/** 进详情页。 */
function openDetail(p: ModelProviderView) {
  detailId.value = p.id;
  editBaseUrl.value = p.base_url;
  editName.value = p.name;
  apiKey.value = "";
  newModel.value = "";
  modelSearch.value = "";
}

/** 回列表。 */
function closeDetail() {
  detailId.value = "";
}

/**
 * 显示 / 隐藏这把 Key。
 *
 * 第一次点「显示」才去引擎那边取（取一次就够）。
 * 关掉的时候界面上留的是**星号**，不是真 Key。
 */
async function toggleKeyVisible(): Promise<void> {
  const p = detail.value;
  if (!p) return;
  if (keyVisible.value) {
    keyVisible.value = false;
    return;
  }
  const c = await ensureClient();
  if (!c) return;
  busy.value = true;
  try {
    if (!storedKey.value) {
      const r = await c.revealProviderKey("model", p.id);
      storedKey.value = r.value ?? "";
    }
    keyVisible.value = true;
  } catch (err) {
    showToast(`Key 没取到：${(err as Error).message}`, "error");
  } finally {
    busy.value = false;
  }
}

/** 藏起来的时候显示成什么样。 */
const KEY_MASK = "•".repeat(12);

/**
 * 界面上显示的那串。
 *
 * - 开着「显示」 -> 原样（保管库里那把）
 * - 关着 -> 星号（但**新填的**照常显示——
 *   用户正在打字，得看得见自己打了什么）
 */
const shownKey = computed(() => {
  const p = detail.value;
  if (!p) return "";
  if (keyVisible.value) return storedKey.value || apiKey.value;
  return apiKey.value || (p.has_key ? KEY_MASK : "");
});

/** 存这一家的地址 + Key + 模型清单。 */
async function saveDetail() {
  const c = await ensureClient();
  const p = detail.value;
  if (!c || !p || !view.value) return;
  busy.value = true;
  try {
    // 1) 先存 Key（有才存）。
    if (apiKey.value.trim()) {
      await c.setProviderKey("model", p.id, apiKey.value.trim());
      apiKey.value = "";
      // 存完重新藏起来——刚填的那把不该一直摊在屏幕上。
      storedKey.value = "";
      keyVisible.value = false;
    }
    // 2) 再存清单（地址、模型、开关）。
    const next: ProvidersView = {
      ...view.value,
      model: {
        ...view.value.model,
        providers: view.value.model.providers.map((x) =>
          x.id === p.id
            ? {
                ...x,
                name: editName.value.trim() || x.name,
                base_url: editBaseUrl.value.trim(),
              }
            : x,
        ),
      },
    };
    view.value = await c.saveProviders(
      "model",
      next.model.providers.map((x) => ({
        id: x.id,
        name: x.name,
        base_url: x.base_url,
        enabled: x.enabled,
        order: x.order,
        models: x.models.map((m) => ({ id: m.id, enabled: m.enabled })),
      })),
      next.model.active,
    );
    showToast("存好了", "success");
  } catch (err) {
    showToast(`没存成功：${(err as Error).message}`, "error");
  } finally {
    busy.value = false;
  }
}

/**
 * 把输入框里的 Key 先存起来。
 *
 * ## 为什么必须先存
 *
 * 用户填完 Key 直接点「获取模型」是很自然的动作——
 * 但如果这时 Key 还在输入框里、没进保管库，
 * 后端拿不到它，请求就带着空 Key 去厂商那边 -> 401。
 *
 * 报错信息会是「Key 不对」，而用户明明刚填了——
 * **这个反馈是骗人的**。所以先存，再调。
 *
 * @returns 有没有存成功
 */
async function saveKeyIfAny(): Promise<boolean> {
  const c = await ensureClient();
  const p = detail.value;
  if (!c || !p) return false;
  const v = apiKey.value.trim();
  if (!v) return true;          // 没填就当没这回事
  try {
    await c.setProviderKey("model", p.id, v);
    apiKey.value = "";
    return true;
  } catch (err) {
    showToast(`Key 没存上：${(err as Error).message}`, "error");
    return false;
  }
}

/** 问厂商要模型清单。 */
async function fetchModels() {
  const c = await ensureClient();
  const p = detail.value;
  if (!c || !p) return;
  busy.value = true;
  try {
    // 先把刚填的 Key 存上——不然请求带的是空 Key。
    if (!(await saveKeyIfAny())) return;
    const r = await c.fetchProviderModels(p.id);
    if (!r.models.length) {
      showToast("这家没给出模型清单，手填就行", "warn");
      return;
    }
    if (!view.value) return;
    const known = new Set(p.models.map((m) => m.id));
    const added = r.models.filter((m) => !known.has(m));
    const merged = [
      ...p.models,
      ...added.map((id) => ({ id, enabled: true })),
    ];
    const next: ProvidersView = {
      ...view.value,
      model: {
        ...view.value.model,
        providers: view.value.model.providers.map((x) =>
          x.id === p.id ? { ...x, models: merged } : x,
        ),
      },
    };
    view.value = await c.saveProviders(
      "model",
      next.model.providers.map((x) => ({
        id: x.id,
        name: x.name,
        base_url: x.base_url,
        enabled: x.enabled,
        order: x.order,
        models: x.models.map((m) => ({ id: m.id, enabled: m.enabled })),
      })),
      next.model.active,
    );
    showToast(
      added.length ? `加了 ${added.length} 个模型` : "这家就这些模型",
      "success",
    );
  } catch (err) {
    showToast(`没取到：${(err as Error).message}`, "error");
  } finally {
    busy.value = false;
  }
}

/** 手加一个模型。 */
async function addModel() {
  const id = newModel.value.trim();
  if (!id || !view.value || !detail.value) return;
  const p = detail.value;
  if (p.models.some((m) => m.id === id)) {
    showToast("这个模型已经在列表里了", "warn");
    return;
  }
  const next: ProvidersView = {
    ...view.value,
    model: {
      ...view.value.model,
      providers: view.value.model.providers.map((x) =>
        x.id === p.id
          ? { ...x, models: [...x.models, { id, enabled: true }] }
          : x,
      ),
    },
  };
  view.value = await saveProvidersOnly(next);
  newModel.value = "";
  showToast("加上了", "success");
}

/** 存清单但不弹「存好了」——内部用。 */
async function saveProvidersOnly(next: ProvidersView) {
  const c = await ensureClient();
  if (!c) return next;
  try {
    return await c.saveProviders(
      "model",
      next.model.providers.map((x) => ({
        id: x.id,
        name: x.name,
        base_url: x.base_url,
        enabled: x.enabled,
        order: x.order,
        models: x.models.map((m) => ({ id: m.id, enabled: m.enabled })),
      })),
      next.model.active,
    );
  } catch (err) {
    showToast(`没存成功：${(err as Error).message}`, "error");
    return next;
  }
}

/** 删一个模型。 */
async function removeModel(modelId: string) {
  if (!view.value || !detail.value) return;
  const p = detail.value;
  const next: ProvidersView = {
    ...view.value,
    model: {
      ...view.value.model,
      providers: view.value.model.providers.map((x) =>
        x.id === p.id
          ? { ...x, models: x.models.filter((m) => m.id !== modelId) }
          : x,
      ),
    },
  };
  view.value = await saveProvidersOnly(next);
  showToast("删了", "info");
}

/** 开/关一个模型。 */
async function toggleModel(modelId: string) {
  if (!view.value || !detail.value) return;
  const p = detail.value;
  const next: ProvidersView = {
    ...view.value,
    model: {
      ...view.value.model,
      providers: view.value.model.providers.map((x) =>
        x.id === p.id
          ? {
              ...x,
              models: x.models.map((m) =>
                m.id === modelId ? { ...m, enabled: !m.enabled } : m,
              ),
            }
          : x,
      ),
    },
  };
  view.value = await saveProvidersOnly(next);
}

/**
 * 测试连接的结果。
 *
 * ## 为什么显示在按钮旁边，不弹到顶上
 *
 * 顶部那条是给「全局事件」用的（存好了、错了、没网络）。
 * 「这家能不能连上」是**这一栏的事**——
 * 弹到屏幕顶上，用户得把眼睛移回去找是哪家出的问题。
 * 就在按钮边上，一眼看到。
 */
const testResult = ref<{ ok: boolean; text: string } | null>(null);

/** 试一下这家能不能用。 */
async function testConnection() {
  const c = await ensureClient();
  const p = detail.value;
  if (!c || !p) return;
  busy.value = true;
  testResult.value = null;
  try {
    // 同样先存 Key。
    if (!(await saveKeyIfAny())) return;
    const r = await c.testProvider("model", p.id);
    testResult.value = { ok: true, text: r.message ?? "连上了" };
  } catch (err) {
    testResult.value = { ok: false, text: `连不上：${(err as Error).message}` };
  } finally {
    busy.value = false;
  }
}

/** 恢复默认地址（内置清单里的官方地址）。 */
function restoreDefault() {
  const p = detail.value;
  if (!p) return;
  const catalog = providers.value.find((x) => x.id === p.id);
  editBaseUrl.value = catalog?.base_url ?? "";
  showToast("地址恢复成官方默认的了，存一下才生效", "info");
}
</script>

<template>
  <div class="flex flex-col gap-3.5">
    <!-- ============ 列表页 ============ -->
    <template v-if="!detail">
      <!--
        上面一栏：**配好了的模型**。

        为什么要单独一栏：
            19 家厂商摆一屏，用户找不到「我现在用的是哪家」。
            配好了的才值得单独列——它就是「我现在在用什么」。
      -->
      <section
        v-if="configured.length"
        class="sticker-wobble torn-scrap-2 paper-shadow-md relative flex flex-col gap-2.5 bg-cream-card p-3.5"
      >
        <span class="washi-tape absolute -top-1.5 right-6 z-20 h-3 w-8 rotate-12" aria-hidden="true" />
        <div class="flex items-center justify-between gap-2">
          <h2 class="text-[14px] font-medium text-ink-charcoal">配好的模型</h2>
          <span class="paper-shadow-sm bg-card-coral px-2 py-0.5 text-[10px] text-neutral-950">
            {{ configured.length }} 个
          </span>
        </div>
        <ul class="flex flex-col gap-2">
          <li
            v-for="p in configured"
            :key="p.id"
            class="paper-shadow-sm flex items-center gap-2.5 bg-cream-card/90 px-2.5 py-2"
            :class="activeId === p.id ? 'ring-2 ring-card-coral' : ''"
          >
            <VendorIcon :id="p.id" :size="30" />
            <button
              type="button"
              class="min-w-0 flex-1 text-left"
              @click="openDetail(p)"
            >
              <span class="flex items-center gap-1.5">
                <span class="truncate text-[13px] font-medium text-ink-charcoal">{{ p.name }}</span>
                <span
                  v-if="activeId === p.id"
                  class="paper-shadow-sm shrink-0 bg-card-coral px-1.5 py-0.5 text-[9px] font-medium text-neutral-950"
                  >在用</span
                >
              </span>
              <span class="block truncate text-[10px] text-pencil-gray">{{ p.base_url }}</span>
            </button>
            <button
              v-if="activeId !== p.id"
              type="button"
              class="paper-btn-tag shrink-0 px-2 py-1 text-[10px] text-ink-charcoal/80"
              @click="activate(p)"
            >
              用这家
            </button>
            <!--
              开关做成**左右滑动**的：
              拖到哪儿就是哪儿，拖一半松手会弹回去——
              一眼就知道「没开成」，不用点完才知道。
            -->
            <SlideSwitch
              :model-value="p.enabled"
              :label="`${p.name} 启用`"
              @update:model-value="(v: boolean) => setEnabled(p, v)"
            />
          </li>
        </ul>
        <p class="text-[10px] leading-snug text-pencil-gray">
          开关可以停用某一家（停了就不参与对话），但不删配置——
          关掉再打开还能用。
        </p>
      </section>

      <!--
        下面一栏：**全部厂商**，只管「配置」。

        这里**不放开关**——开关在上面那一栏（配好了的才有意义）。
        这一栏的职责就一件事：选一家、去配它。
      -->
      <section
        class="sticker-wobble torn-scrap-1 paper-shadow-md relative flex flex-col gap-2.5 bg-cream-card p-3.5"
      >
        <div class="flex items-center justify-between gap-2">
          <h2 class="text-[14px] font-medium text-ink-charcoal">模型厂商</h2>
          <span class="paper-shadow-sm bg-card-blue px-2 py-0.5 text-[10px] text-ink-charcoal">
            用你自己的 Key
          </span>
        </div>
        <p class="font-hand text-[12px] leading-snug text-pencil-gray">
          开源项目不替你付模型钱。选一家、填上你自己的 Key，就能聊了。
          官方地址已经填好了，不用自己查。
        </p>

        <ul class="flex flex-col gap-1.5">
          <li
            v-for="p in providers"
            :key="p.id"
            class="flex items-center gap-2.5 bg-cream-card/90 px-2.5 py-2"
          >
            <VendorIcon :id="p.id" :size="28" />
            <button
              type="button"
              class="min-w-0 flex-1 text-left"
              @click="openDetail(p)"
            >
              <span class="flex items-center gap-1.5">
                <span class="truncate text-[12px] font-medium text-ink-charcoal">{{ p.name }}</span>
                <span
                  v-if="p.has_key"
                  class="paper-shadow-sm shrink-0 bg-card-blue/70 px-1.5 py-0.5 text-[9px] text-ink-charcoal"
                  >已配</span
                >
              </span>
              <span class="block truncate text-[10px] text-pencil-gray">
                {{ p.base_url || "还没填地址" }}
              </span>
            </button>
            <button
              type="button"
              class="paper-btn-tag paper-shadow-sm shrink-0 px-2.5 py-1 text-[11px] text-ink-charcoal"
              @click="openDetail(p)"
            >
              配置
            </button>
          </li>
        </ul>

        <p class="text-[10px] leading-snug text-pencil-gray">
          Key 只存在这台设备上，不上传任何服务器——存进本机的保管库，填完当场生效。
        </p>
      </section>
    </template>

    <!-- ============ 详情页 ============ -->
    <template v-else-if="detail">
      <section
        class="sticker-wobble torn-scrap-1 paper-shadow-md relative flex flex-col gap-2.5 bg-cream-card p-3.5"
      >
        <div class="flex items-center justify-between gap-2">
          <button
            type="button"
            class="paper-btn-tag paper-shadow-sm px-2.5 py-1 text-[11px] text-ink-charcoal"
            @click="closeDetail"
          >
            ‹ 全部厂商
          </button>
          <span class="paper-shadow-sm bg-card-yellow px-2 py-0.5 text-[10px] text-ink-charcoal">
            {{ detail.name }}
          </span>
        </div>

        <p v-if="detail.note" class="font-hand text-[12px] leading-snug text-pencil-gray">
          {{ detail.note }}
        </p>

        <div class="flex flex-col gap-1">
          <label for="pName" class="text-[12px] text-ink-charcoal">显示名</label>
          <input
            id="pName"
            v-model="editName"
            type="text"
            class="paper-input w-full px-3 py-2 font-hand text-[13px] text-ink-charcoal focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
          />
        </div>

        <div class="flex flex-col gap-1">
          <label for="pUrl" class="text-[12px] text-ink-charcoal">API 地址</label>
          <div class="flex items-center gap-2">
            <input
              id="pUrl"
              v-model="editBaseUrl"
              type="url"
              inputmode="url"
              placeholder="https://api.deepseek.com/v1"
              class="paper-input min-w-0 flex-1 px-3 py-2 font-hand text-[13px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
            />
            <button
              type="button"
              class="paper-btn-tag paper-shadow-sm shrink-0 px-2 py-1.5 text-[10px] text-ink-charcoal"
              @click="restoreDefault"
            >
              恢复默认
            </button>
          </div>
          <span class="text-[10px] text-pencil-gray">
            官方地址已经填好了。中转站的话换成它给你的地址。
          </span>
        </div>

        <div class="flex flex-col gap-1">
          <div class="flex items-center justify-between gap-2">
            <label for="pKey" class="text-[12px] text-ink-charcoal">API Key</label>
            <button
              v-if="detail.has_key"
              type="button"
              :disabled="busy"
              class="paper-btn-tag paper-shadow-sm px-2 py-0.5 text-[10px] text-ink-charcoal disabled:opacity-50"
              @click="toggleKeyVisible"
            >
              {{ keyVisible ? "藏起来" : "显示" }}
            </button>
          </div>
          <input
            id="pKey"
            :value="shownKey"
            type="text"
            :placeholder="detail.has_key ? '已配一把' : '填你自己的模型 API Key'"
            class="paper-input w-full px-3 py-2 font-hand text-[13px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
            @input="apiKey = ($event.target as HTMLInputElement).value; storedKey = ''"
          />
          <span class="text-[10px] text-pencil-gray">
            {{
              keyVisible
                ? "这是你刚存的原样。改了就存，存完会重新藏起来。"
                : "Key 只进本机保管库。点「显示」能取出来看。"
            }}
          </span>
        </div>

        <!-- 模型清单 -->
        <div class="flex flex-col gap-1.5">
          <div class="flex items-center justify-between gap-2">
            <span class="text-[12px] text-ink-charcoal">模型清单</span>
            <button
              type="button"
              :disabled="busy"
              class="paper-btn-tag paper-shadow-sm px-2 py-0.5 text-[10px] text-ink-charcoal disabled:opacity-60"
              @click="fetchModels"
            >
              获取模型
            </button>
          </div>

          <input
            v-model="modelSearch"
            type="search"
            placeholder="搜模型"
            class="paper-input w-full px-3 py-2 font-hand text-[13px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
          />

          <ul class="flex max-h-56 flex-col gap-1 overflow-y-auto no-scrollbar">
            <li
              v-for="m in visibleModels"
              :key="m.id"
              class="flex items-center gap-2 bg-cream-card/90 px-2 py-1.5"
            >
              <button
                type="button"
                class="min-w-0 flex-1 truncate text-left text-[12px]"
                :class="m.enabled ? 'text-ink-charcoal' : 'text-pencil-gray line-through'"
                @click="toggleModel(m.id)"
              >
                {{ m.id }}
              </button>
              <button
                type="button"
                aria-label="删掉这个模型"
                class="shrink-0 px-1.5 text-[12px] text-red-800/70"
                @click="removeModel(m.id)"
              >
                ✕
              </button>
            </li>
            <li v-if="!visibleModels.length" class="px-2 py-1.5 text-[11px] text-pencil-gray">
              没有模型。要么点「获取模型」，要么手加一个。
            </li>
          </ul>

          <div class="flex items-center gap-2">
            <input
              v-model="newModel"
              type="text"
              placeholder="加一个模型名"
              class="paper-input min-w-0 flex-1 px-3 py-2 font-hand text-[13px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
              @keyup.enter="addModel"
            />
            <button
              type="button"
              class="torn-strip paper-shadow-sm shrink-0 bg-card-blue px-3 py-2 text-[11px] font-medium text-ink-charcoal"
              @click="addModel"
            >
              添加
            </button>
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-end gap-2">
          <span
            v-if="testResult"
            class="flex max-w-[220px] items-center gap-1 text-[11px]"
            :class="testResult.ok ? 'text-[#1F9D55]' : 'text-red-700'"
          >
            <span class="shrink-0 text-[12px] font-bold" aria-hidden="true">{{
              testResult.ok ? "✓" : "✕"
            }}</span>
            <span class="truncate">{{ testResult.text }}</span>
          </span>
          <button
            type="button"
            :disabled="busy"
            class="paper-btn-tag paper-shadow-sm px-3 py-1.5 text-[11px] text-ink-charcoal disabled:opacity-60"
            @click="testConnection"
          >
            测试连接
          </button>
          <button
            type="button"
            :disabled="busy"
            class="torn-strip paper-shadow-sm bg-card-coral px-4 py-1.5 text-[12px] font-medium text-neutral-950 disabled:opacity-60"
            @click="saveDetail"
          >
            保存
          </button>
        </div>
      </section>
    </template>
  </div>
</template>
