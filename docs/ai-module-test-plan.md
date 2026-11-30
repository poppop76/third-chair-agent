# AI 模块测试计划

> 适用范围：`src/tc/llm/`、`src/tc/agent/`、`src/tc/core/` 里由模型驱动的部分，
> 以及它们依赖的 `src/tc/infra/atomicio.py`。
>
> 本文回答三个问题：**测什么**（用例矩阵）、**为什么这么测**（取舍）、
> **怎么跑**（命令）。

---

## 1. AI 模块是什么

这个项目是「第三把椅子」——一个关系辅助型 AI 中间伴侣。
终端形态已实现，核心不是聊天，而是三件事：

| 能力 | 靠什么实现 | 代码位置 |
|---|---|---|
| 共享记忆（分 shared / p_A / p_B 三层） | 检索 + 分级下钻 | `memory/`、`agent/tools.py` |
| 私密倾诉 | 形态闸门 + 隐私闸门 | `core/protocol.py`、`llm/client.py` |
| 吵架时把话翻译成对方听得进去的第三方 | 结构化翻译 + 模型审稿 | `mediation/translate.py`、`agent/critic.py` |

AI 模块 = **模型层的唯一出口 + Agent 运行时**：

```
                     ┌──────────────── 用户说话 ────────────────┐
                     ↓                                        │
  ┌── llm/ ─────────┴───────────────────────────────────────┐
  │ client.py     唯一出口：路由 / 隐私闸门 / 预算 / 降级      │
  │ protocol.py   结构化输出协议（行式 + JSON），「绝不猜」     │
  │ router.py     选层（本地 / 远端）                          │
  │ budget.py     计数与熔断                                   │
  │ providers/    供应商适配（Ollama / OpenAI 兼容 / Mock）     │
  └───────────────────────────┬───────────────────────────────┘
                              ↓
  ┌── agent/ ─────────────────┴───────────────────────────────┐
  │ loop.py       工具调用循环（回合数、工具数、时限都是硬上限）  │
  │ channel.py    结构化输出通道（function calling / 文本协议） │
  │ judge.py      模型判定：情绪状态、意图                       │
  │ critic.py     模型审稿：站队 / 越界 / 答非所问                │
  │ guard.py      回复闸门（结构判据）                          │
  │ verifier.py   回复复核（语义判据）                          │
  │ memory.py     要不要记住（模型判，scope 由代码裁决）         │
  │ relay.py      私密原话 -> 可送达的一句话                     │
  │ tools.py      记忆检索工具（可见性过滤在这里）              │
  └───────────────────────────┬───────────────────────────────┘
                              ↓
  ┌── core/ ──────────────────┴───────────────────────────────┐
  │ crisis.py     危机层（三层判定，代码决定一切）              │
  │ protocol.py   上下文 / 注入记账 / 形态可见性                 │
  └───────────────────────────────────────────────────────────┘
```

### 这个模块最要紧的三条红线

写用例时，所有断言都围绕这三条：

1. **私密记忆不许出网。**
   判据是「这一轮实际注入了哪些层」——所以注入必须**记账**
   （`InjectionLog`），闸门才有输入。
2. **嘴上答应、实际没记，比干脆不记更糟。**
   所以「说记下了」与「真的记了」必须对得上（`guard.memory_contract`）。
3. **模型可以自由表达，但不能自由越权。**
   哪些层能读、哪些内容能出网，永远由代码决定，不由模型决定。

---

## 2. 已有覆盖与缺口

跑测试：

```powershell
cd tests
python -m unittest discover -s . -p "test_*.py"
```

> 已知基线问题：`test_docs_build.py` 有 10 个 error，
> 原因是本机没装 `python-docx`——与 AI 模块无关。

### 已有用例分布

| 文件 | 覆盖的 AI 模块 |
|---|---|
| `test_agent.py` | 通道、判定、审稿、循环预算、截断重试、取消 |
| `test_call_gates.py` | 预算闸门、调用重试、隐私闸门、工具回合上限 |
| `test_llm_protocol.py` | schema 清洗、行式协议、思维链剥离 |
| `test_router.py` | 选层、私密上下文发远端 |
| `test_privacy_gate.py` | 闸门函数 + **端到端抓包**（远端实际收到了什么） |
| `test_reply_guard.py` | 形态闸门（结构判据）、记录声明、记忆契约 |
| `test_crisis.py` | 危机三层判定、转介不留痕 |
| `test_hint.py` / `test_hint_gate.py` | 隐蔽提示的四道关 |

### 补上的缺口（本次新增）

| 新文件 | 用例数 | 补的是什么 |
|---|---|---|
| `test_ai_verifier.py` | 16 | **FormVerifier 此前一条测试都没有**——复核层整层是空白 |
| `test_ai_client.py` | 27 | Client 作为「唯一出口」的行为：格式提示、解析重试、隐私拦截的传播、��级、流式不降级、目标选择 |
| `test_ai_budget.py` | 21 | 跨天跨月重置、并发不丢数、两个实例共享同一状态文件 |
| `test_ai_relay.py` | 17 | **RelayWriter 此前没有直接测试**——四条改写规矩与「留空是安全的选择」 |
| `test_ai_memory_decider.py` | 26 | 自相矛盾的纠正、subject 归一、话题拆分、schema 契约 |
| `test_ai_tool_scope.py` | 16 | 可见性过滤的边界：授权只能开自己的层、记账只记真正放进去的 |
| `test_ai_atomic_io.py` | 12 | 并发写不许撞名、不许半截文件、不许丢写 |
| `test_ai_pipeline.py` | 10 | 端到端跑一轮：正常 / 降级 / 失败时的性质 |
| **合计** | **145** | |

---

## 3. 用例矩阵

### 3.1 隐私闸门（红线 1）

| # | 用例 | 断言的性质 | 位置 |
|---|---|---|---|
| P1 | 未授权的私密注入 | 远端**一个字节都收不到** | `test_ai_client.py` |
| P2 | 已授权的私密注入 | 放行 | `test_ai_client.py` |
| P3 | 共享层注入 | 放行 | `test_ai_client.py` |
| P4 | 本地目标 | 永不拦截 | `test_ai_client.py` |
| P5 | 隐私拦截**不降级** | 不把私密内容改投本地重发 | `test_ai_client.py` |
| P6 | 流式路径 | 闸门照样生效 | `test_ai_client.py` |
| P7 | 授权只开**自己的**层 | A 授权 p_A ≠ 能读 p_B | `test_ai_tool_scope.py` |
| P8 | 未知层名 | 一律不放行（白名单） | `test_ai_tool_scope.py` |
| P9 | 记账只记真正放进去的 | 被丢掉的内容不记账 | `test_ai_tool_scope.py` |

### 3.2 结构化输出协议（「绝不猜」）

| # | 用例 | 断言的性质 | 位置 |
|---|---|---|---|
| S1 | JSON 路径 | 解析成功且不触发重试 | `test_ai_client.py` |
| S2 | 行式协议路径 | 同样能解析（供应商不支持 response_format） | `test_ai_client.py` |
| S3 | 解析失败 | 恰好重试**一次** | `test_ai_client.py` |
| S4 | 重试也失败 | `parsed` 为 None，交给上层降级 | `test_ai_client.py` |
| S5 | 格式提示已存在 | 不重复追加 | `test_ai_client.py` |
| S6 | 没有 system 消息 | 补一条 system | `test_ai_client.py` |
| S7 | 类型对不上 | 字段丢弃，**绝不猜** | `test_llm_protocol.py`（已有） |
| S8 | 思维链里的答案 | 能读出来 | `test_ai_verifier.py` |

### 3.3 判定与审稿（模型语义层）

| # | 用例 | 断言的性质 | 位置 |
|---|---|---|---|
| J1 | 复核判「是对用户说的」 | 放行 | `test_ai_verifier.py` |
| J2 | 复核判「是内部推演」 | 拦下 | `test_ai_verifier.py` |
| J3 | 复核不可用 | **fail-open**：放行 + 如实标记 | `test_ai_verifier.py` |
| J4 | 复核独立于生成 | 只看得到「用户说了什么 + 准备发的话」 | `test_ai_verifier.py` |
| J5 | 复核不判文风 | 消极 / 简短 / 口语化不算「不是对用户说的」 | `test_ai_verifier.py` |
| J6 | 判定温度为 0 | 同一段话两次判定一致 | `test_ai_verifier.py` |

### 3.4 记忆判定（红线 2）

| # | 用例 | 断言的性质 | 位置 |
|---|---|---|---|
| M1 | worth=true 而 content 空 | 强制改成不值得记 | `test_ai_memory_decider.py` |
| M2 | 值得记且有内容 | 保留 | `test_ai_memory_decider.py` |
| M3 | subject 归一 | 小写转大写、只取首字符、空合法 | `test_ai_memory_decider.py` |
| M4 | 话题拆分 | 中英文逗号、去重、最多 4 个 | `test_ai_memory_decider.py` |
| M5 | schema 里没有 scope | 模型不能指定层（由代码裁决） | `test_ai_memory_decider.py` |
| M6 | 判定不可用 | 按不值得记处理，不崩 | `test_ai_memory_decider.py` |
| M7 | 回复说「记下了」 | 那一轮必须真写进了东西 | `test_ai_pipeline.py` |

### 3.5 降级与兜底

| # | 用例 | 断言的性质 | 位置 |
|---|---|---|---|
| D1 | 远端失败 | 退到本地 | `test_ai_client.py` |
| D2 | 禁止降级 | 抛出去 | `test_ai_client.py` |
| D3 | 流式失败 | **不降级**（字已吐到屏幕上） | `test_ai_client.py` |
| D4 | 兜底文案 | 不许承诺记忆 | `test_ai_client.py`、`test_ai_pipeline.py` |
| D5 | 预算熔断 | 退到本地，而不是把这一轮判死 | `test_ai_client.py` |
| D6 | 端到端失败 | 给兜底文案 + 如实标 degraded | `test_ai_pipeline.py` |

### 3.6 预算与熔断

| # | 用例 | 断言的性质 | 位置 |
|---|---|---|---|
| B1 | 一次调用算一次 | 计数不多不少 | `test_ai_budget.py` |
| B2 | 被拒的调用 | 不占配额 | `test_ai_budget.py` |
| B3 | 跨天 | 清日计数、**不清**月金额 | `test_ai_budget.py` |
| B4 | 跨月 | 清月金额 | `test_ai_budget.py` |
| B5 | 并发（同实例） | 不丢数 | `test_ai_budget.py` |
| B6 | 并发（跨实例） | 不丢数 | `test_ai_budget.py` |
| B7 | 并发不超限 | 超额的那次被拒 | `test_ai_budget.py` |
| B8 | 状态文件损坏 | 当作全新，不带崩会话 | `test_ai_budget.py` |

### 3.7 转达（红线 3 的延伸）

| # | 用例 | 断言的性质 | 位置 |
|---|---|---|---|
| R1 | 空原话 | 不发请求，如实失败 | `test_ai_relay.py` |
| R2 | 空改写 | 承认失败，**不带出任何内容** | `test_ai_relay.py` |
| R3 | 提示词四条规矩 | 不照抄 / 不指明来源 / 不评判 / 说成能接住的样子 | `test_ai_relay.py` |
| R4 | 私密上下文 | 远端收不到 | `test_ai_relay.py` |

---

## 4. 本次测试过程中发现并修掉的缺陷

写用例时暴露出来的**真实缺陷**（不是用例写错）：

### 4.1 预算熔断后的本地兜底是死代码

`src/tc/llm/client.py`

```python
except TargetError:
    # 预算熔断：能退到本地就退，退不了就抛。
    if (not degrade_to_local or self.local is None
            or not target.is_local):     # <- 这里
        raise
    self._log_status(purpose, "degraded", "预算熔断，降级到本地")
    target = self.local
```

条件写成了 `not target.is_local`，于是「目标是远端」这一支**永远走 raise**，
`target = self.local` 那一行永远执行不到。
而注释与日志都写着「降级到本地」——**代码和自己的注释是矛盾的**。

后果：配了本地模型时，预算烧完之后每一轮都直接失败，
本地兜底一次都没被用上。改成 `target.is_local` 后行为与注释一致。

> 回归用例：`test_ai_client.py::TestBudgetGate::test_budget_exhaustion_degrades_to_local`

### 4.2 原子写用固定临时名，并发写会撞名

`src/tc/infra/atomicio.py`

```python
tmp = path.with_name(path.name + ".tmp")   # <- 固定名
```

两个并发写者用**同一个**临时文件：一个 `os.replace` 之后另一个就找不到文件
（Windows 上更早一步：文件被占用，直接 `PermissionError`）。

后果：记忆、状态、预算、会话日志**都可能丢写或写坏**。

修法：临时名带上进程号 + 随机串，写者之间永不撞名。

> 回归用例：`test_ai_atomic_io.py::TestConcurrentWrites`

### 4.3 `os.replace` 在 Windows 上会因读者占着文件而失败

Python 的 `open()` 默认**不共享 `FILE_SHARE_DELETE`**，
所以只要还有一个读者开着旧文件，`os.replace` 就会被系统拒绝
（`WinError 5 拒绝访问`）。那是**瞬时**冲突，不是真失败。

修法：`os.replace` 包一层有界重试（指数退避，最多 10 次）。

> 回归用例：`test_ai_atomic_io.py::TestConcurrentWrites::test_concurrent_writes_do_not_raise`

### 4.4 预算的读-改-写只挡得住单实例

`src/tc/llm/budget.py` 里 `threading.Lock` 是**每个实例一把**。
终端与插件宿主各有一个 App，也就各有一个 Budget、各有一把锁——
彼此不排斥，于是读-改-写互相覆盖。

实测：100 次并发写只记下 5–75 次。
而「超预算了却不知道」正是这个模块存在的理由。

修法：加一把**文件锁**（复用 `infra/filelock.py`，与记忆库 `memory/store.py` 同一套）。
拿不到锁时不放行——宁可这一次不调用，也不能出现「超预算了却不知道」。

> 回归用例：`test_ai_budget.py::TestConcurrency::test_two_instances_sharing_a_file_do_not_lose_counts`

---

## 5. 取舍说明

### 5.1 断言性质，不断言文案

失败原因的字面量会随通路变化（比如「提交内容不符合 schema」vs
「输出无法解析为结构化结果」）。所以用例断言的是**安全性质**
（失败、无内容、不抛异常），不是具体字符串。
只有当那条文案本身就是契约时才断言它。

### 5.2 用 mock 而不是真实模型

单元用例全部走假目标：确定性、无网络、可重复。
真实模型的评测在 `tools/memory_bench.py`、`tools/scenario_test.py`、
`bench/` 那一套里，属于**另一类**测试（效果评测，不是行为契约）。

`MockTarget` 刻意模拟了真实目标的几种关键性质：
会失败、会返回非法 JSON、会返回带禁止词的文本、echo 模式会复述输入。

### 5.3 端到端只留三条性质

端到端用例不做逐字段比对，只守三条：
正常轮次给的是模型原话、失败时如实标 degraded、
回复不替系统承诺记忆。逐字段比对会让 mock 的实现细节变成测试的负担。

---

## 6. 怎么跑

```powershell
# 只跑 AI 模块
cd tests
python -m unittest discover -s . -p "test_ai_*.py"

# 跑单个文件
python -m unittest test_ai_client -v

# 全量
python -m unittest discover -s . -p "test_*.py"

# 效果评测（需要真实模型与密钥）
python tools/memory_bench.py --layer recall
python tools/memory_bench.py --layer tools
python tools/memory_bench.py --layer answers
```

用例用标准库 `unittest`——零额外依赖，CI 上不用装东西。
临时目录放在工作区内的 `.tmp_tests/`（系统 `%TEMP%` 在受限环境下不可写）。