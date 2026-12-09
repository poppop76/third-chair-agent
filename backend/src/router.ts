// -*- coding: utf-8 -*-
// 契约端点。
//
// 这一层只做三件事，**一件业务都不做**：
//   1. 校验请求（按 schema）
//   2. 转成 worker 调用
//   3. 校验响应（按 schema）再交出去
//
// 为什么出参也要校验：
//     跨语言边界上，**沉默的失败比报错的失败更糟**。
//     Python 侧改了字段名，TS 侧如果照单全收，
//     宿主就会拿到一个 undefined 的字段然后显示空白——
//     而这一切没有任何一处报错。
//     校验响应等于给这条边界装了一道报警器。

import type { IncomingMessage, ServerResponse } from "node:http";
import type { Config } from "./config.ts";
import type { Logger } from "./log.ts";
import type { Supervisor } from "./worker/supervisor.ts";
import { WorkerError, WorkerCrashed } from "./worker/client.ts";
import { WorkerUnavailable } from "./worker/supervisor.ts";
import { extractToken, checkToken } from "./auth.ts";
import { resolveTraceId } from "./trace.ts";
import {
  endpointSpecs,
  loadSchema,
  type EndpointSpec,
  type JsonSchema,
} from "../../shared/contract/schema.ts";
import {
  validate,
  formatErrors,
  normalizeBody,
} from "../../shared/contract/validate.ts";
import {
  authError,
  fromWorker,
  validationError,
  type ContractError,
} from "./contract/errors.ts";
import type {
  ChatReply,
  ChatRequest,
  ConfirmReply,
  ConfirmRequest,
  DiaryReply,
  HealthReply,
  TranslateReply,
  TranslateRequest,
} from "./contract/types.ts";

const MAX_BODY_BYTES = 8 * 1024 * 1024;

export interface RouterDeps {
  config: Config;
  logger: Logger;
  supervisor: Supervisor;
}

interface RequestContext {
  traceId: string;
}

export class Router {
  #deps: RouterDeps;
  #specs: Map<string, EndpointSpec>;
  /** 契约本体。校验入参出参都要拿它解 $ref。 */
  #schema: JsonSchema;

  constructor(deps: RouterDeps) {
    this.#deps = deps;
    this.#schema = loadSchema(deps.config.contractPath);
    this.#specs = new Map();
    for (const spec of endpointSpecs(this.#schema)) {
      this.#specs.set(`${spec.method} ${spec.path}`, spec);
    }
  }

  /** 契约里声明的端点。用来做「版本握手」与自检。 */
  get endpoints(): EndpointSpec[] {
    return [...this.#specs.values()];
  }

  async handle(
    req: IncomingMessage,
    res: ServerResponse,
  ): Promise<void> {
    const started = Date.now();
    const url = new URL(req.url ?? "/", "http://127.0.0.1");
    const key = `${req.method ?? "GET"} ${url.pathname}`;

    // 令牌。放在最前面——未鉴权的请求连契约校验都不该做。
    if (!checkToken(this.#deps.config.token, extractToken(req.headers.authorization))) {
      this.#fail(res, 401, authError(), resolveTraceId(undefined), "unauthorized");
      return;
    }

    // 精确匹配优先；不行就按路径参数模式匹配
    // （/v1/trace/{trace_id} 这种）。
    const matched = this.#matchSpec(req.method ?? "GET", url.pathname);
    const spec = matched?.spec;
    const pathParams = matched?.params ?? {};
    if (!spec) {
      this.#fail(
        res,
        404,
        validationError(`没有这个端点：${key}`),
        resolveTraceId(undefined),
        "not_found",
      );
      return;
    }

    let body: unknown = {};
    let traceId = resolveTraceId(undefined);
    try {
      if (spec.request) {
        // body 缺失 + 契约要求的是空对象 -> 当成空对象（见 normalizeBody 的说明）
        body = normalizeBody(spec.request, (await readJsonBody(req)) as never);
        const errs = validate(spec.request, body as never, this.#schema, "$");
        if (errs.length > 0) {
          this.#fail(
            res,
            400,
            validationError(formatErrors(errs)),
            traceId,
            "bad_request",
          );
          return;
        }
        const maybeTrace = (body as Record<string, unknown> | null)?.["trace_id"];
        traceId = resolveTraceId(maybeTrace);
      }
    } catch (err) {
      const e = err as Error;
      if (e.message === "body-too-large") {
        this.#fail(res, 413, validationError("请求体太大"), traceId, "too_large");
        return;
      }
      this.#fail(
        res,
        400,
        validationError("请求体不是合法 JSON"),
        traceId,
        "bad_json",
      );
      return;
    }

    const ctx: RequestContext = { traceId };

    // 派发要按 **spec 的模板**（"GET /v1/trace/{trace_id}"），
    // 不能按原始路径（"/v1/trace/t_abc123"）——
    // 两者对不上，匹配到了 spec 也会掉进 default 报 404。
    const routeKey = `${spec.method} ${spec.path}`;
    try {
      switch (routeKey) {
        case "GET /v1/health":
          await this.#health(res, ctx);
          return;
        case "POST /v1/chat":
          await this.#chat(res, ctx, body as ChatRequest);
          return;
        case "POST /v1/chat/stream":
          await this.#chatStream(res, ctx, body as ChatRequest);
          return;
        case "POST /v1/confirm":
          await this.#confirm(res, ctx, body as ConfirmRequest);
          return;
        case "GET /v1/memory/diary":
          await this.#diary(res, ctx, url);
          return;
        case "GET /v1/memory/list":
          await this.#list(res, ctx, url);
          return;
        case "POST /v1/translate":
          await this.#translate(res, ctx, body as TranslateRequest);
          return;
        case "GET /v1/trace/{trace_id}":
          await this.#trace(res, ctx, pathParams["trace_id"] ?? "");
          return;
        case "POST /v1/memory/search":
          await this.#call(res, ctx, routeKey, "memory.search", {
            query: (body as { query?: string }).query ?? "",
            layers: (body as { layers?: string[] }).layers,
            top_k: (body as { top_k?: number }).top_k,
            user: (body as { user?: string }).user,
            mode: (body as { mode?: string }).mode,
          });
          return;
        case "DELETE /v1/memory/{content_hash}":
          await this.#call(res, ctx, routeKey, "memory.forget", {
            content_hash: pathParams["content_hash"] ?? "",
          });
          return;
        case "GET /v1/memory/impressions":
          await this.#call(res, ctx, routeKey, "memory.impressions", {
            user: url.searchParams.get("user") ?? undefined,
            status: url.searchParams.get("status") ?? undefined,
          });
          return;
        case "GET /v1/memory/episodes":
          await this.#call(res, ctx, routeKey, "memory.episodes", {
            user: url.searchParams.get("user") ?? undefined,
            query: url.searchParams.get("query") ?? "",
          });
          return;
        case "GET /v1/model-config":
          // 状态。**永远不返回 Key**——引擎那边就不回显。
          await this.#call(res, ctx, routeKey, "model_config.get", {});
          return;
        case "PUT /v1/model-config":
          // 用户填自己的 Key。填完当场生效，不用重启。
          await this.#call(res, ctx, routeKey, "model_config.set", {
            base_url: (body as { base_url?: string }).base_url ?? "",
            model: (body as { model?: string }).model ?? "",
            api_key: (body as { api_key?: string }).api_key ?? "",
          });
          return;
        case "GET /v1/prompts":
          // 系统原来的设定：形象（可改）+ 行为规范（只读）+ 性格措辞。
          await this.#call(res, ctx, routeKey, "prompts.get", {});
          return;
        case "PUT /v1/prompts":
          await this.#call(res, ctx, routeKey, "prompts.set", {
            image: (body as { image?: string }).image ?? "",
            user: (body as { user?: string }).user,
          });
          return;
        case "GET /v1/persona/list":
          // 全部可选性格，带各自的原始设定。
          await this.#call(res, ctx, routeKey, "persona.list", {});
          return;
        case "GET /v1/persona":
          await this.#call(res, ctx, routeKey, "persona.get", {});
          return;
        case "PUT /v1/persona":
          await this.#call(res, ctx, routeKey, "persona.set", {
            key: (body as { key?: string }).key ?? "",
            user: (body as { user?: string }).user,
          });
          return;
        case "GET /v1/usage":
          await this.#call(res, ctx, routeKey, "usage", {});
          return;
        case "GET /v1/progress":
          await this.#call(res, ctx, routeKey, "progress", {});
          return;
        case "GET /v1/observation":
          await this.#call(res, ctx, routeKey, "observation", {
            user: url.searchParams.get("user") ?? undefined,
          });
          return;
        case "GET /v1/cards":
          await this.#call(res, ctx, routeKey, "cards.get", {});
          return;
        case "POST /v1/observation/points":
          await this.#call(res, ctx, routeKey, "observation.points", {
            points: (body as { points?: unknown }).points,
            flush: (body as { flush?: boolean }).flush,
          });
          return;
        case "POST /v1/observation/routes":
          await this.#call(res, ctx, routeKey, "observation.routes", {
            segments: (body as { segments?: unknown }).segments,
          });
          return;
        case "GET /v1/history":
          // 对话历史（一直保留的那份）。给了 query 就是在历史里搜。
          await this.#call(res, ctx, routeKey, "history.get", {
            session_id: url.searchParams.get("session_id") ?? "",
            limit: url.searchParams.get("limit") ?? "",
            query: url.searchParams.get("query") ?? "",
            mode: url.searchParams.get("mode") ?? "",
          });
          return;
        case "GET /v1/sessions":
          await this.#call(res, ctx, routeKey, "sessions.get", {});
          return;
        case "GET /v1/map-provider":
          await this.#call(res, ctx, routeKey, "map_provider.get", {});
          return;
        case "PUT /v1/map-provider":
          await this.#call(res, ctx, routeKey, "map_provider.set", {
            selected: (body as { selected?: string }).selected,
            available: (body as { available?: string[] }).available,
            route_provider: (body as { route_provider?: string }).route_provider,
          });
          return;
        case "GET /v1/observation/track":
          // 某一天的原始轨迹。**原始坐标只在本机**——这个端点只被本机 App 调用。
          await this.#call(res, ctx, routeKey, "observation.track", {
            user: url.searchParams.get("user") ?? undefined,
            date: url.searchParams.get("date") ?? "",
          });
          return;
        case "GET /v1/map-keys":
          // 本机 App 用的地图 key。**只有这一条回显 key**——
          // JS API 的 key 本来就要拼在脚本 URL 上。
          await this.#call(res, ctx, routeKey, "map_keys.get", {});
          return;
        case "GET /v1/providers":
          // 供应商清单（模型 + 地图）。**永远不含 Key**——引擎那边就不回显。
          await this.#call(res, ctx, routeKey, "providers.get", {});
          return;
        case "PUT /v1/providers":
          await this.#call(res, ctx, routeKey, "providers.save", {
            kind: (body as { kind?: string }).kind ?? "",
            providers: (body as { providers?: unknown }).providers,
            active: (body as { active?: string }).active ?? "",
          });
          return;
        case "POST /v1/providers/keys":
          // Key 只进保管库，**不回显**。
          await this.#call(res, ctx, routeKey, "providers.key.set", {
            kind: (body as { kind?: string }).kind ?? "",
            id: (body as { id?: string }).id ?? "",
            slot: (body as { slot?: string }).slot ?? "",
            value: (body as { value?: string }).value ?? "",
          });
          return;
        case "GET /v1/providers/keys":
          // **回显一把 Key**——界面上那个「显示」开关走这条。
          // 只在这台机器上（回环地址 + 每次启动重生成的令牌）。
          await this.#call(res, ctx, routeKey, "providers.key.get", {
            kind: url.searchParams.get("kind") ?? "",
            id: url.searchParams.get("id") ?? "",
            slot: url.searchParams.get("slot") ?? "",
          });
          return;
        case "DELETE /v1/providers/keys":
          await this.#call(res, ctx, routeKey, "providers.key.delete", {
            kind: (body as { kind?: string }).kind ?? "",
            id: (body as { id?: string }).id ?? "",
            slot: (body as { slot?: string }).slot ?? "",
          });
          return;
        case "POST /v1/providers/activate":
          // 模型侧当场生效，不用重启。
          await this.#call(res, ctx, routeKey, "providers.activate", {
            kind: (body as { kind?: string }).kind ?? "",
            id: (body as { id?: string }).id ?? "",
          });
          return;
        case "GET /v1/providers/models":
          await this.#call(res, ctx, routeKey, "providers.models", {
            id: url.searchParams.get("id") ?? "",
          });
          return;
        case "POST /v1/providers/test":
          await this.#call(res, ctx, routeKey, "providers.test", {
            kind: (body as { kind?: string }).kind ?? "",
            id: (body as { id?: string }).id ?? "",
            slot: (body as { slot?: string }).slot ?? "",
          });
          return;
        case "GET /v1/device-share":
          await this.#call(res, ctx, routeKey, "device_share.get", {
            user: url.searchParams.get("user") ?? undefined,
          });
          return;
        case "PUT /v1/device-share":
          await this.#call(res, ctx, routeKey, "device_share.set", {
            enabled: (body as { enabled?: boolean }).enabled,
            field: (body as { field?: string }).field,
            value: (body as { value?: boolean }).value,
            user: (body as { user?: string }).user,
          });
          return;
        case "GET /v1/relation":
          await this.#call(res, ctx, routeKey, "relation.get", {});
          return;
        case "POST /v1/relation/invite":
          await this.#call(res, ctx, routeKey, "relation.invite", {
            ttl_s: (body as { ttl_s?: number }).ttl_s,
          });
          return;
        case "POST /v1/relation/join":
          await this.#call(res, ctx, routeKey, "relation.join", {
            code: (body as { code?: string }).code ?? "",
            peer_id: (body as { peer_id?: string }).peer_id,
          });
          return;
        case "POST /v1/relation/confirm":
          await this.#call(res, ctx, routeKey, "relation.confirm", {});
          return;
        case "POST /v1/relation/unbind":
          await this.#call(res, ctx, routeKey, "relation.unbind", {});
          return;
        case "GET /v1/date-mode":
          await this.#call(res, ctx, routeKey, "date_mode.get", {
            user: url.searchParams.get("user") ?? undefined,
          });
          return;
        case "POST /v1/date-mode":
          await this.#call(res, ctx, routeKey, "date_mode.start", {
            partner: (body as { partner?: string }).partner,
            minutes: (body as { minutes?: number }).minutes,
            baseline: (body as { baseline?: object }).baseline,
          });
          return;
        case "POST /v1/date-mode/end":
          await this.#call(res, ctx, routeKey, "date_mode.end", {
            user: (body as { user?: string }).user,
          });
          return;
        case "POST /v1/date-mode/restored":
          await this.#call(res, ctx, routeKey, "date_mode.restored", {
            session_id: (body as { session_id?: string }).session_id ?? "",
          });
          return;
        case "POST /v1/backup/export":
          await this.#call(res, ctx, routeKey, "backup.export", {
            passphrase: (body as { passphrase?: string }).passphrase ?? "",
            sections: (body as { sections?: string[] }).sections,
            everything: (body as { everything?: boolean }).everything,
          });
          return;
        case "POST /v1/backup/import":
          await this.#call(res, ctx, routeKey, "backup.import", {
            package: (body as { package?: unknown }).package,
            passphrase: (body as { passphrase?: string }).passphrase ?? "",
            sections: (body as { sections?: string[] }).sections,
          });
          return;
        case "GET /v1/date-mode/restore-pending":
          await this.#call(res, ctx, routeKey, "date_mode.restore_pending", {});
          return;
        case "PUT /v1/persona/prompt":
          // 两个字段是分开的：tone = 它**怎么说**，profile = 它**怎么理解用户**。
          await this.#call(res, ctx, routeKey, "persona.set_prompt", {
            tone: (body as { tone?: string }).tone ?? "",
            profile: (body as { profile?: string }).profile ?? "",
            user: (body as { user?: string }).user,
          });
          return;
        default:
          this.#fail(
            res,
            404,
            validationError(`没有这个端点：${key}`),
            traceId,
            "not_found",
          );
          return;
      }
    } catch (err) {
      this.#handleError(res, err, ctx, key, started);
      return;
    }
  }

  #handleError(
    res: ServerResponse,
    err: unknown,
    ctx: RequestContext,
    key: string,
    started: number,
  ): void {
    if (err instanceof WorkerUnavailable) {
      this.#fail(res, 503, { code: err.code as never, detail: err.detail }, ctx.traceId, key, started);
      return;
    }
    if (err instanceof WorkerError) {
      const mapped = fromWorker(err.code, err.detail);
      this.#fail(res, statusFor(mapped.code), mapped, ctx.traceId, key, started);
      return;
    }
    if (err instanceof WorkerCrashed) {
      this.#fail(
        res,
        503,
        { code: "degraded", detail: "AI 侧刚才出了点问题，正在重新起来" },
        ctx.traceId,
        key,
        started,
      );
      return;
    }
    // 未知异常：只给一句人话，栈进日志。
    this.#deps.logger.error("未预期的异常", {
      trace_id: ctx.traceId,
      endpoint: key,
      error: (err as Error)?.message,
      stack: (err as Error)?.stack,
    });
    this.#fail(
      res,
      500,
      { code: "internal", detail: "这一轮出了点问题" },
      ctx.traceId,
      key,
      started,
    );
  }

  // ---------- 端点 ----------

  async #health(res: ServerResponse, ctx: RequestContext): Promise<void> {
    const health = await this.#deps.supervisor.call<HealthReply>("health", {});
    const reply: HealthReply = {
      ok: true,
      contract_version: this.#deps.config.contractVersion,
      engine_version: health?.engine_version,
      python: health?.python,
      storage_root: health?.storage_root,
      capabilities: health?.capabilities,
      // 成员标识：宿主配对时要用它。
      member_id: health?.member_id,
    };
    this.#send(res, 200, reply, this.#specOf("GET /v1/health"), ctx.traceId);
  }

  async #chat(
    res: ServerResponse,
    ctx: RequestContext,
    req: ChatRequest,
  ): Promise<void> {
    const result = await this.#deps.supervisor.call<ChatReply>("chat", {
      message: req.message,
      user: req.user,
      mode: req.mode,
      session_id: req.session_id,
      history: req.history,
      // 这一轮用哪家 / 哪个模型（界面上的模型选择器）。
      provider: req.provider,
      model: req.model,
      // trace_id 宿主传了就用它——**一个 id 干两件事**：
      // 对齐两边的日志，也当调用链的 id（宿主拿同一个 id 就能查全过程）。
      trace_id: req.trace_id ?? ctx.traceId,
    });
    const reply: ChatReply = {
      ...result,
      trace_id: result.trace_id ?? req.trace_id ?? ctx.traceId,
    };
    this.#send(res, 200, reply, this.#specOf("POST /v1/chat"), ctx.traceId);
  }

  async #chatStream(
    res: ServerResponse,
    ctx: RequestContext,
    req: ChatRequest,
  ): Promise<void> {
    const spec = this.#specOf("POST /v1/chat/stream");
    res.writeHead(200, {
      "content-type": "application/x-ndjson; charset=utf-8",
      "cache-control": "no-cache",
      "x-trace-id": ctx.traceId,
    });

    let sawFinal = false;
    try {
      const result = await this.#deps.supervisor.call<ChatReply>(
        "chat_stream",
        {
          message: req.message,
          user: req.user,
          mode: req.mode,
          session_id: req.session_id,
          history: req.history,
          trace_id: ctx.traceId,
        },
        {
          onEvent: (event: unknown) => {
            // NDJSON：一行一个事件对象。
            res.write(JSON.stringify(event) + "\n");
            const name = (event as { event?: string } | null)?.event;
            if (name === "final") sawFinal = true;
          },
        },
      );
      // 契约说「末行是 event=final」。worker 已经发了 final 事件；
      // 这里再兜一次，保证最后一行一定是 final。
      const finalLine =
        JSON.stringify({
          event: "final",
          data: { ...result, trace_id: ctx.traceId },
          trace_id: ctx.traceId,
        }) + "\n";
      // 只在 worker 没发过 final 时才补——
      // 契约说「末行是 event=final」，这一条不能漏。
      if (!sawFinal) {
        res.write(finalLine);
      }
    } catch (err) {
      const mapped = this.#toContractError(err);
      res.write(
        JSON.stringify({
          event: "error",
          code: mapped.code,
          detail: mapped.detail,
          trace_id: ctx.traceId,
        }) + "\n",
      );
    } finally {
      res.end();
    }
  }

  async #confirm(
    res: ServerResponse,
    ctx: RequestContext,
    req: ConfirmRequest,
  ): Promise<void> {
    const result = await this.#deps.supervisor.call<ConfirmReply>("confirm", {
      id: req.id,
      action: req.action,
      values: req.values ?? {},
      user: req.user,
      mode: req.mode,
      trace_id: ctx.traceId,
    });
    const reply: ConfirmReply = { ...result, trace_id: ctx.traceId };
    this.#send(res, 200, reply, this.#specOf("POST /v1/confirm"), ctx.traceId);
  }

  async #diary(
    res: ServerResponse,
    ctx: RequestContext,
    url: URL,
  ): Promise<void> {
    const limitRaw = url.searchParams.get("limit");
    const limit = limitRaw ? Number.parseInt(limitRaw, 10) : undefined;
    const result = await this.#deps.supervisor.call<DiaryReply>("memory.diary", {
      user: url.searchParams.get("user") ?? undefined,
      mode: url.searchParams.get("mode") ?? undefined,
      limit: Number.isFinite(limit) ? limit : undefined,
      trace_id: ctx.traceId,
    });
    const reply: DiaryReply = { ...result, trace_id: ctx.traceId };
    this.#send(res, 200, reply, this.#specOf("GET /v1/memory/diary"), ctx.traceId);
  }

  async #list(
    res: ServerResponse,
    ctx: RequestContext,
    url: URL,
  ): Promise<void> {
    const result = await this.#deps.supervisor.call<DiaryReply>("memory.list", {
      user: url.searchParams.get("user") ?? undefined,
      mode: url.searchParams.get("mode") ?? undefined,
      trace_id: ctx.traceId,
    });
    const reply: DiaryReply = { ...result, trace_id: ctx.traceId };
    this.#send(res, 200, reply, this.#specOf("GET /v1/memory/list"), ctx.traceId);
  }

  async #translate(
    res: ServerResponse,
    ctx: RequestContext,
    req: TranslateRequest,
  ): Promise<void> {
    const result = await this.#deps.supervisor.call<TranslateReply>(
      "translate",
      {
        a_said: req.a_said,
        b_said: req.b_said,
        user: req.user,
        session_id: req.session_id,
        trace_id: ctx.traceId,
      },
    );
    const reply: TranslateReply = { ...result, trace_id: ctx.traceId };
    this.#send(res, 200, reply, this.#specOf("POST /v1/translate"), ctx.traceId);
  }

  /** 调 worker 的一次方法并把结果按契约发出去。 */
  async #call(
    res: ServerResponse,
    ctx: RequestContext,
    specKey: string,
    method: string,
    params: Record<string, unknown>,
  ): Promise<void> {
    const result = await this.#deps.supervisor.call<unknown>(method, params);
    this.#send(res, 200, result, this.#specOf(specKey), ctx.traceId);
  }

  async #trace(
    res: ServerResponse,
    ctx: RequestContext,
    traceId: string,
  ): Promise<void> {
    if (!traceId) {
      this.#fail(res, 400, validationError("缺 trace_id"), ctx.traceId, "trace");
      return;
    }
    const result = await this.#deps.supervisor.call<Record<string, unknown>>(
      "trace",
      { trace_id: traceId },
    );
    // 没有这条调用链不是技术故障——
    // 引擎重启过，或者超过保留期。宿主显示「没有记录」就行。
    if (!result || Object.keys(result).length === 0) {
      this.#send(res, 200, { trace_id: traceId, rounds: [] }, undefined,
                 ctx.traceId);
      return;
    }
    this.#send(res, 200, result, this.#specOf("GET /v1/trace/{trace_id}"),
               ctx.traceId);
  }

  // ---------- 输出 ----------

  /**
   * 找一个匹配的端点。
   *
   * 先精确匹配（/v1/health 这种），
   * 再按路径参数模式匹配（/v1/trace/{trace_id}）。
   */
  #matchSpec(
    method: string,
    pathname: string,
  ): { spec: EndpointSpec; params: Record<string, string> } | null {
    const exact = this.#specs.get(`${method} ${pathname}`);
    if (exact) return { spec: exact, params: {} };

    const segs = pathname.split("/").filter(Boolean);
    for (const spec of this.#specs.values()) {
      if (spec.method !== method) continue;
      const ssegs = spec.path.split("/").filter(Boolean);
      if (ssegs.length !== segs.length) continue;
      const params: Record<string, string> = {};
      let matchedAll = true;
      for (let i = 0; i < ssegs.length; i++) {
        const s = ssegs[i]!;
        const actual = segs[i]!;
        if (s.startsWith("{") && s.endsWith("}")) {
          params[s.slice(1, -1)] = decodeURIComponent(actual);
        } else if (s !== actual) {
          matchedAll = false;
          break;
        }
      }
      if (matchedAll) return { spec, params };
    }
    return null;
  }

  #specOf(key: string): EndpointSpec | undefined {
    return this.#specs.get(key);
  }

  #toContractError(err: unknown): ContractError {
    if (err instanceof WorkerUnavailable) {
      return { code: err.code as never, detail: err.detail };
    }
    if (err instanceof WorkerError) {
      return fromWorker(err.code, err.detail);
    }
    if (err instanceof WorkerCrashed) {
      return { code: "degraded", detail: "AI 侧刚才出了点问题，正在重新起来" };
    }
    return { code: "internal", detail: "这一轮出了点问题" };
  }

  #send(
    res: ServerResponse,
    status: number,
    payload: unknown,
    spec: EndpointSpec | undefined,
    traceId: string,
    endpoint?: string,
    started?: number,
  ): void {
    // 出参校验。过了才发出去。
    if (spec?.response) {
      const errs = validate(spec.response, payload as never, this.#schema, "$");
      if (errs.length > 0) {
        this.#deps.logger.error("响应不符合契约", {
          trace_id: traceId,
          endpoint,
          errors: formatErrors(errs),
        });
        this.#fail(
          res,
          500,
          { code: "internal", detail: "这一轮出了点问题" },
          traceId,
          endpoint,
          started,
        );
        return;
      }
    }
    const body = JSON.stringify(payload);
    res.writeHead(status, {
      "content-type": "application/json; charset=utf-8",
      "x-trace-id": traceId,
    });
    res.end(body);
    this.#deps.logger.info("请求完成", {
      trace_id: traceId,
      endpoint,
      status,
      ms: started === undefined ? undefined : Date.now() - started,
    });
  }

  #fail(
    res: ServerResponse,
    status: number,
    err: ContractError,
    traceId: string,
    endpoint?: string,
    started?: number,
  ): void {
    const body = JSON.stringify({
      error_code: err.code,
      error_detail: err.detail,
      trace_id: traceId,
    });
    res.writeHead(status, {
      "content-type": "application/json; charset=utf-8",
      "x-trace-id": traceId,
    });
    res.end(body);
    this.#deps.logger.warn("请求失败", {
      trace_id: traceId,
      endpoint,
      status,
      code: err.code,
      ms: started === undefined ? undefined : Date.now() - started,
    });
  }
}

function statusFor(code: string): number {
  switch (code) {
    case "privacy":
      return 401;
    case "protocol":
      return 400;
    case "timeout":
      return 504;
    case "budget":
      return 429;
    case "degraded":
      return 503;
    case "provider":
      return 502;
    default:
      return 500;
  }
}

async function readJsonBody(req: IncomingMessage): Promise<unknown> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req) {
    const buf = chunk as Buffer;
    size += buf.length;
    if (size > MAX_BODY_BYTES) {
      throw new Error("body-too-large");
    }
    chunks.push(buf);
  }
  if (size === 0) return {};
  const text = Buffer.concat(chunks).toString("utf8");
  return JSON.parse(text);
}
