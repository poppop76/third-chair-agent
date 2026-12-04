// -*- coding: utf-8 -*-
// 健康检查 + 版本握手。
//
// 干什么用：
//   1. 部署平台探活（容器编排、负载均衡）；
//   2. **宿主跟服务端对契约版本**——对不上就该拒绝启动，
//      而不是等运行时出一个看不懂的错。

import type { Handler } from "../router.ts";

export const CONTRACT_VERSION = "v1";

export const health: Handler = async () => ({
  ok: true,
  contract_version: CONTRACT_VERSION,
});
