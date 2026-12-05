<script setup lang="ts">
/**
 * 完整调用链。
 *
 * 每一条 AI 回复下面都有「查看完整调用链」，点开是这个面板：
 *
 *   - 每一轮：干了什么（purpose）、用的模型、耗时、状态
 *   - **推理思维链**：模型的自言自语（设备域给全量）
 *   - 每一轮的输出
 *   - 用到的工具
 *   - token：上行 / 下行 / 命中缓存
 *   - 汇总：上下文 token、调用次数、总 token、总费用
 *
 * 费用算不出来时显示「未配置价格」，不显示一个假的 $0.00。
 */
import { computed } from "vue";

import type { TraceReply, TraceRound } from "@/engine/types";

const props = defineProps<{
  trace: TraceReply | null;
  open: boolean;
}>();

const emit = defineEmits<{ (e: "close"): void }>();

const statusLabel: Record<string, string> = {
  ok: "正常",
  degraded: "降级",
  error: "出错",
};

const statusTone: Record<string, string> = {
  ok: "bg-card-blue text-ink-charcoal",
  degraded: "bg-card-yellow text-ink-charcoal",
  error: "bg-card-rose text-neutral-950",
};

function num(n?: number): string {
  return typeof n === "number" ? n.toLocaleString("zh-CN") : "—";
}

function money(n?: number, priced?: boolean): string {
  if (!priced) return "未配置价格";
  if (typeof n !== "number") return "—";
  return `$${n.toFixed(4)}`;
}

function roundTitle(r: TraceRound): string {
  return r.usage?.purpose ?? `第 ${r.index} 轮`;
}

const totals = computed(() => props.trace?.totals ?? null);
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open && trace"
      class="fixed inset-0 z-50 flex flex-col justify-end"
      role="dialog"
      aria-modal="true"
    >
      <button
        type="button"
        class="absolute inset-0 bg-neutral-950/25"
        aria-label="关闭调用链"
        @click="emit('close')"
      />

      <section
        class="kraft-workbench paper-shadow-curl relative flex max-h-[86dvh] w-full flex-col overflow-hidden rounded-t-[18px_26px_14px_22px]"
      >
        <header
          class="relative z-10 flex items-center justify-between gap-2 border-b border-ink-charcoal/10 px-4 pb-2 pt-3"
        >
          <div class="flex flex-col gap-0.5">
            <span class="text-[13px] font-medium text-ink-charcoal">完整调用链</span>
            <span class="font-hand text-[11px] text-pencil-gray tabular-nums">
              {{ trace.trace_id }}
            </span>
          </div>
          <button
            type="button"
            class="paper-btn-tag paper-shadow-sm bg-cream-card px-2.5 py-1 text-[11px] text-ink-charcoal"
            @click="emit('close')"
          >
            收起
          </button>
        </header>

        <div class="relative z-10 flex-1 overflow-y-auto px-4 pb-4 pt-3 no-scrollbar">
          <!-- 上下文概览 -->
          <div class="torn-scrap-1 paper-shadow-sm mb-3 flex flex-col gap-1 bg-cream-card p-3">
            <span class="text-[10px] text-pencil-gray">这一轮的上下文</span>
            <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-ink-charcoal">
              <span>上下文 <b class="tabular-nums">{{ num(trace.context?.tokens) }}</b> tokens</span>
              <span>轮次 <b class="tabular-nums">{{ num(trace.context?.turns) }}</b></span>
              <span>调用 <b class="tabular-nums">{{ num(totals?.calls) }}</b> 次</span>
            </div>
            <p v-if="trace.message" class="pt-0.5 text-[12px] leading-relaxed text-pencil-gray">
              「{{ trace.message }}」
            </p>
          </div>

          <!-- 每一轮 -->
          <ol class="flex flex-col gap-2.5">
            <li
              v-for="r in trace.rounds"
              :key="r.index"
              class="torn-scrap-2 paper-shadow-sm bg-cream-card p-3"
            >
              <div class="mb-1.5 flex flex-wrap items-center gap-x-2 gap-y-1">
                <span class="text-[11px] font-medium text-ink-charcoal">{{ roundTitle(r) }}</span>
                <span
                  v-if="r.status"
                  class="paper-shadow-sm px-1.5 py-0.5 text-[9px]"
                  :class="statusTone[r.status] ?? 'bg-cream-card'"
                >
                  {{ statusLabel[r.status] ?? r.status }}
                </span>
                <span v-if="r.duration_ms != null" class="text-[10px] text-pencil-gray tabular-nums">
                  {{ r.duration_ms }} ms
                </span>
              </div>

              <div v-if="r.usage?.model" class="mb-1.5 text-[10px] text-pencil-gray">
                模型 {{ r.usage.model }}
              </div>

              <!-- 推理思维链 -->
              <div v-if="r.thinking" class="mb-2 flex flex-col gap-1">
                <span class="text-[10px] text-pencil-gray">推理思维链</span>
                <pre
                  class="whitespace-pre-wrap break-words border-l-2 border-card-pink pl-2 font-hand text-[13px] leading-relaxed text-ink-charcoal"
                >{{ r.thinking }}</pre>
              </div>

              <!-- 输出 -->
              <div v-if="r.output" class="mb-2 flex flex-col gap-1">
                <span class="text-[10px] text-pencil-gray">这一轮的输出</span>
                <p class="text-[12px] leading-relaxed text-ink-charcoal">{{ r.output }}</p>
              </div>

              <!-- 工具 -->
              <div v-if="r.tools?.length" class="mb-2 flex flex-wrap items-center gap-1">
                <span class="text-[10px] text-pencil-gray">工具</span>
                <span
                  v-for="t in r.tools"
                  :key="t"
                  class="paper-shadow-sm bg-card-blue px-1.5 py-0.5 text-[10px] text-ink-charcoal"
                >
                  {{ t }}
                </span>
              </div>

              <!-- token -->
              <div v-if="r.usage" class="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[10px] text-pencil-gray tabular-nums">
                <span>上行 {{ num(r.usage.prompt_tokens) }}</span>
                <span>下行 {{ num(r.usage.completion_tokens) }}</span>
                <span>缓存 {{ num(r.usage.cache_hit_tokens) }}</span>
                <span>{{ money(r.usage.cost_usd, totals?.priced) }}</span>
              </div>
            </li>
          </ol>

          <!-- 汇总 -->
          <div class="torn-scrap-1 paper-shadow-md mt-3 flex flex-col gap-1 bg-card-yellow p-3">
            <span class="text-[10px] text-pencil-gray">合计</span>
            <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-ink-charcoal tabular-nums">
              <span>上行 <b>{{ num(totals?.prompt_tokens) }}</b></span>
              <span>下行 <b>{{ num(totals?.completion_tokens) }}</b></span>
              <span>缓存 <b>{{ num(totals?.cache_hit_tokens) }}</b></span>
              <span>费用 <b>{{ money(totals?.cost_usd, totals?.priced) }}</b></span>
            </div>
          </div>
        </div>
      </section>
    </div>
  </Teleport>
</template>
