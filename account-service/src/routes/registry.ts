// -*- coding: utf-8 -*-
// **契约端点覆盖率登记表。**
//
// 为什么要有这张表：
//     契约里声明了、代码里没实现的端点，宿主调过去会拿到 501。
//     而 501 有两种可能：
//       a) 我们还没做（计划内）；
//       b) 我们**漏了**（契约加了端点，代码没跟上）。
//     光看运行时分不出来。
//     所以把「计划内未实现」显式登记在这里，
//     test/contract-coverage.test.ts 就能机械地断言：
//     **契约里的每个端点，要么有 handler，要么在这张表里**。
//     差集必须为空 —— 否则就是漏了。
//
// 这张表是**开发顺序**，也是给 App 团队的「什么能用」清单。

export interface PlannedGroup {
  /** 组名。 */
  group: string;
  /** 一句话说清这组做完能干什么。 */
  intent: string;
  /** 端点。 */
  endpoints: string[];
}

/**
 * 计划内、还没实现的端点。
 *
 * 顺序 = **建议的开发顺序**（有依赖的在前）：
 *   共享 → 约会邀请 → 约会实时位置 → 中转 → 数据迁移
 *
 * **全部 36 个端点都已实现。**
 *
 * 顺序 = 建议的开发顺序（已走完）：
 *   认证 -> 配对 + 拉黑 -> 共享定位 -> 约会邀请 -> 中转信箱 -> 数据迁移 -> 约会实时位置
 */
export const PLANNED: PlannedGroup[] = [
];

/**
 * **不走 JSON 路由的端点**（传输层自己处理）。
 *
 * 目前只有配对的 SSE 推送：响应是 text/event-stream，不是 JSON，
 * 普通的 request/response 描述不了它，
 * 所以 server.ts 在进路由之前就把它拦下来处理。
 *
 * 但它**是**公开 API 的一部分——契约里也有一份。
 * 不登记的话，契约覆盖率测试会以为「契约多了一个没人实现的端点」。
 *
 * 单独列出来，而不是塞进 PLANNED 或 handlers：
 *   - 塞进 PLANNED 等于说「还没做」，但它**已经做了**；
 *   - 塞进 handlers 等于说「它是普通 JSON 端点」，那它就会被契约校验响应，
 *     而 SSE 的响应不是 JSON。
 */
export const TRANSPORT: string[] = ["GET /v1/bind/stream"];

/** 展平成 "METHOD /path"。 */
export function transportEndpoints(): Set<string> {
  return new Set(TRANSPORT);
}

/** 展平成 "METHOD /path"。 */
export function plannedEndpoints(): Set<string> {
  const out = new Set<string>();
  for (const g of PLANNED) {
    for (const e of g.endpoints) out.add(e);
  }
  return out;
}

/** 展平成 "METHOD /path" -> 组名。 */
export function plannedByGroup(): Map<string, string> {
  const out = new Map<string, string>();
  for (const g of PLANNED) {
    for (const e of g.endpoints) out.set(e, g.group);
  }
  return out;
}
