# -*- coding: utf-8 -*-



from charter_lib import *



from docx.shared import Pt, Cm, RGBColor



from docx.enum.text import WD_ALIGN_PARAGRAPH



def build(b):



    d = b.doc



    # ================= 第 12 章 =================



    b.h1("12  插件化：把能力交付给别人的项目")



    b.lead("终端是实现顺序，不是产品边界。这一章说明这套能力如何以「一个库」的形态"



           "交付给别人的项目——宿主不需要改自己的核心代码，"



           "而产品赖以成立的那几条红线（可证明隔离、调解硬门、模型审稿）"



           "在插件层一条都不能松。")



    b.h2("12.1  为什么现在要谈这件事")



    b.body("前面十章描述的是一个终端程序。但 10.2 已经写明："



           "「第三把椅子」是要做成真实产品的，终端是当前阶段的实现形态。"



           "从终端走向真实产品，中间必然要跨过一道坎——"



           "**别人不会为了用你的功能，去装你的整个项目、读你的 config.toml、"



           "接受你的目录布局。**")



    b.body("所以这一章要回答的是一个具体的工程问题：")



    b.numbered(1, "一套「对话 + 记忆 + 调解 + 主动消息」的能力，"



                   "要以什么形状交付，才能塞进一个完全陌生的宿主项目？",



               bold_head="交付形态：")



    b.numbered(2, "嵌进去之后，产品承诺的那些边界还在不在？"



                   "——私密层还会不会泄露？翻译还会不会站队？",



               bold_head="边界继承：")



    b.numbered(3, "宿主项目要改多少代码？——「不需要大改核心代码」是硬指标。",



               bold_head="侵入性：")



    b.body("结论先给：**交付形态是一个库（`tc.plugin`），"



           "边界继承是完整的，宿主要改的代码是零行。**"



           "下面逐条给出设计与实测依据。")



    b.h2("12.2  交付形态：一个库，不是一堆脚本")



    b.body("插件层的全部公开接口在一个模块里：`tc.plugin`。"



           "宿主装上它、构造一个对象、调用几个方法，完事。")



    b.code([



        "from pathlib import Path",



        "from tc.plugin import ThirdChair, openai_compatible",



        "",



        "chair = ThirdChair(",



        "    provider=openai_compatible(",



        "        base_url=\'https://api.minimaxi.com/v1\',",



        "        model=\'MiniMax-M2.7-highspeed\',",



        "        api_key=MY_KEY,          # 密钥从宿主自己的密钥管理里取",



        "    ),",



        "    root=Path(\'./data\'),          # 记忆落在这里；不给就用内存存储",



        ")",



        "",



        "reply = chair.chat(\'今天做了红烧肉\')",



        "print(reply.text)",



        "",



        "result = chair.translate(",



        "    a_said=\'你每次都说下次，结果呢。\',",



        "    b_said=\'我最近真的很忙，不是不想回你。\',",



        ")",



        "print(result.for_user(\'A\'))",



    ], caption="最小可运行用法（examples/embed_example.py 有完整示例）")



    b.body("宿主项目要做的只有三件事：**决定用哪个模型**、**决定记忆存在哪**、"



           "**在自己的流程里调用能力**。AI 是一个被调用的对象，"



           "不是一条被侵入的业务链路——这一点是本章所有设计的出发点。")



    b.h3("12.2.1  与第 4 章的关系")



    b.body("插件层**不是**另起炉灶重写一遍。底下还是原来那套引擎："



           "orchestrator 九步骨架、translator、critic、memory gate、proactive gate。"



           "插件层做的是三件事：")



    b.table(



        ["插件层做的事", "对应第 4 章的哪一部分", "为什么"],



        [



            ["把 App 的「读配置 + 建目录 + 探测模型 + 装配全部组件」"



             "换成「调用方显式传参」",



             "4.1.3 组合根",



             "App 那一套装配是为了命令行程序convenience；"



             "嵌进别人的项目时，「这个项目的配置在哪」根本不是插件该管的事"],



            ["把「文件就是存储」换成 Storage 协议",



             "4.5.3 MD 真相源 + 向量分片",



             "宿主的记忆可能本来就在它自己的数据库里；"



             "插件不该强迫它再存一份"],



            ["把「同步调用」包一层异步外观",



             "4.4.2 模型层",



             "塞进 web 后端时同步调用会阻塞事件循环"],



        ],



        [5.0, 3.4, 7.8], size=9)



    b.h3("12.2.2  终端是这个插件的第一个用户")



    b.body("上面第一条不是「将来会这样」，而是**已经这样了**。"



           "终端（`tc/cli.py`）只调用插件公开的那几个能力入口，"



           "不直接碰引擎内部；项目自己的 `tc/app.py` 也从"



           "「自己装配一套引擎」改成了「读 config.toml → 构造一个 ThirdChair」。")



    b.body("这不是架构洁癖，是三条实打实的收益：")



    b.bullet("**能力只有一份实现。** 终端与插件各写一遍，"



             "迟早会在某一边修好、另一边还坏着——本项目已经吃过一次亏："



             "调解状态机少一步 TRANSLATED，终端那侧的翻译正文一次都没显示出来。",



             bold_head="一份实现 ")



    b.bullet("**终端验证的就是插件用户拿到的东西。** 终端跑通了，插件才算跑通，"



             "不需要再问「终端能跑是不是就等于插件能跑」。", bold_head="同一份验证 ")



    b.bullet("**不靠自觉，靠守卫。** 单元测试里有三条用例扫源码："



             "终端只许 import 公开层；终端不许出现 app.orchestrator 这类属性访问；"



             "App 不许自己 new Orchestrator / Client / VectorIndex 等引擎对象。",



             bold_head="源码守卫 ")



    b.note("边界继承的红线", "插件层**不放宽**任何一条产品承诺。"



           "私密内容不出网、层由代码裁决、翻译前必须收齐双方陈述、"



           "审稿是独立的第二次调用——这四条在插件层与终端层是同一套代码，"



           "不是「终端版有、插件版没有」。")



    b.h2("12.3  八条设计约束")



    b.body("每一条约束都对应一个真实的嵌入事故，而不是凭空想出来的洁癖。"



           "八条全部有单元测试守着（12.9）。")



    b.table(



        ["#", "约束", "不这么做会怎样", "验证方式"],



        [



            ["1", "**零布局依赖**——不读 config.toml，不假设 memories/ 在哪",



             "嵌进别的项目时，插件会去读一份与宿主完全无关的配置，"



             "读不到就用默认值，于是行为变得不可预测",



             "扫源码断言插件层不出现 load_config( / load_env("],



            ["2", "**零全局副作用**——不改 os.environ",



             "插件改了宿主的环境变量，会污染宿主自己的密钥管理，"



             "还会传染给宿主拉起的所有子进程",



             "构造前后比对 os.environ 快照"],



            ["3", "**零工作目录写入**——所有路径由调用方给",



             "往 CWD 写是最容易出事的默认行为：污染仓库、覆盖别人的同名目录、"



             "在只读环境下直接崩",



             "在空目录里构造插件，断言目录里没有多出任何文件"],



            ["4", "**同步 + 异步双 API**",



             "宿主是 web 后端时，同步调用会阻塞事件循环",



             "asyncio.run 跑通全部异步方法"],



            ["5", "**可插拔存储**",



             "宿主的记忆可能已经在它自己的库里；插件强制它再存一份，"



             "结果是两份数据不一致",



             "文件 / 内存 / 自定义三种后端跑同一组行为断言"],



            ["6", "**可插拔端点**",



             "换供应商应该只是换个参数，不该改引擎",



             "任意 OpenAI 兼容端点与自定义 Target 都能构造出可用的椅子"],



            ["7", "**惰性依赖**——只用翻译时不需要 numpy、不需要 Ollama",



             "让「只要一句翻译」的主机也得装 numpy，是没必要的硬依赖",



             "子进程里 import tc.plugin 后检查 sys.modules 里没有 numpy"],



            ["8", "**契约稳定**——公开类型集中、导出明确",



             "宿主升级时不知道什么会坏",



             "__all__ 明确列出；公开类型集中在 tc/plugin/results.py"],



        ],



        [0.8, 4.3, 6.3, 4.8], size=8.5)



    b.note("为什么第 3 条要单列", "「往工作目录写东西」在独立项目里只是不便，"



           "在嵌入场景里是事故：宿主的仓库里可能已经有同名目录，"



           "插件一建就覆盖；或者宿主的进程根本没有 CWD 写权限（容器、只读部署），"



           "插件一启动就崩。所以这一条是**没有默认值**的——"



           "不给存储就退到内存存储，而不是退到 CWD。")



    b.h2("12.4  公开契约")



    b.body("公开接口集中在 `tc.plugin`，"



           "其中返回类型集中在 `tc.plugin.results`，"



           "导出名单在 `tc.plugin.__all__`。"



           "以下就是全部——宿主项目只需要认识这些。")



    b.h3("12.4.1  入口与能力")



    b.table(



        ["能力", "调用方式", "返回", "说明"],



        [



            ["陪伴对话", "chair.chat(message, *, user, mode, history)", "ChatReply",



             "一轮内模型自己决定要不要查记忆、判断状态、决定什么值得记；"



             "一次模型调用完成"],



            ["确认记忆", "chair.confirm(pending, *, confirmed)", "list[MemoryItem]",



             "写到哪一层由门禁裁决，不由调用方决定"],



            ["冲突翻译", "chair.translate(a_said, b_said, *, user)", "TranslationResult",



             "生成四行 → 同一模板渲染 → 独立审稿 → 必要时修订 → 仍不过用保守措辞"],



            ["审稿", "chair.critique_reply(...) / chair.critique(...)", "CritiqueResult",



             "站队 / 偏心 / 编造 / 越界 / 说教 / 答非所问"],



            ["记忆", "chair.memory.remember / write / search / list / shared / forget",



             "MemoryItem / list[MemoryItem]", "分层读写；检索只返回允许范围内的层"],



            ["调解", "chair.mediation.create / join / submit / translate / get",



             "SessionInfo / TranslationResult", "翻译有硬门：收齐双方陈述才允许翻译"],



            ["主动消息", "chair.proactive.compose / state / set_quiet / feedback / "



                         "should_send / candidates",



             "ProactiveMessage / UserState", "能不能开口由数值模型定，写什么由模型定"],



        ],



        [2.4, 5.4, 2.8, 5.6], size=8.5)



    b.h3("12.4.1b  唤起：@它的名字")



    b.body("在群聊里 AI 是**在场**的一个角色，不是唯一对话方。"



           "于是有两种状态必须分清：")



    b.table(



        ["状态", "判定", "AI 该做什么"],



        [



            ["**被唤起**", "消息里有 `@<名字>`", "回应"],



            ["**在场**", "没有 `@`", "**不插话**"],



        ],



        [3.0, 6.4, 6.8], size=9)



    b.body("判定在**代码**里做，不交给模型——"



           "「模型看到了但忍住不说」不可靠，「模型没看到但说了」更糟。")



    b.code([



        "chair = ThirdChair(provider=..., name='第三把椅子', aliases=('小椅',))",



        "",



        "chair.is_addressed('@第三把椅子 今天做了红烧肉')   # True",



        "chair.is_addressed('今天做了红烧肉')                # False",



        "",



        "reply = chair.observe('@第三把椅子 在吗')          # ChatReply",



        "chair.observe('在吗')                              # None —— 不该插话",



    ], caption="群聊场景的入口")



    b.body("`observe()` 是群聊场景专用的入口：没被 @ 到就返回 None，"



           "宿主把它当成「这条不用回应」处理。"



           "`chat()` 仍然是无条件回应的入口（终端、私聊场景），"



           "但它会**自动剥掉称呼**——模型不该看到「@第三把椅子」这几个字。")



    b.h3("12.4.1c  唤起的判定规则")



    b.table(



        ["规则", "为什么"],



        [



            ["名字前不能是词字符", "否则 `abc@第三把椅子`（邮箱）会误命中"],



            ["名字后不能是词字符", "否则 `@第三把椅子们` 会命中「第三把椅子」——"



             "中文没有词边界，只能靠左右字符判断"],



            ["只认前缀 + 完整名字", "否则 `@三把椅子` 也命中，唤起变得不可预测"],



            ["名字内部允许空格", "「第三 把椅子」是排版差异，不是另一个名字"],



        ],



        [4.4, 11.8], size=9)



    b.body("中文的「词字符」不能只用 `isalnum()` 判断——「椅」不是字母，"



           "要单独判 CJK 码位。")



    b.h3("12.4.1d  唤起之后的三条指令")



    b.body("`chair.dispatch(text)` 识别跟在称呼后面的三个指令，其余按闲聊处理。")



    b.table(



        ["指令", "行为"],



        [



            ["`记一下 / 记下 / 记住 <内容>`", "显式写入一条记忆"],



            ["`忘一下 / 删掉 / 忘记 <内容>`", "显式删除一条记忆（按内容找，不要求用户知道 id）"],



            ["`翻译`", "翻译当前调解会话"],



        ],



        [6.0, 10.2], size=9)



    b.body("「记一下」里，**用户已经替你做完了确认**这一步；"



           "但「这条属于什么类型、是关于谁的」仍由模型判，"



           "**写到哪一层仍由门禁裁决**：")



    b.code([



        "@第三把椅子 记一下 11 月 20 号一起去看展   -> 约定 -> shared",



        "@第三把椅子 记一下 我在考虑要不要换工作     -> 情绪 -> p_A",



    ], caption="显式指令也要过门禁（实测，真实模型）")



    b.note("命令面故意很窄", "误触发一次「记一下」就把闲聊写进记忆了。"



           "所以只认这几个固定开头词，别的按闲聊处理。")



    b.h3("12.4.2  返回类型的关键字段")



    b.table(



        ["类型", "字段", "宿主通常用它做什么"],



        [



            ["ChatReply", "text / state / wants_continue / addressing_partner / "



                          "tools_used / wrote / pending / degraded / elapsed_ms",



             "渲染回复；state 决定 UI 语气；pending 弹「要记住吗」；"



             "degraded 决定要不要提示「我这边有点卡」"],



            ["PendingMemory", "text / scope / fact_type",



             "展示待确认条目；确认后交给 chair.confirm()"],



            ["TranslationResult", "text_for_a / text_for_b / degraded / reason / "



                                  "attempts / critique；方法 for_user(user)",



             "两侧各拿一份；degraded 时给一句「暂时没法翻译」而不是硬撑"],



            ["CritiqueResult", "passes / ok / summary / issues；属性 blocking",



             "决定这段输出能不能直接呈现给用户"],



            ["SessionInfo", "session_id / phase / members / submitted / statements / "



                            "translation；属性 ready",



             "驱动调解 UI 的状态机；ready 决定能不能调 translate"],



            ["ProactiveMessage", "body / basis / key / ok",



             "展示主动消息；basis 是透明度要求（每条都要有依据）"],



        ],



        [2.6, 7.0, 6.6], size=8.5)



    b.note("为什么 pending 不直接给 scope 就能写", "PendingMemory 里带着 scope，"



           "但那只是**候选层**。真正写入时仍然过门禁——"



           "宿主不能靠「把 scope 改成 shared」绕过「约定需要双方确认」这条规则。"



           "换句话说：宿主可以决定要不要记，不能决定记到哪一层。")



    b.h2("12.5  可插拔存储")



    b.body("引擎层只认 Storage 协议里的方法，不认「存储就是一个目录」。"



           "换实现 = 换一个类，宿主项目不用改引擎一行。")



    b.table(



        ["后端", "落盘", "需要 numpy", "检索", "多进程共享", "适合"],



        [



            ["FileStorage", "是（MD + 向量分片）", "是",



             "向量 + 关键词混合", "是（文件锁 + 原子写）", "正式使用，需要记住"],



            ["InMemoryStorage", "否", "否", "仅关键词兜底", "否", "测试、演示、一次性会话"],



            ["宿主自定义", "宿主决定", "宿主决定", "宿主决定", "宿主决定", "记忆已经在自己的 DB 里"],



        ],



        [2.8, 2.8, 2.2, 2.8, 3.0, 2.6], size=9)



    b.h3("12.5.1  文件后端的目录结构")



    b.code([



        "root/",



        "  memories/",



        "    shared/*.md        双方可见",



        "    p_A/*.md           A 私密",



        "    p_B/*.md           B 私密",



        "    index/*.npy        向量分片（派生，可随时重建）",



        "  state/users/*.json   主动消息状态（待说出的分量 / 开口门槛）",



        "  .mediation/*.json    调解会话",



    ], caption="全部在 root 下面，不碰工作目录")



    b.body("MD 依然是唯一真相源，向量分片只是派生索引——"



           "删掉 index 目录不会丢任何记忆，下次启动重建即可。"



           "这条性质在插件层同样成立：**宿主的备份策略只需要备份 MD。**")



    b.h2("12.6  可插拔端点")



    b.body("换供应商应该只是换个参数。端点用 `Provider` 描述，"



           "`build()` 产出一个 `Target`——引擎只认 `Target` 的形状，"



           "不关心它背后是谁。")



    b.code([



        "chair = ThirdChair(",



        "    provider=openai_compatible(",



        "        base_url=\'https://api.deepseek.com/v1\',",



        "        model=\'deepseek-chat\',",



        "        api_key=DEEPSEEK_KEY,",



        "        supports_json_schema=True,     # 真正支持 response_format 的端点",



        "        max_output_tokens=2400,          # 推理模型的思维链也占这个额度",



        "        timeout_s=90,",



        "    ),",



        ")",



    ])



    b.body("也可以完全自己实现端点，只要满足 `Target` 的形状。"



           "这一点让宿主项目可以把它已有的模型网关直接接进来——"



           "不必为了用这套能力再单独申请一个供应商账号。")



    b.code([



        "class MyTarget:",



        "    name = \'my-target\'",



        "    is_local = False",



        "    supports_json_schema = False",



        "",



        "    def chat(self, messages, *, schema=None, temperature=0.35,",



        "             max_tokens=400, timeout_s=30.0, purpose=\'chat\',",



        "             tools=None, tool_choice=None):",



        "        ...   # 返回 {\'content\': str, \'usage\': dict,",



        "               #         \'tool_calls\': [...], \'finish_reason\': str}",



        "",



        "chair = ThirdChair(target=MyTarget())",



    ])



    b.note("端点只要满足形状，同步还是异步都行",



           "引擎不关心传输层是不是异步。需要真正的非阻塞传输"



           "（同时压几百个请求）时，宿主可以实现一个异步 Target 接进来。")



    b.h2("12.7  同步与异步")



    b.body("引擎是同步的（HTTP 层用标准库 urllib，见 4.4.1 的依赖锁定）。"



           "所以异步外观的做法是把调用放进工作线程——"



           "**不阻塞事件循环**，这是塞进 web 后端最省事的接法。")



    b.code([



        "from tc.plugin import AsyncThirdChair",



        "",



        "chair = AsyncThirdChair.create(",



        "    provider=openai_compatible(base_url=..., model=..., api_key=...),",



        "    root=Path(\'./data\'),",



        ")",



        "",



        "async def handle(req):",



        "    reply = await chair.chat(req.text, user=req.user)",



        "    return {\'reply\': reply.text, \'state\': reply.state}",



    ])



    b.body("异步版的方法与同步版一一对应，返回 awaitable。"



           "`memory` / `mediation` / `proactive` 三个能力入口是共享的，"



           "不需要另做一套异步 API。")



    b.h2("12.8  边界在插件层的继承")



    b.body("这一节回答 12.1 的第二个问题：嵌进去之后，"



           "产品承诺的那些边界还在不在。")



    b.table(



        ["边界", "在插件层的实现", "宿主能不能关掉"],



        [



            ["私密内容不出网",



             "检索工具只读 ctx.allowed_scopes 里的层；"



             "若某次请求注入了私密层而目标是远端模型，Client 直接抛 PrivacyViolation",



             "!不能。这是红线，不是配置项"],



            ["层由代码裁决",



             "tc/memory/gate.py 决定写 shared 还是 p_A；"



             "模型与调用方都只能建议",



             "!不能"],



            ["翻译前必须收齐双方陈述",



             "assert_translatable 是硬门，状态不对直接抛 MediationProtocolError",



             "!不能"],



            ["审稿是独立的第二次调用",



             "Critic 一次独立上下文调用；不是同一次生成里的自我检查",



             "!不能"],



            ["模型自由决定「查什么」",



             "Agent 工具循环；模型可以自己决定检索词、可以迭代",



             "—（这是能力，不是限制）"],



        ],



        [3.4, 8.8, 4.0], size=9)



    b.note("关于 is_local 这个字段", "插件的 `Provider` 有一个 `is_local` 标记，"



           "它决定隐私闸门是否放行远端调用。"



           "宿主可以把它设成 False（正常的远端端点），"



           "但不能通过它把「私密内容发往远端」这件事变成默认行为——"



           "私密层注入远端是抛异常，不是降级、不是警告。"



           "**私密层是本地模型的能力，不是模型调用时的一个参数。**")



    b.h2("12.9  验证")



    b.body("这一章的每一条主张都有对应的可执行验证，不是设计意图的描述。")



    b.table(



        ["主张", "验证", "结果"],



        [



            ["零布局依赖", "扫描插件层源码，断言不出现 load_config( / load_env(",



             "~通过"],



            ["零全局副作用", "构造插件前后比对 os.environ 快照", "~通过"],



            ["零工作目录写入", "在空目录里构造插件，断言目录里没有多出文件", "~通过"],



            ["惰性依赖", "子进程 import tc.plugin 后检查 numpy 不在 sys.modules", "~通过"],



            ["同步 + 异步双 API", "asyncio.run 跑通异步 chat / translate", "~通过"],



            ["可插拔存储", "文件 / 内存 / 自定义三种后端跑同一组行为断言", "~通过"],



            ["分层隔离", "A 写入私密层后，B 检索同词命中 0 条", "~通过"],



            ["调解硬门", "只提交一方就调 translate，抛 MediationProtocolError",



             "~通过"],



            ["边界继承", "与终端层共用同一套 scope / gate / session 代码", "~通过"],



            ["终端即插件的第一个用户", "扫源码：终端只 import 公开层；"



             "App 不自己 new 引擎对象", "~通过"],



            ["能力只有一份实现", "终端的九个命令全部映射到插件公开 API，"



             "无第二套实现", "~通过"],



        ],



        [3.2, 8.8, 4.2], size=9)



    b.body("三条实测脚本各管一段：")



    b.table(



        ["脚本", "测什么", "结果"],



        [



            ["python -m unittest discover -s tests -t tests",



             "208 个单元测试（含一组专门守住「插件不污染宿主」的用例）",



             "~208/208 通过"],



            ["python tools/terminal_test.py",



             "终端：真的起进程、真的敲命令、真的两个进程通过共享目录协调",



             "~31/31 通过"],



            ["python tools/scenario_test.py",



             "产品语义：五个场景对着真实模型跑一遍", "~30/30 通过"],



        ],



        [6.0, 6.6, 3.6], size=9)



    b.note("终端实测抓到的一个致命 bug",



           "状态机里 `COLLECTED → TRANSLATED` 这一步从来没人设置，"



           "`handoff()` 直接抛「当前阶段不能退场」，"



           "**翻译正文在终端里一次都没有显示过**——那是这个产品的招牌场景。"



           "这个 bug 是终端实测抓出来的，场景实测抓不到"



           "（场景实测直接调引擎，不经过 CLI 的翻译呈现路径）。"



           "这正是「两种测试各管一段」的意义。")



    b.h2("12.10  这一章没有解决什么")



    b.body("写清楚边界比夸大覆盖范围重要。以下三件事插件化**没有**解决：")



    b.table(



        ["没解决的", "为什么", "归谁"],



        [



            ["跨设备（10.2 的 L1 档）",



             "插件层解决的是「能力如何交付」，不是「两台设备如何同步」。"



             "跨机仍然需要 4.2.5 / 4.2.6 设计的中枢",



             "第 4 章的中枢设计"],



            ["图形界面", "12.2 明确不做 UI；插件层不提供界面，"



             "由宿主自己渲染——这是刻意的：界面是宿主的事",



             "后续形态"],



            ["产品化（安装、升级、许可、账号）",



             "插件层是「能力交付给开发者」，不是「产品交付给最终用户」。"



             "两者的差距在 8.2 的产品级风险里列着",



             "第 8 章与 10.2"],



        ],



        [3.6, 8.8, 3.8], size=9)



    b.body("换句话说：**插件化是把能力交出去，不是把产品交出去。**"



           "它让「第三把椅子」的能力可以被别人的产品用上，"



           "但「第三把椅子」本身作为完整产品的路还在 10.2 的 L1 / L2 上。")



    b.h2("12.11  与既有章节的关系小结")



    b.table(



        ["既有章节", "被本章改变的部分", "未被改变的部分"],



        [



            ["4.1 架构 / 4.12 流程全景",



             "增加「插件层」这一层；引擎本身不动",



             "九步骨架、决策权归属、一次调用的数据流"],



            ["4.5 记忆",



             "存储从「目录」抽象成协议；增加统一条目视图",



             "MD 真相源、向量分片、混合检索、门禁规则"],



            ["4.4 模型层",



             "端点从「配置里的两项」抽象成可注入对象",



             "路由规则、隐私闸门、降级链、预算熔断"],



            ["4.8 调解",



             "增加 COLLECTED → TRANSLATED 这一步（原本缺失，导致翻译不呈现）",



             "Step 3 硬门、渲染模板、审稿流程"],



            ["5 工程问题",



             "新增 E40「交付形态与嵌入边界」八条约束",



             "其余工程约束不变"],



            ["10 形态路线",



             "L1 / L2 的形态可以基于插件层实现，但本章不改变路线",



             "三档形态的划分与「必须补齐什么」"],



        ],



        [3.6, 6.6, 6.0], size=9)



