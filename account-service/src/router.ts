// -*- coding: utf-8 -*-
// 路由：**从契约抽端点表**，不手写。
//
// 为什么端点表从契约抽，而不是手写一份清单：
//     手写的清单和 schema 一定会漂——schema 加了端点，代码没加，
//     宿主调过去就 404，而且没有任何东西会报错。
//     从 schema 抽，改一处就够。
//
// 这一层做四件事，**一件业务都不做**：
//   1. 按契约校验请求（体 + query）
//   2. 认令牌
//   3. 交给 handler
//   4. 按契约校验响应再交出去
//
// 为什么出参也要校验：
//     跨语言边界上，**沉默的失败比报错的失败更糟**。
//     契约改了字段名，代码照单全收，宿主就会拿到 undefined
//     然后显示空白——而这一切没有任何一处报错。
//     校验响应等于给这条边界装了一道报警器。

import type { IncomingMessage, ServerResponse } from "node:http";
import {
  endpointSpecs,
  type EndpointSpec,
  type JsonSchema,
} from "../../shared/contract/schema.ts";
import {
  validate,
  formatErrors,
  normalizeBody,
} from "../../shared/contract/validate.ts";
import { AccountError, internal, protocol, unauthorized } from "./errors.ts";
import { CORS_HEADERS, readJsonBody, sendError, sendJson } from "./http.ts";
import { resolveTraceId, TRACE_HEADER } from "./trace.ts";
import type { AccessClaims } from "./jwt.ts";

export interface RouteContext {
  method: string;
  /** 去掉 query 的路径。 */
  path: string;
  query: URLSearchParams;
  /** 路径参数，例如 /v1/relay/{id} 里的 id。 */
  params: Record<string, string>;
  /** 解析过的请求体。 */
  body: unknown;
  traceId: string;
  /** 令牌里的声明。没带令牌就是 null。 */
  claims: AccessClaims | null;
}

export type Handler = (ctx: RouteContext) => Promise<unknown>;

export interface RouterOptions {
  schema: JsonSchema;
  handlers: Map<string, Handler>;
  /** 不用令牌的端点（键是 "METHOD /path"）。 */
  publicEndpoints: Set<string>;
  /** 验签用。返回 null = 令牌不对。 */
  verify: (token: string) => AccessClaims | null;
}

export class Router {
  #schema: JsonSchema;
  #specs: EndpointSpec[];
  #byKey: Map<string, EndpointSpec>;
  #handlers: Map<string, Handler>;
  #public: Set<string>;
  #verify: (token: string) => AccessClaims | null;

  constructor(opts: RouterOptions) {
    this.#schema = opts.schema;
    this.#specs = endpointSpecs(opts.schema);
    this.#byKey = new Map();
    for (const spec of this.#specs) {
      this.#byKey.set(`${spec.method} ${spec.path}`, spec);
    }
    this.#handlers = opts.handlers;
    this.#public = opts.publicEndpoints;
    this.#verify = opts.verify;
  }

  /** 契约里声明的端点。 */
  get endpoints(): EndpointSpec[] {
    return this.#specs;
  }

  async handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const traceId = resolveTraceId(
      req.headers[TRACE_HEADER] as string | undefined,
    );
    const headers = { [TRACE_HEADER]: traceId };

    try {
      const url = new URL(req.url ?? "/", "http://localhost");
      const method = (req.method ?? "GET").toUpperCase();
      const pathname = url.pathname;

      // CORS 预检：浏览器问「这个 method + 这些 header 行不行」。
      // 不回它，真正的请求根本不会发出去（Failed to fetch）。
      if (method === "OPTIONS") {
        res.writeHead(204, { ...CORS_HEADERS });
        res.end();
        return;
      }

      const hit = this.#match(method, pathname);
      if (!hit) {
        throw new AccountError("not_found", 404, `没有这个端点：${method} ${pathname}`);
      }

      const key = `${method} ${hit.spec.path}`;
      const handler = this.#handlers.get(key);
      if (!handler) {
        // 契约里有、代码里没有 —— 这是**我们**还没做，不是用户的问题。
        //
        // 用 **501 + degraded** 而不是 500：
        //   degraded 在契约里的意思就是「现在这个能力用不了，但服务本身是好的」
        //   （跟设备域的错误分类是同一套语义）。
        //   500 会让宿主以为服务端坏了。
        throw new AccountError(
          "degraded",
          501,
          `端点 ${key} 还没实现`,
        );
      }

      const rawBody = await readJsonBody(req);
      // body 缺失 + 契约要求的是空对象 -> 当成空对象（见 normalizeBody 的说明）
      const body = hit.spec.request
        ? normalizeBody(hit.spec.request, rawBody as never)
        : rawBody;

      // 1. 请求校验
      if (hit.spec.request) {
        const errs = validate(hit.spec.request, body as never, this.#schema, "$");
        if (errs.length > 0) {
          throw protocol(formatErrors(errs));
        }
      }
      this.#validateParams(
        hit.spec,
        url.searchParams,
        hit.params,
        req.headers,
      );

      // 2. 令牌
      let claims: AccessClaims | null = null;
      if (!this.#public.has(key)) {
        claims = this.#readClaims(req);
        if (!claims) throw unauthorized();
      }

      const ctx: RouteContext = {
        method,
        path: pathname,
        query: url.searchParams,
        params: hit.params,
        body,
        traceId,
        claims,
      };

      // 3. 干活
      const payload = await handler(ctx);

      // 4. 响应校验
      if (hit.spec.response) {
        const errs = validate(
          hit.spec.response,
          payload as never,
          this.#schema,
          "$",
        );
        if (errs.length > 0) {
          // 契约和实现对不上 —— 这是**我们**的问题，不该让宿主看到半截数据。
          throw internal(`响应没过契约：${formatErrors(errs)}`);
        }
      }

      sendJson(res, 200, payload, headers);
    } catch (err) {
      const e =
        err instanceof AccountError
          ? err
          : internal(err instanceof Error ? err.message : String(err));
      sendError(res, e, traceId, headers);
    }
  }

  #readClaims(req: IncomingMessage): AccessClaims | null {
    const raw = req.headers["authorization"];
    const v = Array.isArray(raw) ? raw[0] : raw;
    if (!v) return null;
    const m = /^Bearer\s+(.+)$/i.exec(v.trim());
    if (!m || !m[1]) return null;
    return this.#verify(m[1]);
  }

  /**
   * 参数校验：**path / query / header 要分开看**。
   *
   * 为什么强调这个：
   *     契约里 `{"name":"id","in":"path"}` 的参数值在**路径段**里，
   *     不在 query string 里。
   *     当成 query 去找，永远找不到 -> required 就报「缺参数」——
   *     一个路径参数就能让整个端点 400。
   *     （这个坑本轮真踩了一次：DELETE /v1/relay/{id} 全挂。）
   */
  #validateParams(
    spec: EndpointSpec,
    query: URLSearchParams,
    pathParams: Record<string, string>,
    headers: Record<string, string | string[] | undefined>,
  ): void {
    for (const param of spec.query) {
      const name = param["name"];
      if (typeof name !== "string") continue;
      const where = param["in"] ?? "query";
      const required = param["required"] === true;
      const schema = param["schema"];

      let value: string | undefined;
      if (where === "path") {
        value = pathParams[name];
      } else if (where === "header") {
        const h = headers[name.toLowerCase()];
        value = Array.isArray(h) ? h[0] : h;
      } else {
        value = query.get(name) ?? undefined;
      }

      if (value === undefined || value === null || value === "") {
        if (required) {
          throw protocol(`缺 ${where} 参数 ${name}`);
        }
        continue;
      }
      if (schema) {
        const errs = validate(
          schema as JsonSchema,
          value as never,
          this.#schema,
          `?${name}`,
        );
        if (errs.length > 0) {
          throw protocol(formatErrors(errs));
        }
      }
    }
  }

  #match(
    method: string,
    pathname: string,
  ): { spec: EndpointSpec; params: Record<string, string> } | null {
    for (const spec of this.#specs) {
      if (spec.method !== method) continue;
      const params = matchPath(spec.path, pathname);
      if (params) return { spec, params };
    }
    return null;
  }
}

/**
 * 路径匹配：`/v1/relay/{id}` 匹配 `/v1/relay/rly_abc`。
 *
 * 段数必须一样——不然 `/v1/a/{x}/c` 会把 `/v1/a/b` 也算成匹配。
 */
export function matchPath(
  template: string,
  actual: string,
): Record<string, string> | null {
  const t = template.split("/");
  const a = actual.split("/");
  if (t.length !== a.length) return null;
  const params: Record<string, string> = {};
  for (let i = 0; i < t.length; i++) {
    const ts = t[i] ?? "";
    const as = a[i] ?? "";
    if (ts.startsWith("{") && ts.endsWith("}")) {
      params[ts.slice(1, -1)] = decodeURIComponent(as);
    } else if (ts !== as) {
      return null;
    }
  }
  return params;
}
