# 第三把椅子 · 插件化 API 契约

> 版本 v1.0 · 对应 `tc.plugin` v0.3.0
> 这份文档是**公开契约**。里面的类名、参数名、返回字段就是宿主项目依赖的东西，
> 改动它们等于破坏兼容；新增能力只往后加，不改已有形状。

---

## 1. 这是什么

`tc.plugin` 把「第三把椅子」整套产品能力（陪伴对话、冲突翻译、分层记忆、
门控主动消息、模型审稿）封装成一个**可以塞进任何宿主项目的库**。

它不是：

- 不是 SDK 包装层（底层引擎还是原来那套，没有另起炉灶）；
- 不是框架（不引入 LangChain / LlamaIndex 之类的东西，也不要求宿主引入它们）；
- 不是「把整个项目塞进去」——宿主只需要引用一个包。

它**是**：

- 一层稳定的外观（facade）：把引擎的对象图藏起来，只暴露几组能力入口；
- 一层可替换的接缝：模型端点、存储、时钟都能换；
- 一层可验证的边界：隐私隔离、调解硬门这些红线在插件层同样成立。

---

## 2. 三十秒上手

```python
from pathlib import Path
from tc.plugin import ThirdChair, openai_compatible

chair = ThirdChair(
    provider=openai_compatible(
        base_url="https://api.minimaxi.com/v1",
        model="MiniMax-M2.7-highspeed",
        api_key=MY_API_KEY,          # 密钥从宿主自己的密钥管理里取
    ),
    root=Path("./data"),             # 记忆落在这里；不给就用内存存储
)

reply = chair.chat("今天做了红烧肉")
print(reply.text)                    # 一段陪伴式回应

result = chair.translate(
    a_said="你每次都说下次，结果呢。",
    b_said="我最近真的很忙，不是不想回你。",
)
print(result.for_user("A"))          # 给 A 看的那一份
```

接进一个 Web 后端：

```python
from tc.plugin import AsyncThirdChair

chair = AsyncThirdChair.create(
    provider=openai_compatible(base_url=..., model=..., api_key=...),
    root=Path("./data"),
)
reply = await chair.chat("今天做了红烧肉")
```

---

## 2.5  终端是这个插件的第一个用户

这不是修辞——宿主应用**只调用本文件列出的公开 API**，
不直接碰引擎内部（`orchestrator` / `mediation` / `memory` / `proactive`）。
项目自己的 `tc/app.py` 也从「自己装配一套引擎」改成了
「读 config.toml → 构造一个 `ThirdChair`」。

为什么值得这么做：

- **能力只有一份实现。** 终端与插件各写一遍，
  迟早会在某一边修好、另一边还坏着。
  本项目已经吃过一次亏：调解状态机少一步 `TRANSLATED`，
  终端那侧的翻译正文就一次都没显示出来。
- **终端验证的就是插件用户拿到的东西。** 终端跑通了，插件才算跑通；
  不需要再问「终端能跑是不是就等于插件能跑」。
- **不靠自觉，靠守卫。** 开发仓库的测试里有三条用例扫源码：
  终端只许 import `app` / `config` / `plugin`；
  终端不许出现 `app.orchestrator` 这类属性访问；
  `App` 不许自己 `new` `Orchestrator` / `Client` / `VectorIndex` 等引擎对象。

---

## 3. 装进宿主项目：为什么不用改核心代码

宿主项目要做的只有三件事：

| 宿主要做的事 | 插件给的接口 |
|---|---|
| 决定用哪个模型 | `provider=` / `target=` / `local=` + `remote=` |
| 决定记忆存在哪 | `root=` / `storage=` |
| 在自己的流程里调用能力 | `chair.chat()` / `chair.translate()` / `chair.memory.*` … |

宿主项目的**核心代码不需要改**：AI 只是一个被调用的对象，
不是一条被侵入的业务链路。所有跨层约束（私密不外泄、翻译前必须收齐陈述）
都由插件内部保证，宿主不需要、也不应该重复实现。

---

## 4. 公开 API

### 4.1 入口

| 名字 | 说明 |
|---|---|
| `ThirdChair` | 同步外观。所有能力的主入口。 |
| `AsyncThirdChair` | 异步外观。方法与同步版一一对应，返回 awaitable。 |

### 4.2 能力

| 方法 | 作用 | 备注 |
|---|---|---|
| `chair.chat(message, *, user=None, mode=None, history=None)` | 一次陪伴对话 | 返回 `ChatReply` |
| `chair.confirm(pending, *, confirmed=True)` | 确认/拒绝待写入的记忆 | 层由门禁裁决，不由调用方决定 |
| `chair.translate(a_said, b_said, *, user="A")` | 冲突翻译 | 返回 `TranslationResult` |
| `chair.critique_reply(user_message, reply, *, mood)` | 审一段陪伴回复 | 返回 `CritiqueResult` |
| `chair.critique(system, payload)` | 通用审稿 | 返回 `CritiqueResult` |
| `chair.memory.*` | 记忆能力 | 见 4.3 |
| `chair.relation_status()` | 关系绑定状态 | 宿主据此显示「邀请 TA」还是「已绑定」 |
| `chair.invite_peer()` | 生成邀请码 + 二维码内容 | 见 4.2e |
| `chair.join_by_code(code)` | 对方那一步：发起绑定 | 见 4.2e |
| `chair.confirm_peer()` | 我方确认 -> 绑定成立 | 见 4.2e |
| `chair.reject_peer()` | 拒绝绑定请求 | |
| `chair.unbind_peer()` | 解除绑定 | **不删记忆** |
| `chair.upload_image(data, ...)` | 上传图片 | 已缩放、已剥 EXIF；见 4.2f |
| `chair.mediation.*` | 调解会话 | 见 4.4 |
| `chair.proactive.*` | 门控主动消息 | 见 4.5 |
| `chair.persona` | 当前用户的性格 | 返回 `Personality` |
| `chair.set_persona(key, *, user=None)` | 切换性格 | 认不出的 key 抛 `KeyError` |
| `chair.list_personas()` | 全部可选性格 | 返回元组 |
| `chair.drain()` | 取走引擎排队的输出块 | 队列有界（只留最近 32 块），长驻进程不会因为它涨内存 |
| `chair.sync()` | 重建派生索引 | 文件后端才需要 |
| `chair.close()` | 释放资源 | 建议用 `with` 或 `async with` |

### 4.2b 唤起：@它的名字

在群聊里 AI 是**在场**的一个角色，不是唯一对话方。于是有两种状态必须分清：

| 状态 | 判定 | AI 该做什么 |
|---|---|---|
| **被唤起** | 消息里有 `@<名字>` | 回应 |
| **在场** | 没有 `@` | **不插话** |

判定在**代码**里做，不交给模型——「模型看到了但忍住不说」不可靠，
「模型没看到但说了」更糟。

```python
chair = ThirdChair(provider=..., name="第三把椅子", aliases=("小椅",))

chair.is_addressed("@第三把椅子 今天做了红烧肉")   # True
chair.is_addressed("今天做了红烧肉")                # False

reply = chair.observe("@第三把椅子 在吗")          # ChatReply
chair.observe("在吗")                              # None —— 不该插话
```

`observe()` 是群聊场景的入口：没被 @ 到就返回 `None`，
宿主把它当成「这条不用回应」处理。

`chat()` 仍然是无条件回应的入口（终端、私聊场景），
但它会**自动剥掉称呼**——模型不该看到「@第三把椅子」这几个字。

#### 判定规则

| 规则 | 为什么 |
|---|---|
| 名字前不能是词字符 | 否则 `abc@第三把椅子`（邮箱）会误命中 |
| 名字后不能是词字符 | 否则 `@第三把椅子们` 会命中「第三把椅子」——中文没有词边界 |
| 只认前缀 + 完整名字 | 否则 `@三把椅子` 也命中，唤起变得不可预测 |
| 名字内部允许空格 | 「第三 把椅子」是排版差异，不是另一个名字 |

中文的「词字符」不能只用 `isalnum()` 判断——「椅」不是字母，
要单独判 CJK 码位。

#### 唤起之后的三条指令

`chair.dispatch(text)` 识别跟在称呼后面的三个指令，其余按闲聊处理：

| 指令 | 行为 |
|---|---|
| `记一下 / 记下 / 记住 <内容>` | 显式写入一条记忆 |
| `忘一下 / 删掉 / 忘记 <内容>` | 显式删除一条记忆（按内容找，不要求用户知道 id） |
| `翻译` | 翻译当前调解会话 |

「记一下」里，**用户已经替你做完了确认**这一步；
但「这条属于什么类型、是关于谁的」仍由模型判，
**写到哪一层仍由门禁裁决**：

```
@第三把椅子 记一下 11 月 20 号一起去看展   -> 约定 -> shared
@第三把椅子 记一下 我在考虑要不要换工作     -> 情绪 -> p_A
```

命令面故意很窄：误触发一次「记一下」就把闲聊写进记忆了。

### 4.2c 性格 `chair.persona`

AI 的说话方式可以按用户口味切。宿主项目里可以直接切，
也可以把它接到自己的设置页上。

```python
chair.list_personas()            # 全部预设
chair.persona                   # 当前性格
chair.set_persona("gentle")      # 切；认不出的 key 抛 KeyError
chair.set_persona("cold", user="B")   # 按用户分别记
```

**内置四种**：`default`（无风格）/ `cold` 冷酷 / `gentle` 温柔体贴 /
`energetic` 元气活泼。

**性格是行为，不只是措辞。**每个预设同时改五样东西：

| 维度 | 落在哪里 |
|---|---|
| 措辞与口吻 | 系统提示（`apply_to_prompt`） |
| 回复句数上限 | submit 工具的 schema 字段描述（`apply_to_schema`） |
| 能否追问 / 用不用 emoji | 系统提示 |
| 主动消息的活跃度 | 门控的分量计算（`proactive_mult`） |
| **边界（guard）** | 系统提示（+ 可选的出口审稿闸门） |

只改措辞不改行为的性格开关是假的——
「温柔体贴」和「元气活泼」如果只差用词，回复几乎一样，用户会直接把这功能关掉。

### 出口审稿闸门（扩展点，当前预设不启用）

`Personality.sharp = True` 的性格，其回复在出口处会多走一道独立审稿
（`orchestrator._guard_sharp`）：模型按性格自己的 `guard` 边界逐条查，
有 blocking 级问题就就地改写（保留语气），改不了才换成固定的收手话。

**为什么现在不用**：出口审稿与流式输出互斥——审稿没过就不能发，
而流式一旦发出就撤不回。v4.4 因此下线了毒舌与腹黑，
让所有性格都能真流式。

**机制保留**：它是「边界可执行化」的基础设施，宿主自定义性格可以直接启用：

```python
from tc.personality import BY_KEY, get, with_persona

custom = with_persona(get("gentle"), key="my_sharp", sharp=True,
                      guard="不拿创伤开玩笑；用户撑不住时收起刺。")
BY_KEY[custom.key] = custom      # 注册后 set_persona 才找得到
chair.set_persona("my_sharp")
```

### 其它

**按用户存。**性格写进状态存储（`state/users/<用户>.json` 的 `persona` 字段），
进程重启还在，A 和 B 可以是不同性格。

**认不出的 key 抛 `KeyError`，不静默退回默认。**
静默退回是最阴的一种 bug：用户以为切了，其实没切，
然后得出「性格开关没用」的错误结论。

**旧版性格名自动映射**（`warm` → `gentle` 等），升级无感。
已下线的性格（`sharp` / `scheming`）映射回默认——它们是撤回，不是改名。

宿主如果想加自己的性格，直接改 `src/tc/personality.py` 里的 `ALL` 元组，
或者用 `with_persona(base, **kw)` 派生一个。
新增预设时记得同时给 `max_sentences` / `ask_followup` / `emoji` /
`proactive_mult` / `guard` 定值——
只写 `tone` 的话，这个性格和 `default` 几乎没区别。
### 4.2e 关系匹配绑定 `chair.invite_peer` 等

两个伴侣之间靠**邀请码或二维码**连上，不需要任何一方在界面上选
「我是 A 方还是 B 方」。

```python
# 我这边：生成邀请
info = chair.invite_peer()
info["code"]        # "YZYNSUTN"          —— 微信里发这串字
info["uri"]         # "thirdchair://join?code=YZYNSUTN"  —— 二维码里放这个
info["expires_at"]  # 过期时刻

# 对方那边：输入/扫码后发起绑定
chair.join_by_code(code)

# 我这边：确认（**必须双方确认**，否则任何人都能冒充 TA）
chair.confirm_peer()
```

| 方法 | 作用 | 返回 |
|---|---|---|
| `relation_status()` | 当前状态、成员标识、对方标识、关系 id | `dict` |
| `invite_peer(ttl_s=0)` | 生成邀请码与二维码内容 | `dict` |
| `join_by_code(code)` | 发起绑定 | `dict`（`ok` 与 `message`） |
| `confirm_peer()` | 确认 -> 绑定成立 | `dict` |
| `reject_peer()` | 拒绝 | `dict` |
| `unbind_peer()` | 解绑（**不删记忆**） | `dict` |

邀请码明文**不落盘**（状态文件里只存摘要），
默认 24 小时过期，同机尝试 10 次后作废。
详见 [relation-binding.md](relation-binding.md)。

### 4.2f 图片 `chair.upload_image`

```python
item = chair.upload_image(data, filename="a.png", mime="image/png",
                           caption="她发的猫")
reply = chair.chat("你看看这张图", image_ids=[item.id])
```

- 原图留在本机（**永不外发**），送模型的是**另一份**：
  长边 ≤ 1024、JPEG q80、**EXIF（含 GPS）全部剥掉**。
- `image_ids` 里的图会作为多模态 part 进这一轮的消息。
- 支持视觉的模型才看得见（实测 `deepseek-flash` 支持，
  `deepseek-chat` / `deepseek-v4-pro` 不支持）。
- 策略依据见 [media-strategy.md](media-strategy.md)。

### 4.2d 会话与对话历史 `chair.log`

AI 在终端里记得你刚才说了什么——这一段对话会带着走。
宿主项目可以直接用这一套，也可以自己管历史、自己传给 `chat(history=...)`。

```python
chair.current_session()                  # 当前会话 id（跨进程保留）
chair.new_session(sid=None)             # 新建并切过去，返回新 id
chair.list_sessions()                   # [{id, turns, started_at, updated_at}]
chair.resume_session(sid)               # 切回某个会话
chair.history(session_id=None, mode=None, limit=None)   # 读对话记录
chair.log.append_turn(sid, user_text, ai_text, mode="chat")   # 记一轮
chair.log.context(sid, mode="chat", turns=6)   # 给模型当上下文的消息列表
```

**对话历史和记忆层是两回事。**

| | 对话历史 | 记忆层（`chair.memory`） |
|---|---|---|
| 是什么 | 这一路说过的话 | 值得长期记住的事 |
| 范围 | 只在本会话内 | 跨会话 |
| 谁决定写 | 每一轮都写 | 门禁裁决（模型只建议，代码决定写不写、写到哪层） |

如果对话历史也进记忆层，记忆层会积累一堆「他说他今天很累」这种没价值的转述，
越滚越脏，还会稀释真正重要的记忆。

**私密倾诉不会漏进普通对话。**每一轮记录带 `mode` 标记，
喂给模型时只取当前 `mode` 的记录——
所以私密倾诉模式说的话，切回普通对话时不会出现在上下文里。
判断依据是**那一轮的 mode**，不是消息内容本身。

**落盘**：`state/sessions/<sid>.jsonl`，一行一条，追加写——崩了最多丢最后一行；
残行会被跳过（崩在写入中途的那行是坏的，但不该让整个历史读不出来）。
当前会话记在 `state/current_session.txt`，跨进程保留。

> 上下文窗口目前喂最近 6 轮。
> 要更多轮、或做滚动摘要压缩，是立项书第 13 章 P4 的事——
> 那时候这里会换成按预算裁剪 + 摘要，接口不变。
### 4.3 记忆 `chair.memory`

| 方法 | 说明 |
|---|---|
| `remember(text, *, fact_type, subject, promote, confirmed, user, mode)` | 按门禁写入。层由代码裁决。 |
| `write(scope, text, *, fact_type)` | 显式写进 `shared` / `p_A` / `p_B`。宿主已替用户做完决定时用。 |
| `search(query, *, user, mode, top_k)` | 检索。**只会**返回当前形态允许读取的层。 |
| `list(*, user, mode)` | 列出当前形态可见的全部记忆。 |
| `shared()` | 共享层的全部记忆。 |
| `forget(content_hash, scope=None)` | 按内容哈希删除。 |

### 记忆条目的时间与频次（v4.7）

返回的 `MemoryItem` 多带五个字段：

| 字段 | 含义 |
|---|---|
| `mentions` | 被提起过几次（重复陈述会**折叠**成一条并计数） |
| `mentioned_at` | 每次提起的时间列表 |
| `created_at` | 第一次记下来的时间 |
| `last_updated` | 最后一次被提起的时间 |
| `topic` | 话题标签 |

**为什么需要**：实测「同一条内容隔 10 天说了 3 次」时，
召回 3 条 score 完全相同、没有日期没有次数——
模型拿到的是三行一模一样的话，
既说不出「你上周也说过」，也看不出「周一累 → 周五好了」的变化。
带上日期与次数之后，它才能说出
「你 3 月 1 号、11 号都提过这事」。

**折叠的语义**：同一层里 `content_hash` 相同的内容**不再新建文件**，
而是给原条目加一次提及。所以「提过三次」是一条记忆，不是三条。
「我最近很累」和「这阵子挺累的」是**不同的**内容，各存各的——
它们靠时间邻展开关联，不靠合并。

```python
hits = chair.memory.search("我最近很累", user="A")
for h in hits:
    print(h.mentions, h.mentioned_at, h.created_at, h.text)
```

> 完整的四层分层方案（事实 / 印象 / 情景 / 原始）、标签体系、
> 搜索优先级、以及「印象会改变」的版本+证据+衰减机制，
> 见 `docs/memory-design.md`（设计稿，当前进度是阶段 0）。
### 4.3b 转达 `chair.carry`

把私下说的话，悄悄带给对方。这是 v4.0 定位修订带来的新能力。

| 方法 | 说明 |
|---|---|
| `carry.request(text, *, to, user, relay=None)` | 请求转达。不给 `relay` 就由模型改写；给了就跳过改写，但**审稿照跑**。 |
| `carry.list(user, incoming=False)` | 账本。`outgoing` 是我转出去的；`incoming` 是送到我这里来的（**不显示来源**）。 |
| `carry.withdraw(carry_id)` | 撤回一条还没送达的转达。 |
| `proactive.deliver(carry_id)` | 把待送达的转达做成主动消息送给对方。 |

#### 三层承诺

| 层 | 内容 | 对方能看到吗 | 怎么保证 |
|---|---|---|---|
| 原话层 | 你说过的原话、你的具体烦恼 | **看不到** | 结构性保证：原话只写进私密层 |
| 改写层 | 由原话改写出的、对方能接收的一句 | 能（经你同意） | 改写器不照抄 + 独立审稿 + n-gram 机械兜底，三道 |
| 来源层 | 「这句话是谁说的」 | **看不到** | 审稿查「指明来源」；送达时正文不含归属 |

#### 为什么必须同意

转达是唯一一条「从 A 的私密到 B 那里」的通道。没有同意，
它就是 AI 在**操纵**两个人——而操纵是这个产品最不能沾的东西。

#### 账本为什么不能少

没有账本，这套机制就是「AI 在背着我传话」——那种信任一旦坏掉，产品就没了。
转出方随时能看到送出去的原文与状态，也可以撤回。

#### 送达时为什么没有依据行

转达的出处是「某人托我带的」，写出来就等于把来源点破，隐蔽直接失效。
转达链的透明性由**账本**保证。代价是：对方可能注意到有些主动消息没有出处标注。
我们接受这个代价——点破来源会让这个能力完全失效。

### 4.4 调解 `chair.mediation`

| 方法 | 说明 |
|---|---|
| `create(members=("A","B"), *, timeout_minutes=30)` | 建会话，返回 `SessionInfo`（含 `session_id`）。 |
| `join(session_id, user)` | 加入会话。 |
| `submit(session_id, user, text)` | 提交本方陈述。**收齐前不能翻译**（硬门）。 |
| `translate(session_id, *, user="A")` | 生成翻译，并把会话推进到 `HANDSOFF`。 |
| `get(session_id)` / `list()` | 查会话。 |

### 4.5 主动消息 `chair.proactive`

| 方法 | 说明 |
|---|---|
| `compose(text, *, fact_type, user)` | 基于一条共享层事实写一条主动消息（必带依据）。 |
| `plan(user)` | 完整判定：`(ok, reason, candidates, weight, threshold)`。**宿主跑调度循环用这个。** |
| `state(user)` / `set_quiet(user, hours)` / `feedback(level, user)` | 门控数值状态。 |
| `should_send(user)` | 现在该不该开口。返回 `(该发, 原因)`。 |
| `candidates(user)` | 可用来触发主动消息的共享层事实。 |
| `mark_sent(key, user)` | 记一条已发出的消息（去重 + 频率统计）。**发完必须调用。** |

#### 这里没有「思念值」

> 早期版本有一个 `missing_value`（思念值），每分钟无条件 +0.5，
> 语义是「你不理我，我就想你」。它与本产品的三条硬约束直接冲突：
> 站队感知（AI 想 A 就偏向 A）、不诱导情感依赖（「我等你好久了」是依赖钩子）、
> 以及「被惦记 = 有具体的事在惦记你」而不等于「它想我」。
>
> 现在是 `pending_weight`（**待说出的分量**），由候选的紧迫度推导：
>
> | 紧迫度 | 条件 | 分量 |
> |---|---|---|
> | 100 | 约定 ≤ 3 天 | 够 |
> | 60 | ≤ 7 天 | 够 |
> | 35 | ≤ 30 天 | 够（默认门槛 30） |
> | 20 | 更远 / 没日期 | 不够 |
>
> **沉默不产生任何分量。** 没有未发的共同记忆 → 分量 0 → AI 永远闭嘴。
> 真正的上限是频率：每天 2 条、每周 2 条，加上「刚聊过 30 分钟不主动」。

#### 主动消息的正文要过审稿

`compose()` 生成的正文会走一次**独立的模型审稿**，查的是翻译审稿查不到的东西：

- **把 AI 写进关系里**——「我们说好的」「咱还去不」「我来订」。
  实测 4 组草稿里有 3 组出现这个问题：它没偏向谁，但它站进了关系里。
- 施压（「你多久没理我了」）、编造、替对方表态、泛泛的关心。

审稿员一次给出「结论 + 改写」，有改写则复审一次；
仍不过才降级成 `你们约好的：<事实>` 的纯客观模板（`ProactiveMessage.degraded == True`）。

**依据行由代码拼**，不由模型写——这样它一定可核对，也不含任何第一人称。

### 4.6 返回类型

全部在 `tc.plugin.results` 里：

| 类型 | 关键字段 |
|---|---|
| `ChatReply` | `text` `state` `wants_continue` `addressing_partner` `tools_used` `wrote` `pending` `degraded` `elapsed_ms` |
| `PendingMemory` | `text` `scope` `fact_type` |
| `TranslationResult` | `text_for_a` `text_for_b` `degraded` `reason` `attempts` `critique`；方法 `for_user(user)` |
| `CritiqueResult` | `passes` `ok` `summary` `issues`；属性 `blocking` |
| `SessionInfo` | `session_id` `phase` `members` `submitted` `statements` `translation`；属性 `ready` |
| `ProactiveMessage` | `body` `basis` `key` `ok` |

`MemoryItem`（记忆条目）复用 `tc.memory.store.MemoryItem`：
`text` `fact_type` `content_hash` `scope` `file` `key` `score` `owner` `metadata`。

### 4.7 存储与端点

| 名字 | 说明 |
|---|---|
| `Provider` / `openai_compatible(...)` / `ollama(...)` | 模型端点描述。`Provider.build()` 产出 `Target`。 |
| `Storage` | 存储协议。宿主可实现。 |
| `FileStorage(root, *, embedder, top_k, cosine_floor)` | 文件后端：MD 真相源 + 向量分片。 |
| `InMemoryStorage(*, top_k)` | 内存后端：零磁盘、零 numpy。 |
| `SessionStore` / `FileSessionStore` / `InMemorySessionStore` | 调解会话存储。 |

---

## 5. 八条设计约束（每一条都对应一个真实的嵌入事故）

| # | 约束 | 不这么做会怎样 |
|---|---|---|
| 1 | **零布局依赖**——不读 `config.toml` | 嵌进别的项目时，"这个项目的配置在哪"根本不是插件该管的事；硬读会读到宿主完全无关的配置 |
| 2 | **零全局副作用**——不改 `os.environ` | 插件改宿主的环境变量，会污染宿主自己的密钥管理与子进程 |
| 3 | **零工作目录写入**——路径全由调用方给 | 往 CWD 写是嵌入时最容易出事的默认行为（污染仓库、覆盖别人的同名目录） |
| 4 | **同步 + 异步双 API** | 塞进 web 后端时同步调用会阻塞事件循环 |
| 5 | **可插拔存储** | 宿主的记忆可能本来就在自己的数据库里，插件不该强迫它再存一份 |
| 6 | **可插拔端点** | 换供应商应该只是换个参数，不该改引擎 |
| 7 | **惰性依赖**——只用翻译时不需要 numpy | 让"只要一句话翻译"的主机也得装 numpy 是没必要的硬依赖 |
| 8 | **契约稳定**——公开类型集中在 `results.py`，`__all__` 明确列出 | 宿主项目升级时不知道什么会坏 |

前七条都有对应的单元测试（开发仓库），
第八条由 `docs/plugin-api.md` 这份文档 + `__all__` 共同保证。

---

## 6. 存储后端怎么选

| | `FileStorage` | `InMemoryStorage` | 自定义 |
|---|---|---|---|
| 落盘 | 是（MD + 向量分片） | 否 | 宿主决定 |
| 需要 numpy | 是 | 否 | 宿主决定 |
| 检索质量 | 向量 + 关键词混合 | 仅关键词兜底 | 宿主决定 |
| 多进程共享 | 是（文件锁 + 原子写） | 否 | 宿主决定 |
| 适合 | 正式使用、需要记住 | 测试、演示、一次性会话 | 记忆已经在自己的 DB 里 |

**目录结构**（`root` 下面，不碰工作目录）：

```
root/
  memories/
    shared/*.md          双方可见
    private/*.md          本机用户自己的私密层（唯一）
    index/*.sqlite       向量索引（派生，可随时重建）
  state/users/*.json     主动消息状态
  .mediation/*.json      调解会话
```

MD 是唯一真相源，向量分片只是派生索引——删了索引不会丢记忆。

---

## 7. 隐私边界：不可绕过的红线

三条规则在插件层与终端层完全一致，**不是配置项，宿主关不掉**：

1. **私密内容不出网。** 检索工具只读 `ctx.allowed_scopes` 里的层；
   若某次请求注入了私密层而目标是远端模型，`Client` 直接抛 `PrivacyViolation`。
   —— 模型能自由决定「查什么」，**不能**决定「能查什么」。

2. **层由代码裁决。** 模型只能建议写什么、写不写；
   写到 `shared` 还是 `p_A` 由 `tc/memory/gate.py` 决定。

3. **翻译前必须收齐双方陈述。** `assert_translatable` 是硬门，
   状态不对直接抛 `MediationProtocolError`。

4. **审稿是独立的第二次调用。** 不是同一次生成里的自我检查——
   同一个模型在同一次生成里既当作者又当审稿人，倾向于给自己的输出放行。

---

## 8. 换模型端点

```python
from tc.plugin import ThirdChair, openai_compatible

chair = ThirdChair(
    provider=openai_compatible(
        base_url="https://api.deepseek.com/v1",
        model="deepseek-chat",
        api_key=DEEPSEEK_KEY,
        supports_json_schema=True,      # 真正支持 response_format 的端点可以打开
        max_output_tokens=2400,         # 推理模型的思维链也占这个额度
        timeout_s=90,
    ),
)
```

也可以完全自己实现端点，只要满足 `Target` 的形状：

```python
class MyTarget:
    name = "my-target"
    is_local = False
    supports_json_schema = False

    def chat(self, messages, *, schema=None, temperature=0.35, max_tokens=400,
             timeout_s=30.0, purpose="chat", tools=None, tool_choice=None):
        ...   # 返回 {"content": str, "usage": dict, "tool_calls": [...], "finish_reason": str}

chair = ThirdChair(target=MyTarget())
```

端点只要满足形状，**同步还是异步都行**——引擎不关心。

---

## 9. 同步还是异步

引擎是同步的（HTTP 层用标准库 `urllib`），所以：

- `AsyncThirdChair` 把调用放进工作线程（`asyncio.to_thread`），
  **不阻塞事件循环**；
- 需要真正的非阻塞传输（同时压几百个请求）时，
  自己实现一个异步 `Target` 传给同步接口即可——引擎只认形状。

```python
async def handle(req):
    reply = await chair.chat(req.text, user=req.user)
    return {"reply": reply.text, "state": reply.state}
```

三个能力入口在异步版里也是**异步的**——不需要 `await` 之外再写一遍线程池：

```python
item   = await chair.memory.remember("10 月 25 号一起去看展", fact_type="约定")
hits   = await chair.memory.search("看展", user="B")
s      = await chair.mediation.create(("A", "B"))
res    = await chair.mediation.translate(s.session_id)
st     = await chair.proactive.state("A")
```

（同步版 `ThirdChair` 的能力入口是同步方法——本地磁盘 I/O，
不需要每次都绕线程。）

---

## 10. 版本与兼容

- `tc.plugin.__version__` 是插件层自己的版本号，与产品版本解耦。
- 公开类型集中在 `tc.plugin.results`；新增能力只往后加。
- `__all__` 里列出的名字就是契约。没列出的（下划线开头、或模块内部类）
  可能随时变。

---

## 11. 跨语言宿主契约（sidecar + 本地 HTTP）

应用层不一定要是 Python。
这一节写的是**换成别的语言时怎么接**——
已拍板的形式是 **sidecar + 本地 HTTP**：
AI 层是**独立进程**，跑在同一台机器上，应用层用本地 HTTP 调它。

### 11.1 为什么两边不统一语言

语言可以换，**契约换不动**。
所以真正该先定的是契约，不是语言。

AI 层的价值全在 Python 生态（numpy、模型 SDK、评估工具），
翻译成 Java 是纯亏；应用层要的是界面、权限、进程管理，
那是 Java/Kotlin 的主场。各干各的，边界画在**进程之间**。

### 11.2 端点

| 端点 | 做什么 | 对应 |
|---|---|---|
| `POST /v1/chat` | 一次陪伴对话 | `chair.chat()` |
| `POST /v1/chat/stream` | 同上，流式（NDJSON，每行一个事件） | `chair.chat()` + 事件 |
| `POST /v1/confirm` | 日记卡片：确认 / 拒绝 / 改级别 / 改性质 / 改描述 | `chair.confirm()` |
| `GET /v1/memory/diary` | 我确认过的记录 | `chair.memory.diary()` |
| `GET /v1/memory/list` | 当前可见的记忆 | `chair.memory.list()` |
| `POST /v1/translate` | 冲突翻译 | `chair.mediation.translate()` |
| `GET /v1/health` | 版本握手 | — |
| `POST /v1/backup/export` | 导出一个**加密的**迁移包 | `chair.export_encrypted()` |
| `POST /v1/backup/import` | 把迁移包解出来落回本机 | `chair.import_encrypted()` |
| `POST /v1/observation/points` | 上报一批原始定位点 -> 算停留 / 行程 | `chair.ingest_locations()` |
| `POST /v1/observation/routes` | 回填路径规划的真实路网距离 | `chair.apply_routes()` |
| `GET /v1/cards` | 还没确认的卡片（应用被杀也要拿得到） | `chair.cards()` |
| `GET /v1/map-provider` | 地图供应商的选择与可用性 | `chair.map_provider()` |
| `PUT /v1/map-provider` | 设置选择 / 报可用列表 | `chair.set_map_provider()` |

**待确认卡片是「待办」，不是「消息」**

卡片落在本机的 `state/pending_cards.json`（不进备份）。
应用被系统杀掉之后再打开，卡仍在——
所以 App 需要在恢复时拉一次 `GET /v1/cards`。

**定位这四个端点**（Android 侧用，详见
[`docs/android-location.md`](android-location.md)）：

- 位置数据**不上云**。原始坐标只在本机的短期缓冲里（48 小时），
  落盘的是**语义**（停在哪、走多远、怎么走的），只有锚点和数字。
- 上报**幂等**：同一批点报两次不会多出一段行程；
  引擎按时间戳去重 + 结算台账，两道保险。
- 地图供应商的选择放**设备域**而不是账号域：
  key 是按安装绑的（包名 + 签名 SHA1），换设备就不成立。

**迁移的两个端点**（换设备用）：

- 导出时**在设备上加密**（AES-256-GCM，口令经 scrypt 派生），
  服务器只见密文，也不存口令。
- 可**分项迁**：记忆 / 聊天 / 提示 / 观察数据 / 提示词 / 权限，各选各的。
- **口令错就报错，而且什么都不写** —— 不能解一半写一半。
- 「包里有什么」这串清单用 **AAD** 绑进密文：改了清单就解不开。

机器可读的版本：[`docs/contract/tc-api-v1.schema.json`](contract/tc-api-v1.schema.json)。

### 11.3 五条硬规矩

1. **只用能跨语言序列化的类型**：请求与响应都是 JSON；
   不许出现 dataclass、异常对象、`Path`。
2. **可见性用字符串枚举**：层 = `shared` / `private`；
   级别 = `private` / `shared`。应用层不需要理解 Python 的常量。
   ——**注意**：层只有两个，`private` 是**本机用户自己的**私密层，
   不按人分（v4.9 改的；早先文档里的 `p_A` / `p_B` 已经作废）。
   两个人之间靠邀请码或二维码匹配绑定，不靠「选 A 方 / B 方」。
3. **错误分类跨语言**：`degraded` / `timeout` / `budget` / `privacy` /
   `provider` / `internal` / `protocol` / `quality` / `truncated` / `empty`。
   应用侧照着分支显示即可。
   ——`budget` 现在指的是**上游模型服务限流**（HTTP 429），
   不是「用户用超了额度」：本机自带 key 的形态下没有用户额度这回事。
   ——「不是技术故障，只是对话状态」用**没有这个字段**表达，
   不是空串（`ErrorCode` 是个字符串枚举，不含 `""`）。
4. **每轮一个 `trace_id`**：两边日志靠它对上。
   两个进程最典型的故障就是「用户说有问题，两边日志对不上」。
5. **版本握手**：应用侧先问 `/v1/health`，契约版本对不上就
   **拒绝启动并说清楚**，不要「先跑起来再说」。

### 11.4 职责的红线

| 谁 | 干什么 |
|---|---|
| 应用层（Java/Kotlin） | 界面；系统权限与采集（定位 / 步数 / 交通方式）；进程生命周期；把设备数据递给 AI |
| AI 层（Python） | 提示词；模型调用；所有闸门；检索；**可见性裁决**；记忆写入；提示通道；冲突翻译 |

**不许跨界**：应用侧不许自己算 scope、不许拼提示词、不许写记忆文件。
记忆的物理格式（MD + 向量分片）是 AI 侧的内部实现，
应用侧只需要知道「传我一个目录路径」。

### 11.5 进程形态的四条要求

1. **随机端口 + 握手**：不要用固定端口（会撞、会被别的程序占住）。
2. **只绑 127.0.0.1**：不绑 0.0.0.0，否则局域网里谁都能调你的 AI。
3. **每次请求带随机 token**：本地端口是**任何本机进程都能连**的，
   而这个进程握着你的全部记忆。
   token 由应用侧生成、经环境变量或启动参数交给 AI 侧。
   ——这条不是可选项：没有它，同机的任何程序都能读你的私密层。
4. **健康检查 + 明确降级**：AI 侧起不来、版本不匹配、token 不对，
   应用侧都要有一句人话（「AI 暂时没起来」），不能白屏、不能无限重试。

### 11.6 还没定的一件事：iOS

Python 在 iOS 上没有可用的同进程方案。三个选择：
iOS 走服务端 AI（记忆要上云）、iOS 调用户自己电脑上的 AI（体验很怪）、
或者把 agent 核心用 Swift 重写（工程量巨大，不建议）。

**这一条会决定整个部署形态，越早定越好。**

### 11.7 进程里到底谁实现端点（v1.0 补充）

契约里写的「Python 侧实现，Java/Kotlin 侧调用」是**端点归属**，
不是「HTTP 服务一定由 Python 进程提供」。

实际落地有三种进程形态，契约本身对三者都一样：

| 形态 | 谁监听 HTTP | Python 进程在干什么 | 什么时候用 |
|---|---|---|---|
| **A. 单进程直出** | Python | 就是它自己 | 宿主是 Python；调试最简单 |
| **B. 同语言网关 + Python worker** | 宿主侧的 TS/Java 服务 | 通过 stdio NDJSON 提供能力 | 宿主是移动 App；网关顺带做鉴权、限流、多端聚合 |
| **C. 云端服务** | 云端服务 | 云端 worker | iOS（Python 上不了 iOS）或需要跨设备 |

**形态 B 是当前推荐的一种**：Python 侧多一个 `tc/plugin/worker.py`
（stdio 上跑 NDJSON，一行一个 JSON），宿主侧的服务负责 HTTP。
这样 Python 不必自己开端口——本机端口任何进程都能连，
而这个进程握着全部记忆。

契约的形状在三种形态下**完全一样**，所以换形态不用改宿主代码。

## 12. 验证

测试与评测**不随仓库分发**（它们是开发留痕，不是产品的一部分）。
接入方在自己的环境里跑下面两件事就够了：

```bash
# 1) 隔离与隐私的静态审计（14 条路径，仓库自带）
python -m tc.audit.leak_test --root .

# 2) 开工前自检（依赖、端点、嵌入器、目录、索引、凭证）
python -m tc.tools.selfcheck --root .
```

> 需要单元测试的话，从开发仓库取 `tests/` 目录：
> 它含插件层的嵌入契约、隔离、硬门、性格注入等用例，
> 标准库 `unittest`，不需要 pytest。
- `test_app_assembles_through_the_plugin` —— 装配只有一条路径。
