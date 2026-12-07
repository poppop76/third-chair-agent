<script setup lang="ts">
/**
 * 性格配置。
 *
 * ## 为什么要跟「陪伴官设定」分开
 *
 * 之前两件事挤在一页：
 *   - 陪伴官设定（它是谁、它的措辞、用户画像）
 *   - 性格配置（选哪一档性格、调行为参数）
 *
 * 挤在一起的后果是：用户改「语气」的时候，顺手把「几档性格」也翻了，
 * 而这两件事的心智模型完全不同——
 *   陪伴官设定 = **一段话**（可读可改）
 *   性格配置   = **几个开关**（选一档、调参数）
 *
 * 所以拆成两个二级页。
 *
 * ## 每一档都把原始设定摆出来
 *
 * 选之前得先看见它**原来是怎么写的**——
 * 不然「温柔体贴」和「元气活泼」在用户眼里只是两个词。
 */
import { computed, onMounted, ref } from "vue";
import { showToast } from "@/engine/toast";

import { EngineClient } from "@/engine/client";
import { engineConfig } from "@/engine/native";
import type { PersonaReply } from "@/engine/types";

const list = ref<PersonaReply[]>([]);
const current = ref<PersonaReply | null>(null);
const busy = ref(false);

const currentKey = computed(() => current.value?.key ?? "");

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
    const [cur, all] = await Promise.all([c.persona(), c.personaList()]);
    current.value = cur;
    list.value = all.personas ?? [];
  } catch (err) {
    showToast(`性格没取到：${(err as Error).message}`, "error");
  }
}

onMounted(load);

/** 切到某一档性格。 */
async function pick(p: PersonaReply) {
  if (p.key === currentKey.value) return;
  const c = await ensureClient();
  if (!c) return;
  busy.value = true;
  try {
    current.value = await c.setPersona(p.key);
    showToast(`换成「${p.name}」了`, "success");
  } catch (err) {
    showToast(`没换成：${(err as Error).message}`, "error");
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
        <h2 class="text-[14px] font-medium text-ink-charcoal">性格配置</h2>
        <span class="paper-shadow-sm bg-card-yellow px-2 py-0.5 text-[10px] text-ink-charcoal">
          换一档
        </span>
      </div>
      <p class="font-hand text-[12px] leading-snug text-pencil-gray">
        性格改的是<strong class="font-medium">它怎么说</strong>——语气、追问的多少、长度倾向、要不要 emoji。
        它<strong class="font-medium">不改</strong>它是谁，也不改事实和安全边界。
      </p>

      <ul class="flex flex-col gap-2">
        <li v-for="p in list" :key="p.key">
          <div
            class="paper-shadow-sm flex flex-col gap-1.5 bg-cream-card/90 p-2.5"
            :class="currentKey === p.key ? 'ring-2 ring-card-coral' : ''"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="flex min-w-0 items-center gap-1.5">
                <span class="truncate text-[13px] font-medium text-ink-charcoal">{{ p.name }}</span>
                <span
                  v-if="currentKey === p.key"
                  class="paper-shadow-sm shrink-0 bg-card-coral px-1.5 py-0.5 text-[9px] font-medium text-neutral-950"
                  >在用</span
                >
              </span>
              <button
                v-if="currentKey !== p.key"
                type="button"
                :disabled="busy"
                class="paper-btn-tag shrink-0 px-2 py-0.5 text-[10px] text-ink-charcoal disabled:opacity-60"
                @click="pick(p)"
              >
                用这档
              </button>
            </div>

            <span class="text-[11px] leading-snug text-pencil-gray">{{ p.desc }}</span>

            <div class="flex flex-wrap items-center gap-1.5">
              <span class="paper-shadow-sm bg-card-blue/60 px-1.5 py-0.5 text-[9px] text-ink-charcoal">
                最多 {{ p.max_sentences ?? "—" }} 句
              </span>
              <span class="paper-shadow-sm bg-card-blue/60 px-1.5 py-0.5 text-[9px] text-ink-charcoal">
                {{ p.ask_followup ? "可以追问" : "不追问" }}
              </span>
              <span class="paper-shadow-sm bg-card-blue/60 px-1.5 py-0.5 text-[9px] text-ink-charcoal">
                {{ p.emoji ? "可以用 emoji" : "不用 emoji" }}
              </span>
            </div>

            <details v-if="p.tone">
              <summary class="cursor-pointer text-[10px] text-ink-charcoal/70">
                看看它原来怎么写的
              </summary>
              <div
                class="mt-1 whitespace-pre-wrap rounded-sm bg-cream-card px-2.5 py-2 font-hand text-[11px] leading-relaxed text-ink-charcoal"
              >
                {{ p.tone }}
              </div>
            </details>
          </div>
        </li>
      </ul>
    </section>

    <section
      class="sticker-wobble torn-scrap-1 paper-shadow-sm flex flex-col gap-1.5 bg-card-blue p-3.5"
    >
      <span class="text-[13px] font-medium text-ink-charcoal">有一块不给改</span>
      <span class="font-hand text-[12px] leading-snug text-ink-charcoal">
        <strong class="font-medium">安全边界</strong>（不能嘲讽对方、不替对方表态那些）是产品底线，
        不给你看也不给你改——它不是提示词的一部分。
      </span>
    </section>
  </div>
</template>
