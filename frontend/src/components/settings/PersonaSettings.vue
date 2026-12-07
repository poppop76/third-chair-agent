<script setup lang="ts">
/**
 * 陪伴官设定。
 *
 * ## 这一页回答什么
 *
 * 「它是怎么被设定出来的」——**把系统原来的设定摆出来**，
 * 让用户看得见、改得动。
 *
 * 之前这里只有一个空输入框，用户面对它只能凭感觉写。
 * 现在上面是**只读的系统原设定**（当前性格的原始措辞），
 * 下面是**用户能改的两处**：
 *
 *   1. 自定义措辞 —— 它**怎么说**
 *   2. 我的性格 —— 它**怎么理解用户**（AI 归纳的，用户可以改）
 *
 * ## 为什么「我的性格」跟措辞分开
 *
 * 两个东西优先级不一样：
 *   措辞  是**指令**（性格块）
 *   画像  是**参考**（画像块，写明「跟上面冲突时以上面为准」）
 *
 * 混在一段文字里，模型就分不清哪个优先了。
 *
 * ## 有一块不给看
 *
 * **安全边界（guard）不在这里**——那是产品底线，不是提示词。
 * 能改的只有措辞和画像。
 */
import { onMounted, ref } from "vue";
import { showToast } from "@/engine/toast";

import { EngineClient } from "@/engine/client";
import { engineConfig } from "@/engine/native";
import type { PersonaReply } from "@/engine/types";

const persona = ref<PersonaReply | null>(null);
/** 用户改过的措辞。 */
const tone = ref("");
/** 用户改过的「我的性格」。 */
const profile = ref("");
const saving = ref(false);
/** 原来的设定（用来做「恢复默认」）。 */
const original = ref<{ tone: string; profile: string }>({ tone: "", profile: "" });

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
    const p = await c.persona();
    persona.value = p;
    tone.value = p.tone ?? "";
    profile.value = p.profile ?? "";
    original.value = { tone: p.default_tone ?? "", profile: p.profile ?? "" };
  } catch (err) {
    showToast(`设定没取到：${(err as Error).message}`, "error");
  }
}

onMounted(load);

/** 存。 */
async function save() {
  const c = await ensureClient();
  if (!c) return;
  saving.value = true;
  try {
    const p = await c.setPersonaPrompt(tone.value.trim(), profile.value.trim());
    persona.value = p;
    tone.value = p.tone ?? tone.value;
    profile.value = p.profile ?? profile.value;
    showToast("存好了", "success");
  } catch (err) {
    showToast(`没存上：${(err as Error).message}`, "error");
  } finally {
    saving.value = false;
  }
}

/** 恢复默认：措辞回到预设自带的，画像清掉。 */
function restoreDefault() {
  tone.value = original.value.tone;
  profile.value = "";
  showToast("恢复好了，存一下才生效", "info");
}
</script>

<template>
  <div class="flex flex-col gap-3.5">
    <!-- 系统原来的设定（只读） -->
    <section
      class="sticker-wobble torn-scrap-2 paper-shadow-md relative flex flex-col gap-2.5 bg-card-blue p-3.5"
    >
      <span class="washi-tape absolute -top-1.5 right-6 z-20 h-3 w-8 rotate-12" aria-hidden="true" />
      <div class="flex items-center justify-between gap-2">
        <h2 class="text-[14px] font-medium text-ink-charcoal">系统原来的设定</h2>
        <span class="paper-shadow-sm bg-cream-card px-2 py-0.5 text-[10px] text-ink-charcoal">
          {{ persona?.name ?? "默认" }}
        </span>
      </div>
      <p class="font-hand text-[12px] leading-snug text-pencil-gray">
        {{ persona?.desc ?? "有记忆、有立场、会做动作的在场者；不是咨询师" }}
      </p>

      <div class="flex flex-col gap-1">
        <span class="text-[12px] text-ink-charcoal">原来的措辞</span>
        <div
          class="paper-shadow-sm max-h-52 overflow-y-auto whitespace-pre-wrap bg-cream-card/90 px-3 py-2 font-hand text-[12px] leading-relaxed text-ink-charcoal no-scrollbar"
        >
          {{
            persona?.default_tone
              ? persona.default_tone
              : "（这一档没有额外的措辞——它就是产品本来的样子。）"
          }}
        </div>
        <span class="text-[10px] leading-snug text-pencil-gray">
          这段是系统写的。下面改的是它的副本，不会动到这一段。
        </span>
      </div>

      <div class="flex flex-wrap items-center gap-2 border-t border-dashed border-ink-charcoal/15 pt-2 text-[10px] text-pencil-gray">
        <span v-if="persona">回复最多 {{ persona.max_sentences ?? "—"}} 句</span>
        <span v-if="persona">{{ persona.ask_followup ? "可以追问" : "不追问" }}</span>
        <span v-if="persona">{{ persona.emoji ? "可以用 emoji" : "不用 emoji" }}</span>
      </div>
      <span class="text-[10px] leading-snug text-pencil-gray">
        想调这几项？去「性格配置」。
      </span>
    </section>

    <!-- 用户能改的两处 -->
    <section
      class="sticker-wobble torn-scrap-1 paper-shadow-md flex flex-col gap-2.5 bg-cream-card p-3.5"
    >
      <div class="flex items-center justify-between gap-2">
        <h2 class="text-[14px] font-medium text-ink-charcoal">你能改的部分</h2>
        <span class="paper-shadow-sm bg-card-pink px-2 py-0.5 text-[10px] text-ink-charcoal">
          改语气、改画像
        </span>
      </div>

      <div class="flex flex-col gap-1">
        <label for="paTone" class="text-[12px] text-ink-charcoal">自定义措辞</label>
        <textarea
          id="paTone"
          v-model="tone"
          rows="4"
          placeholder="想让它用什么语气跟你说话"
          class="paper-input w-full resize-none px-3 py-2 font-hand text-[13px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
        />
        <span class="text-[10px] leading-snug text-pencil-gray">
          这一段决定它<strong class="font-medium">怎么说</strong>。留空就是用系统原来那套。
        </span>
      </div>

      <div class="flex flex-col gap-1">
        <label for="paProfile" class="text-[12px] text-ink-charcoal">我的性格</label>
        <textarea
          id="paProfile"
          v-model="profile"
          rows="3"
          placeholder="它归纳出来的对你的印象，比如「习惯先说感受再说事」"
          class="paper-input w-full resize-none px-3 py-2 font-hand text-[13px] text-ink-charcoal placeholder:text-pencil-gray/75 focus:outline-none focus-visible:ring-2 focus-visible:ring-ink-charcoal"
        />
        <span class="text-[10px] leading-snug text-pencil-gray">
          归纳是 AI 的活，<strong class="font-medium">改是你的活</strong>。它看着不对，你直接改。
        </span>
      </div>

      <div class="flex items-center justify-end gap-2">
        <button
          type="button"
          class="paper-btn-tag paper-shadow-sm px-3 py-1.5 text-[11px] text-ink-charcoal"
          @click="restoreDefault"
        >
          恢复默认
        </button>
        <button
          type="button"
          :disabled="saving"
          class="torn-strip paper-shadow-sm bg-card-coral px-4 py-1.5 text-[12px] font-medium text-neutral-950 disabled:opacity-60"
          @click="save"
        >
          {{ saving ? "存着…" : "存下" }}
        </button>
      </div>
    </section>
  </div>
</template>
