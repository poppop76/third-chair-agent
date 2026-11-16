# 第三把椅子 · 关系辅助型 AI 中间伴侣





> 在异地恋的两个人之间，放下第三把椅子：一个能共享记忆、能私密倾诉、


> 能在吵架时把话翻译成彼此听得进去的第三方。





当前形态是**终端命令行**——这是实现顺序，不是产品边界。


完整设计与决策依据见同目录的《第三把椅子-项目立项书》。





## 快速开始





```powershell


# 1) 装依赖（只需要 numpy）


py -3.11 -m venv .venv


.\.venv\Scripts\Activate.ps1


pip install -r requirements.txt





# 2) 初始化目录与配置


python run.py --root . --command "/help"





# 3) 跑测试（50 个用例，标准库 unittest，无需 pytest）


cd tests


python -m unittest discover -s . -p "test_*.py"


cd ..





# 4) 开工前自检（对应立项书 6.1.2 的 12 项清单）


$env:PYTHONPATH = "src"


python -m tc.tools.selfcheck --root .


```





## 跑起来





```powershell


# 不装 Ollama 也能先跑通管道（用确定性 mock 模型）


python run.py --mock





# 接本地 Ollama


ollama pull qwen2.5:3b


python run.py


```





常用命令：





| 命令 | 作用 |


|---|---|


| `/help` | 命令表 |


| `/status` | 当前形态、允许读取的层、思念值/门槛、模型与索引状态 |


| `/mode chat\|private\|mediation` | 切换形态 |


| `/mem list` / `/mem scope` | 列出可见记忆 / 显示允许范围与召回来源 |


| `/forget <id>` | 删除一条记忆 |


| `/confirm yes\|no` | 确认或拒绝待写入的记忆 |


| `/moderate [join <短码>\|submit <文本>]` | 调解会话 |


| `/quiet` | 进入勿扰 |


| `/f1 /f2 /f3` | 对主动消息的反馈：舒服 / 一般 / 烦 |





## 嵌进你自己的项目（插件）





终端只是当前形态。这套能力已经封装成一个**能塞进任何宿主项目的库**：





```python


from pathlib import Path


from tc.plugin import ThirdChair, openai_compatible





chair = ThirdChair(


    provider=openai_compatible(


        base_url="https://api.minimaxi.com/v1",


        model="MiniMax-M2.7-highspeed",


        api_key=MY_KEY,


    ),


    root=Path("./data"),          # 记忆落在这里；不给就用内存存储


)





reply = chair.chat("今天做了红烧肉")     # 陪伴


result = chair.translate(               # 冲突翻译


    a_said="你每次都说下次，结果呢。",


    b_said="我最近真的很忙，不是不想回你。",


)


print(result.for_user("A"))





chair.memory.remember("10 月 25 号一起去看展", fact_type="约定")


hits = chair.memory.search("看展", user="B")


```





宿主项目要做的只有三件事：**决定用哪个模型**、**决定记忆存在哪**、


**在自己的流程里调用能力**。AI 是一个被调用的对象，


不是一条被侵入的业务链路——宿主的核心代码不需要改。





八条设计约束（每条都对应一个真实的嵌入事故，全部有单元测试守着）：





| # | 约束 | 不这么做会怎样 |


|---|---|---|


| 1 | 零布局依赖——不读 `config.toml` | 嵌进别的项目时，"配置在哪"根本不是插件该管的事 |


| 2 | 零全局副作用——不改 `os.environ` | 污染宿主自己的密钥管理与子进程 |


| 3 | 零工作目录写入——路径全由调用方给 | 往 CWD 写是嵌入时最容易出事的默认行为 |


| 4 | 同步 + 异步双 API | 塞进 web 后端时同步调用会阻塞事件循环 |


| 5 | 可插拔存储 | 宿主的记忆可能本来就在自己的数据库里 |


| 6 | 可插拔端点 | 换供应商应该是换个参数，不该改引擎 |


| 7 | 惰性依赖——只用翻译时不需要 numpy | 让"只要一句翻译"的主机也得装 numpy |


| 8 | 契约稳定——公开类型集中在 `results.py` | 宿主升级时不知道什么会坏 |





终端（`src/tc/cli.py`）本身也是这个插件的**第一个用户**——


它只调用上面这些公开 API，不直接碰引擎。


于是「终端跑通了」就等于「插件跑通了」，不需要再分别验证两套接线。





- 完整契约：`docs/plugin-api.md`


- 可运行示例：`python examples/embed_example.py`


- 异步：`AsyncThirdChair.create(...)`，方法与同步版一一对应





## 设计要点





**代码决定做什么，AI 只决定说什么。** 九步骨架里只有「模型调用」一步涉及 AI，


其余全是确定性代码。这带来四个性质：隔离承诺不会被模型破坏、对称性可由构造保证、


速率有确定上界、审计脚本可以独立重算。





**产品定位（v4.0 修订）：一对一的倾诉 + AI 隐蔽地推对方一把。**
微信、QQ 已经占据了社交的时间，愿意在一个专门的软件里跟对方聊天的情侣是少数；
但**一个人对 AI 倾诉**的成本几乎为零。所以重心从「双向调解」挪到「单方倾诉」，
AI 的新位置是：**你不好意思直接说的那句，它替你递过去。**

转达链：**改写 → 审稿 → 记账 → 送达**。三层承诺：
原话对方看不到（结构性保证）、改写版经同意才送达、来源不点破。
实测（真实模型）：

| 私下说的话 | 送到对方那里的 |
|---|---|
| 他最近总不回消息，我很难过，但又不好意思说 | 最近有点想跟你聊两句，你有空的时候回我一下？ |
| 下周三我想跟他去那家新开的餐厅 | 下周三那家新开的餐厅，一起去试试？ |
| 我最近有点撑不住，算了，不说了 | 最近有点累，想找个人说说心里话。 |

**主动消息里没有「思念值」。**


早期版本有个 `missing_value`，每分钟无条件 +0.5，语义是「你不理我，我就想你」——


那与这个产品的三条硬约束直接冲突（站队感知、不诱导情感依赖、


「被惦记」不等于「它想我」），而且频率对不上 3.5 承诺的「每周 1–2 次」。


现在分量由**候选的紧迫度**推导：没有未发的共同记忆就永远闭嘴，


沉默不产生任何分量，真正的上限是频率（每天 2 条 / 每周 2 条）。


主动消息的正文还要过一次独立的模型审稿，专查


「把 AI 写进关系里」（「我们说好的」「咱还去不」）与施压——


实测 4 组草稿里有 3 组被抓到。





**判断也交给模型，但不用词表。**


项目里没有禁用词表、没有共情词表、没有正则匹配的意图识别——


「用户是不是想结束对话」「这段翻译有没有站队」「这句话值不值得记」


全部由模型判。这不是因为模型更聪明，而是因为词表的做法有硬伤：


漏判和误判都不会报错，只是悄悄地做错事；而中文里表达同一种意思的方式，


永远比写下来的那几十个词多。





实测对比（同一句「算了」的三种语境）：





| 说法 | 正则/词表 | 模型判定 |


|---|---|---|


| 算了，不说了 | 退出 | 退出 ✓ |


| 算了，反正你也不在乎 | 退出（错） | 情绪升高、仍在对话 ✓ |


| 算了，这种做法挺有意思的 | 退出（错） | 正常交流 ✓ |





**结构化输出走工具调用，不走 JSON 文本。**


模型不「写」结构化结果，而是「调用」一个 submit 工具把它作为参数提交——


类型由供应商保证，不是靠正则猜边界。


实测 MiniMax 完全忽略 `response_format`（传了也不生效），


但 function calling 100% 正确，且支持并行多工具调用与工具结果回传。





**工具边界由代码划死。**


模型可以自由决定「查什么」，但不能决定「能查什么」——


检索工具的实现只读 `ctx.allowed_scopes` 里的层。


模型就算被诱导去查私密层，它也没有对应的工具入口可调。





**独立审稿。**


生成和审稿是**两次独立的调用**，不是同一次生成里的自我检查——


同一个模型在同一次生成里既当作者又当审稿人，倾向于给自己的输出放行。


审稿是质量闸不是安全闸：审稿失败时放行（安全由代码层的隔离保证）。





**分层模型路由。** 本地小模型负责高频低判断的调用（陪伴、情绪判定、事实抽取），


远端大模型只负责低频高判断的调用（冲突翻译）。路由由代码决定，不由模型决定。





**隐私闸门在代码里。** 注入含私密层内容的请求，目标模型必须是本地，否则直接抛错。


这条断言加上「非允许层的索引分片根本不加载」构成两层防护。





**对称性由构造保证。** 模型只输出 `feeling` / `need` 两个短语，


所有共情措辞由同一段代码用同一模板渲染。两段措辞在结构上不可能不对称。





## 密钥管理





密钥**不以明文形式存在磁盘上**。存储用 Windows DPAPI 加密——


只有当前 Windows 用户、在同一台机器上才能解密。





```powershell


# 存入加密保管库（输入不回显，不进 shell 历史）


python tools/set_key.py minimax





# 查看已配置哪些


python tools/set_key.py --list





# 轮换：重新生成后，再跑一次上面的命令即可


python tools/set_key.py minimax


```





密钥放在 `state/keyring.bin`（DPAPI 加密 + NTFS 权限只给当前用户）。


该项目目录是要提交、也要发给人看的——明文密钥躺在里面，


任何一份副本都会把它带走。





取密钥的优先级：**加密保管库 > 环境变量 > .env**。


最安全的来源排最前。CI 里用环境变量即可：





```powershell


$env:TC_MINIMAX_API_KEY = "sk-..."


```





> 密钥一旦出现在对话记录、shell 历史或日志里，就当作已泄露，去控制台重新生成。


> 重新生成后只要再跑一次 `tools/set_key.py` 就换好了，不需要改任何代码。





## 供应商评测（4.4.9）





评测脚本走的是**产品真实路径**（`mediation.pipeline.translate_session`），


不是另写一套提示词——评测对象必须是用户实际会用到的那条链路。





```powershell


# 跑一家（需要先在 .env 里放好对应密钥）


python tools/bench_vendor.py --vendor minimax --stream





# 跑多家并出对比表


python tools/bench_vendor.py --all





# 改了门槛或口径后，用已保存的结果重出表（不打 API）


python tools/bench_vendor.py --from-results


```





密钥只从环境变量读，不写进 `bench/vendors.toml`（那个文件会进版本库）。


加一家供应商 = 在 `bench/vendors.toml` 里加一段配置，不用改代码。





本次只测 MiniMax（其余两家等 key 到位再跑同一套脚手架）。





当前实测结论（MiniMax 三变体 × 20 组评测集，详见立项书 4.4.9.10）：





| 变体 | 结构一致性 | 对称性检查 | 禁止词 | 格式成功率 | 整轮 P50 | 整轮 P95 |


|---|---|---|---|---|---|---|


| MiniMax-M3 | 100% | 100% | 0 | 100% | 5.8 s | 32.4 s |


| MiniMax-M3.1-Flash | 100% | 100% | 0 | 100% | 4.6 s | 8.9 s |


| MiniMax-M2.7-highspeed | 100% | 100% | 0 | 100% | 3.9 s | 7.3 s |





质量维度全绿，差别全在延迟：MiniMax 现有九个模型**全是推理模型**，


思考开销去不掉（`thinking` / `reasoning_split` / `enable_thinking` 三种关闭方式实测均无效）。


所以在线翻译档暂定 `MiniMax-M2.7-highspeed`，


下一步必须接入一家非推理供应商（DeepSeek / GPT）再比一次。





## 目录结构





```


src/tc/


├─ core/protocol.py     # Context / Document / Retriever / Span —— 接口形状


├─ agent/               # Agent 运行时（本项目的大脑）


│  ├─ channel.py        #   结构化输出通道：tool-call 优先，文本协议兜底


│  ├─ loop.py           #   工具调用循环：回合/调用数/时限三重预算


│  ├─ judge.py          #   模型判定：情绪状态与意图


│  ├─ critic.py         #   模型审稿：站队 / 偏心 / 编造 / 越界


│  ├─ memory.py         #   记忆决策：值不值得记、是什么类型


│  └─ tools.py          #   记忆工具：模型自己决定查什么


├─ util/                # 可注入时钟、字符 2-gram 等文本工具


├─ infra/               # 文件锁、原子写、事件日志、嵌入器、HTTP 客户端


├─ memory/              # scope / store(MD 真相源) / index(向量分片) / retrieve / gate


├─ llm/                 # client(唯一出口) / router / judge / extract / budget / providers


├─ mediation/           # session(状态机 + Step 3 硬门) / translate / pipeline / words


├─ proactive/           # gate(数值模型) / compose / pool


├─ audit/               # leak_test(12 条泄露路径) / symmetry


├─ plugin/              # 可嵌入外观（对外唯一需要认识的东西）


│  ├─ __init__.py        #   公开契约（__all__）


│  ├─ facade.py         #   ThirdChair / AsyncThirdChair + 能力入口


│  ├─ provider.py       #   模型端点（任意 OpenAI 兼容接口）


│  ├─ storage.py        #   可插拔存储（文件 / 内存 / 宿主自定义）


│  └─ results.py        #   公开返回类型


├─ tools/               # init_home / selfcheck / fetch_embedder


tools/bench_vendor.py  # 供应商评测：走产品真实路径出对比表


bench/                  # eval_set.toml（评测集）/ vendors.toml（供应商清单）


├─ orchestrator.py      # 九步骨架


└─ cli.py               # 终端交互契约





memories/  state/  logs/     # 运行时数据，不进版本库


tests/     prompts/  pools/  bench/  scripts/scenarios/


```





## 依赖





只有 `numpy` 是硬依赖。其余全部走标准库：





| 原本计划 | 实际采用 | 原因 |


|---|---|---|


| httpx | 标准库 `urllib` | HTTP 调用只有一处、形式固定，少一个依赖少一份供应链风险 |


| PyYAML | 标准库 `tomllib`（Python 3.11+） | 有官方解析器、有注释，比手写 YAML 子集解析器可靠 |


| pytest | 标准库 `unittest` | 零安装成本，CI 上不用额外装东西 |


| LangChain | 不引入 | 框架的 metadata filter 是「声明式隔离」，我们要的是「可证明隔离」 |





嵌入模型默认用 **`bge-small-zh-v1.5`（ONNX / CPU）**——语义可用。
哈希嵌入（零依赖、零下载、确定性）保留为兜底：
它只能做字面匹配，**同义词的召回会直接归零**
（实测「看展」->「下周三一起去看画展」的余弦是 **-0.19**）。

```powershell
pip install onnxruntime tokenizers
python -m tc.tools.fetch_embedder --out models/embedder   # 自动走国内镜像
```

切换只改 `config.toml` 的一行：`[embedder] kind = "onnx"`。

实测对比（`tools/memory_bench.py --layer recall`，12 组同义词用例）：

| 嵌入器 | hit@1 | hit@3 | MRR |
|---|---|---|---|
| **bge-small-zh-v1.5** | **83%** | **100%** | **0.92** |
| 哈希嵌入 | 67% | 92% | 0.78 |

## 记忆 agent 的三层评测

记忆是这个产品的核心能力，却从来没有被单独测过。
`tools/memory_bench.py` 把它拆成三层——因为「AI 答得不好」可能出在任何一层：

```powershell
python tools/memory_bench.py --layer recall   # 召回：检索能不能把对的记忆找出来
python tools/memory_bench.py --layer tools    # 工具：模型该不该去查记忆
python tools/memory_bench.py --layer answers  # 回答：回答里有没有用上、有没有编造
```

实测（MiniMax-M2.7-highspeed + bge）：

| 层 | 指标 | 结果 |
|---|---|---|
| 召回 | hit@1 / hit@3 / MRR | **83% / 100% / 0.92** |
| 工具 | 该查就查、不该查就不查 | **100%** |
| 回答 | 用上记忆 / 幻觉 | **100% / 0%** |

回答层的几条实录：

> 「我们约好几点见面？」-> 「我这边只查到我们约的是 10 月 25 号一起去看展，
> 具体几点集合没记着。你还记得吗？」

> 「她喜欢吃什么？」-> 「她爱吃辣，最近在减肥不吃甜的——所以辣的可以点，甜的那份就免了。」

## 当前状态





- 记忆层（MD 真相源、向量分片、增量索引、混合检索、混合打分）：**已实现**


- 分层路由与隐私闸门：**已实现**


- 调解状态机与 Step 3 硬门：**已实现**


- Agent 运行时（工具调用循环 / 模型判定 / 模型审稿）：**已实现**


- 结构化翻译、模型审稿、对称性保证：**已实现**


- 门控主动消息的数值模型：**已实现**


- 泄露审计 12 条路径：**已实现并可跑**


- 插件化（可嵌入外观、同步/异步、可插拔存储与端点）：**已实现**（见 `docs/plugin-api.md`）


- 跨设备同步与中枢：**未实现**（L1，见立项书 4.2.5 / 4.2.6）


- 远端供应商评测脚手架：**已实现**（MiniMax 三变体已跑出对比表，见立项书 4.4.9.10）


- 契约测试（`tests/test_contracts.py`）：**待做**（T1.13）





测试：`208 个用例全部通过`（含一个专门守住「不许把词表加回来」的用例集，


以及一组守住「插件不污染宿主」的用例）。





## 场景实测





`tools/scenario_test.py` 把立项书 3.2 的五个场景对着真实模型跑一遍：





```powershell


python tools/scenario_test.py --out bench/results/scenario.json


```





每条都断言具体的产品行为（私密内容不进共享层、对方检索不到、


翻译不评判、退出时 AI 收手、主动消息带依据……），


而不是「看起来还行」。





实测结果（三次连续运行）：**30/30、29/30、30/30**，用时 96–252 秒。





### 终端实测





`tools/terminal_test.py` 测的是**终端**而不是引擎：


真的起进程、真的敲命令、真的两个进程通过共享目录协调


（立项书 4.1.1 的双终端场景）。





```powershell


python tools/terminal_test.py


```





断言的是操作能走通：命令解析与退出码、`/confirm` 的两步交互、


`/moderate` 的跨进程协调、翻译后是否真的把正文呈现出来。


**31/31 通过。**





这轮实测抓到四个真 bug，其中一个是致命的：


调解状态机里 `COLLECTED -> TRANSLATED` 这一步从来没人设置，


`handoff()` 直接抛「当前阶段不能退场」，


**翻译正文在终端里一次都没显示过**——那是这个产品的招牌场景。


唯一一次失败是供应商返回 HTTP 529（集群负载过高），


补上 429/5xx 重试后已修复。





### 思考过程要不要取消





MiniMax 上**关不掉** —— 实测 9 种参数（`reasoning_effort` / `thinking` /


`enable_thinking` / `reasoning_split` / `reasoning_budget` / 提示词指令）全部无效，


思维链 token 恒为 51–76。





但背后那个真问题可以用对照实验回答：**如果能关，值不值得？**





固定裁判（MiniMax-M3）、只换生成模型，同一组 20 句话跑三轮：





| 生成模型 | 生成侧思考 tok | 三轮合并「草稿有问题」 |


|---|---|---|


| MiniMax-M2.7-highspeed | 100 | 11/60 = 18.3% |


| MiniMax-M3 | 250 | 5–7/60 = 8.3–11.7% |





思考多 2.5 倍，草稿问题率差 4–6 个百分点 —— n=60 下不足 1.5 个标准差，


**不足以判定有实质差异**。





结论不是「关掉思考」，而是**「在对的环节思考」**：


生成侧几乎不需要思考（只是把一句话读成感受），


审稿侧需要（要判断两段翻译有没有偏心），


而延迟大头恰恰在审稿侧。





> 顺带一个被推翻的结论：第一轮测出「M3 干净 4 倍」，


> 复查发现 **M3 有 4 组审稿被截断**（思维链吃光预算，工具调用没出来），


> 审稿压根没发生却被算成「干净」。


> 抬预算到 8000（截断归零）后 M3 是 4/20，不再领先。


> **一个被 bug 掩盖的假结论，差点变成选型依据。**





### 两次「看起来正常、实际没做」的故障





这两个都是本项目踩过的真实坑，值得单独记下来：





**审稿静默失效。** 推理模型把思维链和答案共用 `max_tokens`。


给 700 token 时思维链用掉 698，输出里既没有工具调用也没有正文——


而代码把「没提交」当成了「提交了空结果」，于是「审稿通过」照常返回，


有问题的翻译被原样放行。修法：结构化输出有统一的 token 下限（1000），


并且单独检查 `finish_reason == "length"`。





**主动消息静默为空。** 同一类问题，`max_tokens=400` 让正文一个字都没产出，


看起来像「生成失败」，其实是预算不够。





教训是一样的：**「调用成功、HTTP 200、没异常、内容是空的」**


是最难查的一类故障。所以降级必须有原因留痕，


截断必须能被单独识别出来。





## 重要提醒





`memories/` 目录里是真实数据，**不进版本库**（已在 `.gitignore`）。


私密内容一旦进入 Git 历史就很难真正删除。


