# 第三把椅子 · TypeScript 宿主侧服务

这一层是**基座**：实现冻结的宿主契约 `tc-api-v1`，把请求桥给 Python AI 进程。

它**不做任何 AI 逻辑**——不拼提示词、不算可见性、不写记忆文件。
那些都在 Python 那边（`docs/plugin-api.md` 11.4 的红线）。

---

## 进程拓扑

```
宿主 App / Web
   │  HTTP + NDJSON，tc-api-v1 契约，Authorization: Bearer <token>
   ▼
TS 后端服务（本目录）
   │  stdio NDJSON（内部私有通道）
   ▼
Python worker（src/tc/plugin/worker.py，包 AsyncThirdChair）
```

**为什么中间是 stdio 不是 HTTP**：
本机端口任何进程都能连，而这个进程握着全部记忆。
stdio 不占端口，进程死了管道就关，宿主立刻知道。

---

## 跑起来

需要 **Node ≥ 22.6**（22.6+ 起可以原生运行 TypeScript，24 起默认开启）。

```bash
cd backend

# 1. 先决条件：Python 侧能跑
cd .. && python -m tc.tools.selfcheck --root .

# 2. 起服务（用 mock 端点，不花模型钱）
cd backend
TC_MOCK=1 node src/server.ts

# 3. 握手
curl http://127.0.0.1:<端口>/v1/health -H "Authorization: Bearer <令牌>"
```

### 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `TC_HOST` | `127.0.0.1` | 只绑回环。**不要**改成 0.0.0.0 |
| `TC_PORT` | `0` | 0 = 系统分配随机端口 |
| `TC_API_TOKEN` | 随机生成 | 请求令牌。每次请求都要带 |
| `TC_PYTHON` | `python` | Python 可执行文件 |
| `TC_ROOT` | 当前目录 | 项目根（Python 按它解析 memories/ state/） |
| `TC_MOCK` | `false` | 用 mock 端点 |
| `TC_CONCURRENCY` | `4` | 引擎并发上限 |
| `TC_REQUEST_TIMEOUT_MS` | `180000` | 单请求超时 |
| `TC_LOG_LEVEL` | `info` | debug / info / warn / error / silent |

**令牌是必须的**：本地端口是任何本机进程都能连的，
而这个进程握着你的全部记忆（`docs/plugin-api.md` 11.5 第 3 条）。

---

## 测试

```bash
cd backend
node --test --experimental-test-isolation=none "test/*.test.ts"
```

三层：

| 文件 | 测什么 |
|---|---|
| `contract-sync.test.ts` | backend 里的契约副本与 `docs/contract/` 一致 |
| `validate.test.ts` | 契约校验器本身对不对 |
| `e2e.test.ts` | 真起服务、真起 Python worker、打全部 7 个端点 |

`e2e.test.ts` 需要能 spawn 子进程。
某些沙箱环境会拦掉 `child_process.spawn`——那就跑不通这一层。

---

## 端点

契约里的 7 个端点 + 调用链：

| 端点 | 做什么 |
|---|---|
| `POST /v1/chat` | 一次陪伴对话。返回 `cards`（待确认卡片）和 `cited`（引用了哪几条记忆） |
| `POST /v1/chat/stream` | 同上，流式（NDJSON） |
| `POST /v1/confirm` | 卡片回执：`{ id, action: "confirm"\|"decline", values: {...} }` |
| `GET /v1/memory/diary` | 我确认过的记录 |
| `GET /v1/memory/list` | 当前可见的记忆 |
| `POST /v1/translate` | 冲突翻译 |
| `GET /v1/health` | 版本握手 |
| `GET /v1/trace/{trace_id}` | **完整调用链**：每轮的 AI 思考 / 输出 / 工具、上下文预计、token 与费用 |

### 卡片

`ChatReply.cards[]` 是通用卡片，宿主按同一套组件渲染：

```json
{
  "id": "card_xxx",
  "type": "memory" | "hint",
  "fields":  [ { "key", "label", "value", "editable", "options" } ],
  "actions": [ { "id", "label", "primary", "executes" } ]
}
```

- `memory` 卡 → 确认后落盘（层由 AI 侧的门禁裁决）
- `hint` 卡 → 确认后**两件事**：写本地的转达账本 + 投递到对方的提示池
- `executes=false` 的动作只是「不执行」，宿主做成次要样式
- 加新卡型（日程 / 共享定位请求 / 约会邀请）**契约和宿主都不用改**

### 调用链

`GET /v1/trace/{trace_id}`：

```json
{
  "rounds": [ { "index", "thinking", "output", "tools", "usage" } ],
  "context": { "tokens", "turns" },
  "totals": { "prompt_tokens", "completion_tokens", "cache_hit_tokens",
              "calls", "cost_usd", "priced" }
}
```

- `thinking` 是推理模型的思维链；非推理模型是空串
- `priced=false` 表示**没配模型价格**——宿主显示「未配置价格」，
  不要显示一个假的 $0.00。价格表在 `config.toml` 的 `[pricing]` 段
- **系统提示词不在这里**（那是产品资产，不给看）；
  可编辑的那部分（性格提示词、用户画像）走另外的端点

## 目录

```
backend/
├─ contract/
│  └─ tc-api-v1.schema.json   ← docs/contract 的副本（改契约要同步）
├─ src/
│  ├─ server.ts               ← 入口：装配 + 生命周期
│  ├─ config.ts               ← 只从环境变量读
│  ├─ router.ts               ← 七个端点（只做转换，不做业务）
│  ├─ auth.ts                 ← 令牌
│  ├─ trace.ts                ← trace_id
│  ├─ log.ts                  ← 结构化日志（不记对话正文）
│  ├─ contract/
│  │  ├─ schema.ts            ← 从 schema 抽端点表
│  │  ├─ validate.ts          ← JSON Schema 子集校验器
│  │  ├─ types.ts             ← 契约的 TS 形状
│  │  └─ errors.ts            ← 错误码映射
│  └─ worker/
│     ├─ client.ts            ← stdio NDJSON 客户端
│     └─ supervisor.ts        ← 拉起 / 探活 / 退避重启
├─ test/
└─ tools/sync-contract.mjs
```

**零运行时依赖**——只用 Node 内置模块。
和仓库「只硬依赖 numpy」的克制风格一致。

---

## 改契约了怎么办

1. 改 `docs/contract/tc-api-v1.schema.json`
2. `cd backend && npm run sync:contract`
3. `node --test --experimental-test-isolation=none "test/*.test.ts"`

忘了第 2 步，`contract-sync.test.ts` 会红。

**契约发布后不改 v1**：新增能力只往后加。

---

## 已知的边界

- **`pending` 卡片在进程内存里**。Python 进程重启，待确认的卡片就没了。
  （要持久化是下一期的事。）
- **契约只覆盖 7 个端点**。关系绑定、记忆检索、性格、主动消息、
  提示池、图片、观察模式都**还没有契约**。
  见根目录 README 的功能模块清单。
- **`/v1/chat/stream` 的响应 schema 是 NDJSON**（每行一个 StreamEvent），
  不是普通 JSON。校验器按行校验。
- **错误响应没有契约**。目前用 `{error_code, error_detail, trace_id}`，
  复用了 ChatReply 里的字段名。补进契约是下一期的事。
