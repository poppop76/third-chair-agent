// -*- coding: utf-8 -*-
// 契约的单一真相源在仓库根的 docs/contract/。
// 这里放的是**副本**，为了让 backend 能单独部署；
// test/contract-sync.test.ts 会断言两份一模一样，改了契约忘了同步就会红。
import { readFileSync } from "node:fs";

export type JsonValue =
  | null
  | boolean
  | number
  | string
  | JsonValue[]
  | { [k: string]: JsonValue };

export interface JsonSchema {
  [k: string]: JsonValue | undefined;
}

/**
 * JSON Schema 允许 `true` / `false` 当作 schema：
 *   true  = 什么都行；false = 这里不允许有值。
 * 契约里没用上，但校验器要认（认错了会静默放过）。
 */
export type JsonSchemaLike = JsonSchema | boolean;

/**
 * 契约文件路径由**调用方**给，不由这个模块猜。
 *
 * 为什么：两个服务读的是**不同的**契约文件——
 *   设备域读它自己那份副本（backend/contract/），因为它要能单独打包进 App；
 *   账号域读仓库里的真相源（docs/contract/）。
 * 路径写死在一个地方，两边总有一边是错的。
 */
const cache = new Map<string, JsonSchema>();

/** 载入契约 schema。按路径缓存——它是只读的文件。 */
export function loadSchema(path: string): JsonSchema {
  let s = cache.get(path);
  if (s === undefined) {
    s = JSON.parse(readFileSync(path, "utf8")) as JsonSchema;
    cache.set(path, s);
  }
  return s;
}

/** 契约版本常量。宿主先问 /v1/health，对不上就拒绝启动。 */
export function contractVersion(s: JsonSchema): string {
  const defs = s["$defs"] as Record<string, JsonSchema> | undefined;
  const cv = defs?.["ContractVersion"];
  const c = cv?.["const"];
  return typeof c === "string" ? c : "v1";
}

export interface EndpointSpec {
  method: string;
  path: string;
  /** 请求体 schema。GET 没有。 */
  request: JsonSchema | null;
  /** 响应 schema。 */
  response: JsonSchema | null;
  /** 契约里声明的 query 参数。 */
  query: JsonSchema[];
}

function pick(
  obj: JsonValue | JsonSchema | undefined,
  key: string,
): JsonValue | undefined {
  if (obj && typeof obj === "object" && !Array.isArray(obj)) {
    return (obj as Record<string, JsonValue | undefined>)[key];
  }
  return undefined;
}

/**
 * 把 schema 的 paths 段抽成「端点表」。
 *
 * 为什么在运行时抽，而不是手写一份端点清单：
 * 手写的清单和 schema 一定会漂——schema 加了端点，代码没加，
 * 宿主调过去就 404，而且没有任何东西会报错。
 * 从 schema 抽，改一处就够。
 */
export function endpointSpecs(s: JsonSchema): EndpointSpec[] {
  const paths = pick(s, "paths");
  const out: EndpointSpec[] = [];
  if (!paths || typeof paths !== "object" || Array.isArray(paths)) return out;

  for (const [path, rawPathItem] of Object.entries(
    paths as Record<string, JsonValue>,
  )) {
    if (!rawPathItem || typeof rawPathItem !== "object") continue;
    const pathItem = rawPathItem as Record<string, JsonValue>;

    for (const method of ["get", "post", "put", "delete", "patch"]) {
      const rawOp = pathItem[method];
      if (!rawOp || typeof rawOp !== "object") continue;
      const op = rawOp as Record<string, JsonValue>;

      const request = resolveRequestSchema(pick(op, "requestBody"), s);
      const response = resolveResponseSchema(pick(op, "responses"));
      const query = resolveQueryParams(op);

      out.push({
        method: method.toUpperCase(),
        path,
        request,
        response,
        query,
      });
    }
  }
  return out;
}

/**
 * 从一个 content 对象里取 schema。
 *
 * content 的形状是 {"application/json": {"schema": {...}}}。
 * NDJSON 端点（/v1/chat/stream）用的是 "application/x-ndjson"，
 * 它的 schema 描述的是**每一行**——所以也认，一样能校验。
 */
function schemaFromContent(content: JsonValue | undefined): JsonSchema | null {
  if (!content || typeof content !== "object" || Array.isArray(content)) {
    return null;
  }
  for (const mediaType of ["application/json", "application/x-ndjson"]) {
    const body = pick(content, mediaType);
    const schema = pick(body, "schema");
    if (schema && typeof schema === "object" && !Array.isArray(schema)) {
      return schema as JsonSchema;
    }
  }
  return null;
}

/**
 * 解析一个内部 $ref。
 *
 * 这份契约里 requestBody 有三种写法，一个都不能漏：
 *   - {"$ref": "#/$defs/ConfirmRequest"}   ← /v1/chat /v1/confirm 是这种
 *   - 直接就是 schema                        ← /v1/translate 是这种
 *   - 包在 content."application/json".schema 里
 *
 * 漏掉 $ref 那一种的后果特别阴：
 *   解析不出来 -> spec.request 是 null -> **请求体根本不校验** ->
 *   非法请求照样进引擎，报出来的错是引擎那边的，不是契约这边的。
 *   （这个坑真的踩过：/v1/confirm 的卡片 id 一路丢到引擎才炸。）
 */
function resolveRef(ref: string, root: JsonSchema): JsonSchema | null {
  if (!ref.startsWith("#/")) return null;
  let cur: JsonValue | undefined = root as JsonValue;
  for (const raw of ref.slice(2).split("/")) {
    const part = raw.replace(/~1/g, "/").replace(/~0/g, "~");
    if (typeof cur !== "object" || cur === null || Array.isArray(cur)) {
      return null;
    }
    cur = (cur as Record<string, JsonValue>)[part];
  }
  if (typeof cur !== "object" || cur === null || Array.isArray(cur)) return null;
  return cur as JsonSchema;
}

/**
 * requestBody 的三种写法都认。
 */
function resolveRequestSchema(
  body: JsonValue | undefined,
  root: JsonSchema,
): JsonSchema | null {
  if (!body || typeof body !== "object" || Array.isArray(body)) return null;
  const b = body as Record<string, JsonValue>;

  const fromContent = schemaFromContent(pick(b, "content"));
  if (fromContent) return fromContent;

  // {"$ref": "#/$defs/X"}
  const ref = b["$ref"];
  if (typeof ref === "string") {
    const resolved = resolveRef(ref, root);
    if (resolved) return resolved;
  }

  // 直接就是 schema 的写法
  if (typeof b["type"] === "string" || Array.isArray(b["type"])) {
    return b as JsonSchema;
  }
  return null;
}

function resolveResponseSchema(responses: JsonValue | undefined): JsonSchema | null {
  if (!responses || typeof responses !== "object") return null;
  const r = responses as Record<string, JsonValue>;
  const ok = r["200"];
  if (!ok || typeof ok !== "object") return null;
  return schemaFromContent(pick(ok as JsonValue, "content"));
}

function resolveQueryParams(op: Record<string, JsonValue>): JsonSchema[] {
  const params = op["parameters"];
  if (!Array.isArray(params)) return [];
  const out: JsonSchema[] = [];
  for (const p of params) {
    if (p && typeof p === "object") out.push(p as JsonSchema);
  }
  return out;
}
