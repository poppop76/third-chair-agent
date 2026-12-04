// -*- coding: utf-8 -*-
// 契约校验器：JSON Schema 的一个**子集**，够这份契约用。
//
// 为什么自己写而不是装 ajv：
//   1. 这个仓库的克制风格是「只硬依赖 numpy」——同样的道理，
//      宿主侧也应该尽量零运行时依赖。
//   2. 这份契约用到的关键字就那么几个，全列在下面。
//      写一百行就能覆盖，比引入一个依赖更可控。
//   3. 跨语言边界**必须**有运行时校验。
//      TS 的类型是编译期的，而跨进程传过来的是运行时数据——
//      Python 侧改了字段，TS 侧静默拿到 undefined 是最糟的失败方式。
//
// 支持的关键字：
//   $ref（只支持 "#/$defs/Name"）、type（含数组形式）、
//   properties、required、enum、const、pattern、items、
//   oneOf、anyOf、minimum、maximum、additionalProperties(false)
//
// 不支持（用到就会报错，不静默放过）：
//   $dynamicRef、if/then/else、not、dependentSchemas、patternProperties
import type { JsonSchema, JsonSchemaLike, JsonValue } from "./schema.ts";

export interface ValidationError {
  /** 出错的字段路径，例如 "params.pending[0].level" */
  path: string;
  message: string;
}

export class UnsupportedSchemaError extends Error {}

const SUPPORTED_KEYWORDS = new Set([
  "$ref",
  "$schema",
  "$id",
  "$defs",
  "title",
  "description",
  "default",
  "examples",
  "type",
  "properties",
  "required",
  "enum",
  "const",
  "pattern",
  "items",
  "oneOf",
  "anyOf",
  "minimum",
  "maximum",
  "additionalProperties",
  "minItems",
  "maxItems",
  "minLength",
  "maxLength",
  "format",
]);

function isObject(v: JsonValue | undefined): v is Record<string, JsonValue> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function typeOf(v: JsonValue): string {
  if (v === null) return "null";
  if (Array.isArray(v)) return "array";
  if (typeof v === "number") {
    return Number.isInteger(v) ? "integer" : "number";
  }
  return typeof v;
}

function typeMatches(actual: string, expected: string): boolean {
  if (expected === "number") return actual === "number" || actual === "integer";
  if (expected === "integer") return actual === "integer";
  return actual === expected;
}

function resolveRef(ref: string, root: JsonSchemaLike): JsonSchema {
  if (!ref.startsWith("#/")) {
    throw new UnsupportedSchemaError(`只支持内部 $ref，收到: ${ref}`);
  }
  const parts = ref.slice(2).split("/");
  let cur: JsonValue | undefined = root as JsonValue;
  for (const rawPart of parts) {
    const part = rawPart.replace(/~1/g, "/").replace(/~0/g, "~");
    if (!isObject(cur)) {
      throw new UnsupportedSchemaError(`$ref 走不通: ${ref}`);
    }
    cur = cur[part];
  }
  if (!isObject(cur)) {
    throw new UnsupportedSchemaError(`$ref 指向的不是 schema: ${ref}`);
  }
  return cur as JsonSchema;
}

function checkUnsupported(schema: JsonSchema, path: string): void {
  for (const key of Object.keys(schema)) {
    if (!SUPPORTED_KEYWORDS.has(key)) {
      throw new UnsupportedSchemaError(
        `schema 用到了不支持的关键字 "${key}"（${path}）`,
      );
    }
  }
}

/**
 * 校验一个值是否符合 schema。
 *
 * 返回**所有**错误，不是在第一个错误就停——
 * 一次把问题都报出来，宿主改一轮就能对。
 */
/**
 * 请求体「没有」时的规范化。
 *
 * 为什么需要它：
 *     契约里有些端点的 requestBody 是**空对象**——
 *     比如 `DELETE /v1/bind`（它本来就没有参数）。
 *     客户端不发 body（body 是 undefined）是完全合理的行为，
 *     但拿 undefined 去校验 `{"type":"object"}` 会失败，
 *     于是「没发 body」被报成「请求不合法」——
 *     错误信息还跟真实原因没关系，排查起来很费劲。
 *
 * 规则：**body 缺失 + schema 是 object + 没有 required 字段 -> 当成空对象。**
 * 有 required 字段的端点照常报错（那才是真的缺参数）。
 */
export function normalizeBody(
  schema: JsonSchemaLike,
  body: JsonValue | undefined,
): JsonValue | undefined {
  if (body !== undefined) return body;
  if (!schema || typeof schema !== "object" || Array.isArray(schema)) {
    return body;
  }
  const s = schema as JsonSchema;
  if (s["type"] !== "object") return body;
  const required = s["required"];
  if (Array.isArray(required) && required.length > 0) return body;
  return {};
}

export function validate(
  schema: JsonSchemaLike,
  value: JsonValue | undefined,
  root: JsonSchemaLike = schema,
  path = "$",
): ValidationError[] {
  const errors: ValidationError[] = [];
  walk(schema, value, root, path, errors);
  return errors;
}

function walk(
  schema: JsonSchemaLike,
  value: JsonValue | undefined,
  root: JsonSchemaLike,
  path: string,
  errors: ValidationError[],
): ValidationError[] {
  if (schema === true) return errors;
  if (schema === false) {
    errors.push({ path, message: "这里不允许有值" });
    return errors;
  }
  checkUnsupported(schema, path);

  // $ref：解析后按目标 schema 继续校验。
  const ref = schema["$ref"];
  if (typeof ref === "string") {
    walk(resolveRef(ref, root), value, root, path, errors);
    // $ref 旁边还可以有其它关键字，继续往下走。
  }

  // ---- type ----
  const rawType = schema["type"];
  if (typeof rawType === "string") {
    if (!typeMatches(typeOf(value as JsonValue), rawType)) {
      errors.push({
        path,
        message: `应该是 ${rawType}，实际是 ${typeOf(value as JsonValue)}`,
      });
      return errors; // 类型都不对，后面的关键字不用看了
    }
  } else if (Array.isArray(rawType)) {
    const allowed = rawType.filter((t): t is string => typeof t === "string");
    if (!allowed.some((t) => typeMatches(typeOf(value as JsonValue), t))) {
      errors.push({
        path,
        message: `应该是 ${allowed.join(" 或 ")}，实际是 ${typeOf(value as JsonValue)}`,
      });
      return errors;
    }
  }

  // ---- const / enum ----
  if ("const" in schema) {
    if (JSON.stringify(value) !== JSON.stringify(schema["const"])) {
      errors.push({ path, message: `只能是 ${JSON.stringify(schema["const"])}` });
    }
  }
  const enumValues = schema["enum"];
  if (Array.isArray(enumValues)) {
    const hit = enumValues.some((e) => JSON.stringify(e) === JSON.stringify(value));
    if (!hit) {
      errors.push({
        path,
        message: `只能是 ${enumValues.map((e) => JSON.stringify(e)).join(" / ")}`,
      });
    }
  }

  // ---- 字符串 ----
  if (typeof value === "string") {
    const pattern = schema["pattern"];
    if (typeof pattern === "string" && !new RegExp(pattern).test(value)) {
      errors.push({ path, message: `不符合格式 ${pattern}` });
    }
    const minLen = schema["minLength"];
    if (typeof minLen === "number" && value.length < minLen) {
      errors.push({ path, message: `至少 ${minLen} 个字符` });
    }
    const maxLen = schema["maxLength"];
    if (typeof maxLen === "number" && value.length > maxLen) {
      errors.push({ path, message: `最多 ${maxLen} 个字符` });
    }
  }

  // ---- 数字 ----
  if (typeof value === "number") {
    const min = schema["minimum"];
    if (typeof min === "number" && value < min) {
      errors.push({ path, message: `不能小于 ${min}` });
    }
    const max = schema["maximum"];
    if (typeof max === "number" && value > max) {
      errors.push({ path, message: `不能大于 ${max}` });
    }
  }

  // ---- 数组 ----
  if (Array.isArray(value)) {
    const items = schema["items"];
    if (isObject(items)) {
      value.forEach((item, i) => {
        walk(items as JsonSchema, item, root, `${path}[${i}]`, errors);
      });
    }
    const minItems = schema["minItems"];
    if (typeof minItems === "number" && value.length < minItems) {
      errors.push({ path, message: `至少 ${minItems} 项` });
    }
    const maxItems = schema["maxItems"];
    if (typeof maxItems === "number" && value.length > maxItems) {
      errors.push({ path, message: `最多 ${maxItems} 项` });
    }
  }

  // ---- 对象 ----
  if (isObject(value)) {
    const props = schema["properties"];
    const required = schema["required"];
    if (Array.isArray(required)) {
      for (const key of required) {
        if (typeof key !== "string") continue;
        if (!(key in value)) {
          errors.push({ path: `${path}.${key}`, message: "缺这个字段" });
        }
      }
    }
    if (isObject(props)) {
      for (const [key, sub] of Object.entries(props)) {
        if (!(key in value)) continue;
        walk(
          sub as JsonSchema,
          value[key],
          root,
          `${path}.${key}`,
          errors,
        );
      }
    }
    const addl = schema["additionalProperties"];
    if (addl === false && isObject(props)) {
      for (const key of Object.keys(value)) {
        if (!(key in props)) {
          errors.push({
            path: `${path}.${key}`,
            message: "契约里没有这个字段",
          });
        }
      }
    }
  }

  // ---- oneOf / anyOf ----
  const oneOf = schema["oneOf"];
  if (Array.isArray(oneOf)) {
    const branchErrors: ValidationError[][] = [];
    for (const branch of oneOf) {
      if (!isObject(branch)) continue;
      branchErrors.push(walk(branch as JsonSchema, value, root, path, []));
    }
    const passing = branchErrors.filter((e) => e.length === 0).length;
    if (passing === 0) {
      errors.push({
        path,
        message: `不符合任何一个候选（${branchErrors.length} 个分支都不匹配）`,
      });
    } else if (passing > 1) {
      errors.push({ path, message: "同时符合多个候选，契约有歧义" });
    }
  }
  const anyOf = schema["anyOf"];
  if (Array.isArray(anyOf)) {
    const ok = anyOf.some((branch) => {
      if (!isObject(branch)) return false;
      return walk(branch as JsonSchema, value, root, path, []).length === 0;
    });
    if (!ok) {
      errors.push({ path, message: "不符合任何一个候选" });
    }
  }

  return errors;
}

/** 把错误列表压成一句人话。 */
export function formatErrors(errors: ValidationError[]): string {
  return errors.map((e) => `${e.path}: ${e.message}`).join("；");
}
