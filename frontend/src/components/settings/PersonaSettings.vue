<script setup lang="ts">
/**
 * 陪伴官设定。
 *
 * ## 这一页要摆出什么
 *
 * 用户问的是：「原系统里没有对 AI 形象和性格的设定吗？我要直接看到，然后能改。」
 *
 * 所以这里**原样端出系统��的三层**：
 *
 *   1. **形象**（它是谁）—— 可改。这本来就是用户的东西：
 *      「我的第三把椅子是谁」该由用户说了算。
 *   2. **性格**（它怎么说话）—— 可改。
 *   3. **我的性格**（它怎么理解用户）—— 可改。AI 归纳，用户能纠。
 *
 * 另外把**行为规范**也显示出来，但**只读**：
 * 它写的是怎么处理危机、记忆的边界、输出格式——
 * 改坏了不是「AI 说话怪一点」，是功能坏了。
 * 摆出来是为了说清楚「为什么这个不能改」。
 *
 * ## 为什么之前只有一个空输入框
 *
 * 面对一个空输入框，用户只能凭感觉写——看不见系统原来怎么写的，
 * 改完也不知道自己改的是哪一段。
 */
import { onMounted, ref } from "vue";
import { showToast } from "@/engine/toast";

import { EngineClient } from "@/engine/client";
import { engineConfig } from "@/engine/native";
import type { PromptsView } from "@/engine/types";

const prompts = ref<PromptsView | null>(null);
/** 形象（可改）。 */
const image = ref("");
/** 性格的措辞（可改）。 */
const tone = ref("");
/** 我的性格（可改）。 */
const profile = ref("");
const saving = ref(false);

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
    const [p, persona] = await Promise.all([c.prompts(), c.persona()]);
    prompts.value = p;
    image.value = p.image ?? "";
    tone.value = persona.tone ?? "";
    profile.value = persona.profile ?? "";
  } catch (err) {
    showToast(`设定没取到：${(err as Error).message}`, "error");
  }
}

onMounted(load);

/** 存。形象 + 性格 + 画像，三个一起存。 */
async function save() {
  const c = await ensureClient();
  if (!c) return;
  saving.value = true;
  try {
    // 形象：走 /v1/prompts（当场生效）。
    const p = await c.setPromptsImage(image.value.trim());
    prompts.value = p;
    // 性格 + 画像：走 /v1/persona/prompt。
    await c.setPersonaPrompt(tone.value.trim(), profile.value.trim());
    showToast("存好了，它现在就是这样了", "success");
  } catch (err) {
    showToast(`没存上：${(err as Error).message}`, "error");
  } finally {
    saving.value = false;
  }
}

/** 形象恢复成系统原文。 */
function restoreImage() {
  image.value = prompts.value?.image_default ?? "";
  showToast("恢复好了，存一下才生效", "info");
}

/** 性格恢复成预设原文。 */
function restoreTone() {
  tone.value = prompts.value?.persona_default_tone ?? "";
  showToast("恢复好了，存一下才生效", "info");
}
</script>

<template>
  <div class="flex flex-col gap-3.5">
    <!-- 形象：它是谁 -->
    <section
      class="sticker-wobble torn-scrap-2 paper-shadow-md relative flex flex-col gap-2.5 bg-cream-card p-3.5"
    >
      <span class="washi-tape absolute -top-1.5 right-6 z-20 h-3 w-8 rotate-12" aria-hidden="true" />
      <div class="flex items-center justify-between gap-2">
        <h2 class="text-[14px] font-medium text-ink-charcoal">它的形象</h2>
        <span
          class="paper-shadow-sm px-2 py-0.5 text-[10px] text-ink-charcoal"
          :class="prompts?.image_edited ? 'bg-card-coral text-neutral-950' : 'bg-card-yellow'"
        >
          {{ prompts?.image_edited ? "你改过" : "系统原文" }}
        </span>
      </div>
      <p class="font-hand text-[12px] leading-snug text-pencil-gray">
        「我的第三把椅子是谁」——这是你的东西，随便改。
        下面就是系统原来写的那一段，<strong class="font-medium">在它上面直接改</strong>就行。
      </p>

      <textarea
        v-model="image"
        rows="12"
        class="paper-input w-full resize-y px-3 py-2 font-hand text-[12px] leading-relaxed text-ink-charcoal focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
        aria-label="它的形象"
      />

      <details v-if="prompts?.image_default">
        <summary class="cursor-pointer text-[11px] text-ink-charcoal/70">
          对照一下系统原文
        </summary>
        <div
          class="mt-1 max-h-48 overflow-y-auto whitespace-pre-wrap rounded-sm bg-card-blue/40 px-2.5 py-2 font-hand text-[11px] leading-relaxed text-ink-charcoal no-scrollbar"
        >
          {{ prompts.image_default }}
        </div>
      </details>

      <div class="flex items-center justify-end gap-2">
        <button
          type="button"
          class="paper-btn-tag paper-shadow-sm px-3 py-1.5 text-[11px] text-ink-charcoal"
          @click="restoreImage"
        >
          恢复系统原文
        </button>
      </div>
    </section>

    <!-- 性格：它怎么说话 -->
    <section
      class="sticker-wobble torn-scrap-1 paper-shadow-md flex flex-col gap-2.5 bg-card-blue p-3.5"
    >
      <div class="flex items-center justify-between gap-2">
        <h2 class="text-[14px] font-medium text-ink-charcoal">它的性格</h2>
        <span class="paper-shadow-sm bg-cream-card px-2 py-0.5 text-[10px] text-ink-charcoal">
          怎么说
        </span>
      </div>
      <p class="font-hand text-[12px] leading-snug text-pencil-gray">
        性格改的是<strong class="font-medium">语气</strong>——它怎么跟你讲话。想换一整档性格
        （冷酷 / 温柔体贴 / 元气活泼），去「性格配置」。
      </p>

      <textarea
        v-model="tone"
        rows="6"
        placeholder="留空就是用预设那套"
        class="paper-input w-full resize-y px-3 py-2 font-hand text-[12px] leading-relaxed text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
        aria-label="它的性格"
      />

      <details v-if="prompts?.persona_default_tone">
        <summary class="cursor-pointer text-[11px] text-ink-charcoal/70">
          对照一下预设原文
        </summary>
        <div
          class="mt-1 max-h-40 overflow-y-auto whitespace-pre-wrap rounded-sm bg-cream-card/80 px-2.5 py-2 font-hand text-[11px] leading-relaxed text-ink-charcoal no-scrollbar"
        >
          {{ prompts.persona_default_tone }}
        </div>
      </details>

      <div class="flex items-center justify-end gap-2">
        <button
          type="button"
          class="paper-btn-tag paper-shadow-sm px-3 py-1.5 text-[11px] text-ink-charcoal"
          @click="restoreTone"
        >
          恢复预设原文
        </button>
      </div>
    </section>

    <!-- 我的性格：它怎么理解我 -->
    <section
      class="sticker-wobble torn-scrap-2 paper-shadow-sm flex flex-col gap-2.5 bg-cream-card p-3.5"
    >
      <h2 class="text-[14px] font-medium text-ink-charcoal">我的性格</h2>
      <p class="font-hand text-[12px] leading-snug text-pencil-gray">
        这是它<strong class="font-medium">归纳出来的</strong>对你的印象。归纳是 AI 的活，
        改是你的活——看着不对就直接改。
      </p>
      <textarea
        v-model="profile"
        rows="4"
        placeholder="比如「习惯先说感受再说事」"
        class="paper-input w-full resize-y px-3 py-2 font-hand text-[13px] leading-relaxed text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
        aria-label="我的性格"
      />
    </section>

    <!-- 行为规范：只读 -->
    <section
      class="sticker-wobble torn-scrap-1 paper-shadow-sm flex flex-col gap-2 bg-card-yellow/70 p-3.5"
    >
      <div class="flex items-center justify-between gap-2">
        <h2 class="text-[13px] font-medium text-ink-charcoal">行为规范</h2>
        <span class="paper-shadow-sm bg-cream-card px-2 py-0.5 text-[10px] text-ink-charcoal">
          只读
        </span>
      </div>
      <p class="font-hand text-[12px] leading-snug text-ink-charcoal">
        这一段管的是<strong class="font-medium">怎么处理</strong>：怎么判断她要不要停、记忆的边界、
        输出的格式。改坏了不是「AI 说话怪一点」，是功能坏了
        （比如她说不想说了，AI 没听）。所以摆出来给你看，但不给改。
      </p>
      <details>
        <summary class="cursor-pointer text-[11px] text-ink-charcoal/70">
          展开看全文
        </summary>
        <div
          class="mt-1 max-h-64 overflow-y-auto whitespace-pre-wrap rounded-sm bg-cream-card/85 px-2.5 py-2 font-hand text-[11px] leading-relaxed text-ink-charcoal no-scrollbar"
        >
          {{ prompts?.rules ?? "" }}
        </div>
      </details>
    </section>

    <div class="flex items-center justify-end gap-2">
      <button
        type="button"
        :disabled="saving"
        class="torn-strip paper-shadow-md bg-card-coral px-5 py-2 text-[13px] font-medium text-neutral-950 disabled:opacity-60"
        @click="save"
      >
        {{ saving ? "存着…" : "存下" }}
      </button>
    </div>
  </div>
</template>
