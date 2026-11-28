# -*- coding: utf-8 -*-
"""项目启动书 · 第 11-12 章：数据格式与存储 / 接口契约。"""

from __future__ import annotations

import project_gen


def build(b) -> None:
    # ================================================================
    b.h2('12  数据格式与存储')

    b.body('这一章是**契约**——格式一变，检索、审计、迁移全要跟着改。'
           '所以格式在这里定死，实现细节在代码里。')

    b.h3('12.1  目录结构')

    b.code([
        '第三把椅子/',
        '├─ src/tc/                 # 代码（可嵌入的那部分都在这里）',
        '├─ tests/                  # 544 个单元测试',
        '├─ tools/                  # 评测与运维脚本',
        '├─ prompts/                # 提示词（版本化）',
        '├─ memories/               # ★ 记忆真相源（与代码分离）',
        '│  ├─ shared/              #   双方可见',
        '│  ├─ p_A/                 #   A 的私密层',
        '│  ├─ p_B/                 #   B 的私密层',
        '│  ├─ impressions/         #   L2 印象（按观察者分）',
        '│  ├─ episodes/            #   L3 情景段（原文）',
        '│  ├─ hints/               #   提示收件箱（inbox_A / inbox_B）',
        '│  ├─ index/               #   向量分片（派生，可重建）',
        '│  └─ .locks/              #   文件锁',
        '├─ state/                  # 运行状态（用户状态、预算、密钥保管库）',
        '├─ logs/                   # 日志 + 去向记录',
        '├─ config.toml             # 配置（密钥不在这里）',
        '└─ .env                    # 密钥兜底（已 gitignore）',
    ], caption='目录结构')

    b.note('记忆与代码分离',
           '`memories/` 是**数据**，`src/` 是**代码**。'
           '删代码重写不丢记忆；换机器迁移只搬 `memories/`。', 'info')

    b.h3('12.2  记忆文件（L1 事实）')

    b.body('一个作用域一个 MD 文件，YAML front matter + Markdown 正文：')

    b.code([
        '---',
        'scope: p_A',
        'owner: A',
        'created: 2026-11-23T13:47:48.232647+00:00',
        'updated: 2026-11-23T13:47:48.232647+00:00',
        'format_version: 2',
        '---',
        '',
        '## 2026-11-23 · 新记忆',
        '',
        '- [情绪] 用户近期工作压力较大，直属 leader 频繁催进度。',
        '  {"mentions": 1, "mentioned_at": ["2026-11-23"],',
        '   "last_updated": "...", "topic": ["工作压力"]}',
    ], caption='memories/p_A/2026-11-23-情绪-265945.md')

    b.bullet('**每条记忆一行**，以 `- [类型] 内容` 开头。')
    b.bullet('**类型**是结构化标签（约定 / 计划 / 纪念日 / 偏好 / 事件 / 情绪），'
             '不是散文描述。')
    b.bullet('**行尾 JSON** 存时间与频次：'
             '提过几次、什么时候提的、最后一次更新、话题标签。'
             '这些字段让「这个是不是新话题」「这个是不是说过很多遍」'
             '**可以算**，不用模型去猜。')
    b.bullet('**为什么是 MD 而不是 JSON**：'
             '人能读、能手改、能 diff；'
             '而且它天然是**追加式**的——'
             '时间顺序就是文件顺序，检索时按行切块。')

    b.h3('12.3  向量分片（派生索引）')

    b.code([
        '{',
        '  "format_version": 2,',
        '  "file": "p_A/2026-11-23-情绪-265945.md",',
        '  "scope": "p_A",',
        '  "md_hash": "92a6d87af17e6c68...",   # ← 源文件哈希',
        '  "model": "bge-small-zh-v1.5",',
        '  "model_sha256": "69a0b846f4f116b5",  # ← 模型换了要能发现',
        '  "dim": 512,',
        '  "count": 1,',
        '  "chunks": [',
        '    {"id": 0, "text": "...", "content_hash": "2659455e",',
        '     "line_start": 11, "fact_type": "情绪"}',
        '  ]',
        '}',
    ], caption='memories/index/<scope>__<name>.md.meta.json')

    b.bullet('**`.vec.npy`**：numpy 数组，形状 `(chunk 数, dim)`，'
             '与 `.meta.json` 同名同生命周期。')
    b.bullet('**增量重建**：启动时比对 `md_hash`——'
             '没变就跳过，变了只重算这个文件；'
             '模型 `model_sha256` 变了就整个索引重算。')
    b.bullet('**删除即失效**：源文件删了，索引条目同步消失。'
             '索引里没有任何**独立存在**的事实。')

    b.h3('12.4  情景段（L3）')

    b.code([
        '---',
        'scope: p_A',
        'episode_id: ep_20261123_134748_dfa0',
        'topic: 工作压力',
        'session_id: default',
        'started_at: 2026-11-23T13:47:48.274556+00:00',
        'ended_at: ',
        'turns: 2',
        'closed_reason: ',
        '---',
        '',
        '## ...T13:47:48Z · user',
        '',
        '我最近工作压力挺大的，leader 天天催进度。',
        '',
        '## ...T13:47:48Z · assistant',
        '',
        '天天被催着，这种感觉挺不好受的。进度那边是卡在哪一步...',
    ], caption='memories/episodes/p_A/ep_*.md')

    b.bullet('**原文照存**，不摘要。'
             '要读「当时到底怎么说的」，读的就是这一段。')
    b.bullet('**按话题聚段**：一个 `episode` = 一件事的一次对话。'
             '`closed_reason` 空着说明这段还没结束。')

    b.h3('12.5  印象（L2）')

    b.bullet('**按观察者分**：`p_A` 与 `p_B` 各一套，**没有 shared**。')
    b.bullet('**可变的**：每条印象有证据计数、版本号、更新时间、'
             '置信度衰减。下次有新证据就升版；长期没证据就衰减。')
    b.bullet('**可否认**：`/impressions deny <主题词>` 一键作废。'
             '对人的刻板印象必须能被本人推翻，否则就是标签化。')

    b.h3('12.6  提示（Hints）')

    b.bullet('**按收件方分目录**：`hints/inbox_A/`、`hints/inbox_B/`。'
             '单向通道——A 写的提示只会出现在 B 的收件箱。')
    b.bullet('**每条提示带**：正文、`basis`（依据）、'
             '`label`（类别标签）、`note`（审稿结论）、状态。')
    b.bullet('**投递出去的那一份是减过料的**：'
             '只有正文、类别、时间、向量；'
             '`basis`（依据原话里的哪个意思）与审稿结论'
             '**留在发件人这边，不发出去**——'
             '收件方拿到就等于拿到了对方的原话意思。')
    b.bullet('**收件方有四道门槛**：'
             '查不到提示内容（H-1）、'
             '不能把它说出来（H-2）、'
             '不能拿它回答「TA 说过什么」（H-3）、'
             '不能把它存进记忆（H-4）。'
             '详见《技术规格》1.2。')
    b.bullet('**没有「已读回执」**：'
             '对方**看不到**这条提示的存在，'
             '也不知道对方 AI 读过没有。'
             '这是产品设计，不是技术缺陷——'
             '一旦有回执，关系就从「被惦记」变成「被监视」。')

    b.h3('12.7  状态与配置')

    b.table(
        ['文件', '装什么', '谁写'],
        [
            ['`config.toml`', '模型端点、阈值、预算、路径', '人'],
            ['`state/users/A.json`', '用户状态（勿扰、计数、最近活跃）', '程序'],
            ['`state/budget.json`', '今日/本月调用与花费', '程序'],
            ['`state/keyring.bin`', 'DPAPI 加密的密钥', '`tools/set_key.py`'],
            ['`state/privacy.json`', 'AI 能不能用你的私下话', '程序'],
        ],
        [4.6, 6.4, 4.0], size=9)

    b.h3('12.8  格式版本与迁移')

    b.bullet('每个文件都带 `format_version`。当前是 **2**。')
    b.bullet('**版本升级是显式的**：读的时候发现版本不对，'
             '走迁移函数；迁移失败就**明确报错**，'
             '不猜、不静默丢数据。')
    b.bullet('**索引是最容易变的**：`format_version` 一变，'
             '`memories/index/` 整个删掉重建即可，'
             '因为它是派生物。')

    b.h3('12.9  写入的原子性')

    b.table(
        ['场景', '做法'],
        [
            ['同一时刻两个进程写同一作用域', '目录级文件锁串行化'],
            ['写到一半断电', '先写 `.tmp` 再 rename（POSIX/Windows 皆原子）'],
            ['写完索引写崩', '索引可重建，不影响真相源'],
            ['提示投递中断', '状态机标记「待投递」，重试幂等'],
        ],
        [6.0, 9.0], size=9)

    project_gen.gen_11(b)        # 11.10 详细配置与数据结构

    # ================================================================
    b.h2('13  接口契约')

    b.body('这一章是**对外承诺**。'
           '任何改动都要先改这里，再改实现——'
           '宿主是按这份文档接的。')

    b.h3('13.1  三十秒上手')

    b.code([
        'from tc.plugin import ThirdChair, openai_compatible',
        '',
        'chair = ThirdChair(',
        '    provider=openai_compatible(',
        '        base_url="https://api.minimaxi.com/v1",',
        '        model="MiniMax-M2.7-highspeed",',
        '        api_key=MY_KEY,',
        '    ),',
        '    root=Path("./data"),   # 记忆落这里；不给就用内存存储',
        ')',
        '',
        'reply = chair.chat("今天做了红烧肉")',
        'print(reply.text)',
        '',
        'result = chair.translate(a_said="你每次都说下次。",',
        '                          b_said="我最近真的很忙。")',
        'print(result.for_user("A"))',
    ], caption='最小可用示例')

    b.note('这就是「不需要大改核心代码」的含义',
           '宿主只需要三样东西：**一个端点**、**一个存储位置**、**一次调用**。'
           '不需要改宿主自己的模型层、不需要改宿主的数据流、'
           '不需要在宿主里插任何钩子。', 'info')

    b.h3('13.2  入口与生命周期')

    b.table(
        ['参数', '作用', '不给会怎样'],
        [
            ['`provider` / `target`', '模型端点', '没有远端就没有对话'],
            ['`root` / `storage`', '记忆落盘位置', '退到内存存储（重启即失忆）'],
            ['`session_store`', '会话（历史对话）', '退到内存'],
            ['`state_store`', '用户状态', '退到内存'],
            ['`mode` / `user`', '形态与当前身份', 'chat / A'],
            ['`name` / `aliases`', '@唤起用的名字', '默认「第三把椅子」'],
            ['`mention_prefix`', '@前缀', '`@`'],
            ['`cloud_private`', 'AI 能不能用你私下说过的话',
             '**默认关**（代码层默认禁止私密内容出网）'],
            ['`embedder` / `top_k` / `cosine_floor`', '检索参数', '用默认'],
            ['`proactive_config`', '主动消息阈值', '用默认'],
        ],
        [4.4, 5.0, 5.6], size=9)

    b.bullet('**同步与异步两套 API，形状相同**：'
             '`ThirdChair` 与 `AsyncThirdChair`，'
             '后者用 `await`。宿主是异步栈就用异步，反之亦然。')
    b.bullet('**上下文管理器**：`with ThirdChair(...) as c:` 自动关。')
    b.bullet('**生命周期只有一个**：构造 -> 用 -> 关。'
             '没有「注册全局钩子」这类会污染宿主的行为。')

    b.h3('13.3  能力 API')

    b.table(
        ['入口', '能做什么', '关键方法'],
        [
            ['`chair.chat(msg)`', '一次陪伴对话（含检索、记忆写入、报告）',
             '`addressed` / `state` / `wrote` / `pending` / `degraded`'],
            ['`chair.memory`', '记忆读写查删',
             '`remember` / `search` / `list` / `forget` / `shared`'],
            ['`chair.mediation`', '冲突翻译',
             '`create` / `join` / `submit` / `translate` / `current`'],
            ['`chair.proactive`', '主动消息',
             '`plan` / `candidates` / `compose` / `mark_sent` / `set_quiet`'],
            ['`chair.carry`', '转达账本', '`request` / `list` / `withdraw`'],
            ['`chair.observation_view()`', '设备观察视图',
             '`mine` / `shared_with_me` / `my_share`'],
            ['`chair.start_date_mode()`', '约会模式',
             '`end_date_mode` / `mark_date_mode_restored`'],
            ['`chair.set_persona(key)`', '性格切换', '`list_personas` / `persona`'],
            ['`chair.new_session()` / `resume_session()`', '会话管理',
             '`list_sessions` / `history`'],
            ['`chair.set_observe(True)`', '观察模式',
             '`list_observed` / `approve_observed`'],
            ['`chair.last_report()`', '去向记录', '`reports`'],
            ['`chair.mentions(text)`', '@唤起判定', '`is_addressed`'],
            ['`chair.sync()`', '把状态刷到存储', '—'],
        ],
        [4.0, 5.4, 5.6], size=8.5)

    b.h3('13.4  返回类型')

    b.table(
        ['类型', '关键字段', '宿主最该看哪个'],
        [
            ['`ChatReply`', '`text` / `addressed` / `state` / `tools_used` / '
                            '`wrote` / `pending` / `degraded` / `guarded`',
             '`degraded`（这条是不是降级文案）、`guarded`（被安全闸门改过）'],
            ['`PendingMemory`', '`text` / `scope` / `fact_type` / `relay_text`',
             '交给用户点头；`chair.confirm(...)` 才落盘'],
            ['`TranslationResult`', '`text_for_a` / `text_for_b` / `degraded` / '
                                    '`reason` / `attempts`',
             '`for_user(who)`；`degraded` 为真表示翻译没成，别硬用'],
            ['`SessionInfo`', '`phase` / `submitted` / `statements` / `translation`',
             '`ready`（两边都交齐了没）'],
            ['`ProactiveMessage`', '`body` / `basis` / `degraded`',
             '`basis` 要一起显示'],
            ['`CritiqueResult`', '`passes` / `issues` / `summary`',
             '`blocking`（严重级别的问题）'],
            ['`CommandResult`', '`ok` / `message`', '脚本可以断言'],
        ],
        [3.4, 6.6, 5.0], size=8.5)

    b.note('为什么返回类型要这么「厚」',
           '宿主需要区分「模型正常回的」「降级兜底的」「被安全闸门改过的」。'
           '如果只返回一个字符串，宿主就没法做 UI 分支、'
           '也没法在日志里统计降级率。'
           '**状态必须是字段，不能让人从散文里推断。**', 'info')

    b.h3('13.5  @唤起')

    b.bullet('**判定放在代码里，不交给模型**：'
             '「模型看到了但忍住不说」不可靠，'
             '「模型没看到但说了」更糟。')
    b.bullet('**主名 + 别名**：`MentionSpec(names=(name,)+aliases, aliases=..., '
             'prefix="@")`。')
    b.bullet('**结果结构**：`Mention` 带 `addressed` / `mention_name` / `matched`。'
             '宿主可以自己决定：被 @ 才说话，还是无论何时都听。')
    b.bullet('**聊天记录里的名字**（比如「叫 TA 陪陪我」里正好有别名）'
             '**不会**误触发——'
             '唤起必须在**句首**、带前缀、后面跟分隔符。')

    b.h3('13.6  存储与端点')

    b.table(
        ['接口', '默认实现', '内存实现', '用途'],
        [
            ['`Storage`', '`FileStorage`（MD + 索引）', '`InMemoryStorage`',
             '事实、印象、情景、提示、索引'],
            ['`SessionStore`', '`FileSessionStore`', '`InMemorySessionStore`',
             '会话与对话历史'],
            ['`Provider`', '宿主显式传入', '`MockTarget`（测试用）',
             '模型端点'],
        ],
        [3.0, 4.6, 4.0, 3.4], size=9)

    b.bullet('**插件不读 `config.toml`**——那是本项目的布局，不是插件的。')
    b.bullet('**插件不读 `.env`、不改 `os.environ`**——'
             '宿主有自己的密钥管理，插件擅自改环境变量会污染宿主。')
    b.bullet('**插件不探测本地模型**——探测要发一次网络请求，'
             '嵌进别人的启动流程里会平白多几秒。')

    b.h3('13.7  版本与兼容')

    b.bullet('**语义化版本**：`tc.plugin.__version__`（当前 0.3.0）。')
    b.bullet('**破坏性变更 = 主版本号**：删字段、改字段含义、改默认行为。')
    b.bullet('**新增能力 = 次版本号**；修 bug = 修订号。')
    b.bullet('**返回类型只加不改**：新字段可选、带默认值，'
             '老宿主读老字段不受影响。')

    project_gen.gen_12(b)        # 12.8 详细数据结构与 API