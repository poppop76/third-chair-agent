/**
 * 配对请求的实时监听。
 *
 * ## 为什么不是轮询
 *
 * 配对页自己有轮询（4 秒），但那只在**配对页打开时**有效。
 * 用户离开配对页去干别的，就收不到「有人来连你」了——
 * 而「对方收到提醒、点确认」是这个流程的核心。
 *
 * 所以这个监听器是**全局**的：App 活着就一直连着，
 * 收到就发**系统通知**（通知栏能看见，点进去就到配对页）。
 *
 * ## 为什么用 fetch + ReadableStream 而不是 EventSource
 *
 * EventSource **不能带自定义请求头**，只能把令牌塞进 URL——
 * 那会让令牌出现在代理日志、WebView 日志里。
 *
 * fetch + ReadableStream 是普通 HTTP，能带 `Authorization` 头 ✓
 *
 * ## 断了怎么办
 *
 * 退避重连（1s → 2s → 4s … 最多 30s）。
 * 断线期间漏掉的请求，配对页的轮询会补上（pending 是查库，不是增量）。
 */
import { accessToken, accountBaseUrl } from "./account";
import type { BindRequest } from "./binding";

/** 我发起的匹配，结果出来了。 */
export type BindResult = {
  id: string;
  /** redeemed = 还在等对方拍板；accepted = 对方同意了；declined = 对方拒绝了。 */
  state: string;
  decided_at?: string;
};

export type PairWatcherHandlers = {
  /** 有人来连我了。 */
  onRequest: (r: BindRequest) => void;
  /** 我发起的匹配有结果了（对方接受或拒绝）。 */
  onResult: (r: BindResult) => void;
  /** 连接出问题（不致命，会自动重连）。 */
  onError?: (e: Error) => void;
};

/**
 * 事件转发。
 *
 * watcher 是全局的（在 App.vue 里），但**配对页**要用这些事件：
 * - 「有人来连我」-> 立刻弹窗
 * - 「我发起的匹配有结果」-> 立刻改状态
 *
 * 配对页可能不在前台（用户切到别的屏了），所以事件要能送到它。
 *
 * 用一个极简的订阅表就够了——每件事只有一处订阅者。
 */
const resultHandlers = new Set<(r: BindResult) => void>();
const requestHandlers = new Set<(r: BindRequest) => void>();

/** 订阅「我发起的匹配的结果」。返回一个取消订阅的函数。 */
export function onBindResult(fn: (r: BindResult) => void): () => void {
  resultHandlers.add(fn);
  return () => {
    resultHandlers.delete(fn);
  };
}

/**
 * 订阅「有人来连我了」。返回一个取消订阅的函数。
 *
 * ## 为什么不靠配对页自己轮询
 *
 * 配对页有个 4 秒的轮询兜底，但**弹窗应该立刻出现**——
 * 对方正盯着屏幕等你反应，等 4 秒是能被感觉到的迟钝。
 * 推送已经到了，直接开弹窗；轮询只负责「推送漏了」的兜底。
 */
export function onBindRequest(fn: (r: BindRequest) => void): () => void {
  requestHandlers.add(fn);
  return () => {
    requestHandlers.delete(fn);
  };
}

type StreamEvent = { event: string; data: unknown };

/**
 * 连上账号域的 SSE 通道。
 *
 * 返回一个「停掉」的函数。
 */
export function startPairWatcher(handlers: PairWatcherHandlers): () => void {
  let stopped = false;
  let controller: AbortController | null = null;
  let retryMs = 1000;

  async function loop() {
    while (!stopped) {
      const base = accountBaseUrl();
      const token = accessToken();
      if (!base || !token) {
        // 还没登录或者没配服务器——等一会儿再试。
        await sleep(retryMs);
        retryMs = Math.min(retryMs * 2, 30_000);
        continue;
      }
      controller = new AbortController();
      try {
        const res = await fetch(`${base}/v1/bind/stream`, {
          headers: {
            authorization: `Bearer ${token}`,
            accept: "text/event-stream",
          },
          signal: controller.signal,
        });
        if (!res.ok || !res.body) {
          throw new Error(`SSE 连接失败：HTTP ${res.status}`);
        }
        retryMs = 1000;
        for await (const ev of readEvents(res.body)) {
          if (ev.event === "bind_request" && ev.data) {
            const r = ev.data as BindRequest;
            handlers.onRequest(r);
            // 也转发给配对页——**它已经在屏幕上时，弹窗要立刻弹**，
            // 不能等它自己那 4 秒的轮询。
            for (const fn of requestHandlers) {
              try {
                fn(r);
              } catch {
                /* 一个订阅者出错不影响别人。 */
              }
            }
          } else if (ev.event === "bind_result" && ev.data) {
            const r = ev.data as BindResult;
            handlers.onResult(r);
            // 也转发给配对页——它可能不在前台，但要把结果显示出来。
            for (const fn of resultHandlers) {
              try {
                fn(r);
              } catch {
                /* 一个订阅者出错不影响别人。 */
              }
            }
          }
        }
        // 流正常结束 = 服务器关了连接。重来。
      } catch (err) {
        if (stopped) return;
        handlers.onError?.(err as Error);
      }
      if (stopped) return;
      await sleep(retryMs);
      retryMs = Math.min(retryMs * 2, 30_000);
    }
  }

  void loop();

  return () => {
    stopped = true;
    try {
      controller?.abort();
    } catch {
      /* 已经断了。 */
    }
  };
}

function sleep(ms: number): Promise<void> {
  return new Promise((r) => setTimeout(r, ms));
}

/**
 * 从 SSE 流里读出事件。
 *
 * SSE 的格式很简单：`event: 名字` 一行、`data: 内容` 一行、空行分隔一条事件。
 * 注释行（以 `:` 开头）当心跳，忽略。
 */
async function* readEvents(
  body: ReadableStream<Uint8Array>,
): AsyncGenerator<StreamEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  let event = "";
  let data = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });

      let idx: number;
      while ((idx = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, idx).replace(/\r$/, "");
        buf = buf.slice(idx + 1);

        if (line === "") {
          // 空行 = 一条事件结束
          if (data) {
            let parsed: unknown = null;
            try {
              parsed = JSON.parse(data);
            } catch {
              /* 不是 JSON，丢掉。 */
            }
            if (parsed !== null) yield { event: event || "message", data: parsed };
          }
          event = "";
          data = "";
          continue;
        }
        if (line.startsWith(":")) continue; // 心跳
        if (line.startsWith("event:")) {
          event = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          data += line.slice(5).trim();
        }
      }
    }
  } finally {
    try {
      reader.releaseLock();
    } catch {
      /* 忽略。 */
    }
  }
}
