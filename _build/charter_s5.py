# -*- coding: utf-8 -*-







from charter_lib import *







from docx.shared import Pt, Cm, RGBColor







from docx.enum.text import WD_ALIGN_PARAGRAPH







def build(b):







    d = b.doc







    # ================= APPENDIX A =================







    b.h1("附录 A  接口契约")







    b.body("本附录是第 4 章的代码化形式，可直接作为开发起点。"







           "所有跨模块调用只经过下列接口；新增功能必须复用已有接口，"







           "而不是绕过它们另开一条通路。")







    b.h2("A.1  核心数据结构")







    b.code([







        "# tc/memory/scope.py",







        "Scope = Literal[\"shared\", \"p_A\", \"p_B\"]",







        "",







        "@dataclass(frozen=True)",







        "class Context:",







        "    mode: Literal[\"chat\", \"private\", \"mediation\"]",







        "    user: str",







        "    allowed_scopes: frozenset[Scope]      # 由 ALLOWED 表派生，不可手工改",







        "    extra_material: tuple[str, ...] = ()   # 调解时双方本次陈述",







        "",







        "@dataclass(frozen=True)",







        "class Hit:",







        "    scope: Scope",







        "    file: str",







        "    line_start: int",







        "    text: str",







        "    cosine: float",







        "    keyword: float",







        "    score: float",







        "    fact_type: str                          # 约定|计划|纪念日|偏好|事件|情绪",







    ])







    b.h2("A.2  记忆层")







    b.code([







        "# tc/memory/store.py",







        "@dataclass",







        "class Fact:",







        "    type: str",







        "    content: str",







        "    subject: str | None = None",







        "    event_date: date | None = None",







        "    confidence: float = 0.0",







        "    needs_confirmation: bool = False",







        "    request_promote: bool = False          # 模型不能直接改 scope，只能「请求」",







        "    belongs_to: str | None = None",







        "    confirmed_by_both: bool = False",







        "",







        "def extract_facts(text: str) -> list[Fact]: ...        # 模型抽取；结构里没有 scope",







        "def decide_scope(fact: Fact, ctx: Context) -> Scope: ...",







        "def persist(fact: Fact, scope: Scope) -> MemoryRecord: ...",







        "def forget(record_id: str, ctx: Context) -> None: ...  # 精确到条目",







        "",







        "# tc/memory/retrieve.py",







        "def embed(texts: list[str]) -> np.ndarray: ...          # (n, 512) 已归一化",







        "def retrieve(query: str, ctx: Context, top_k: int = 8) -> list[Hit]: ...",







        "def keyword_score(text: str, query: str) -> float: ...",







    ])







    b.h2("A.3  模型层")







    b.code([







        "# tc/llm/client.py —— 全系统唯一的模型调用出口，本地与远端共用一个接口",







        "class Target(Protocol):",







        "    name: str",







        "    is_local: bool              # 隐私闸门靠它判断能不能出网",







        "",







        "    async def chat(self, messages, *, schema, temperature,",







        "                   max_tokens, timeout_s, stream) -> dict: ...",







        "",







        "def chat(",







        "    messages: list[dict],",







        "    *,",







        "    schema: dict | None = None,        # 传入则要求 JSON Schema 输出",







        "    temperature: float = 0.35,",







        "    num_ctx: int = 8192,",







        "    purpose: str = \"chat\",            # chat|judge|translate|extract",







        "    ctx: Context | None = None,          # 用于隐私闸门",







        ") -> dict:",







        "    target = router.pick(purpose, ctx)   # 见 llm/router.py",







        "    # —— 隐私闸门：代码级断言，不依赖模型自觉 ——",







        "    if ctx and ctx.injected_scopes & PRIVATE_SCOPES and not target.is_local:",







        "        raise PrivacyViolation(f\"私密上下文禁止发往 {target.name}\")",







        "    try:",







        "        return target.chat(messages, schema=schema, ...",







        "                            temperature=temperature, max_tokens=max_tokens,",







        "                            timeout_s=timeout_s)",







        "    except Exception as e:",







        "        return degrade(purpose, e)       # 见 4.4.6 的降级链",







        "",







        "# tc/llm/router.py —— 路由由代码决定，不由模型决定",







        "RULES = {",







        "    \"translate\":         \"remote\",   # 调解翻译一律远端",







        "    \"emotional_restate\": \"remote\",",







        "    \"chat\":             \"local\",    # 日常陪伴一律本地",







        "    \"judge\":            \"local\",",







        "    \"extract\":          \"local\",",







        "}",







        "",







        "def pick(purpose: str, ctx: Context | None) -> Target:",







        "    want = RULES[purpose]",







        "    if ctx and ctx.injected_scopes & PRIVATE_SCOPES:",







        "        want = \"local\"                # 隐私优先，压过任务偏好",







        "    return LOCAL if want == \"local\" else REMOTE",







        "",







        "# tc/llm/budget.py —— 成本熔断",







        "def allow_remote_call() -> bool:",







        "    st = load_budget()",







        "    if st.daily_calls >= config.daily_remote_calls:",







        "        return False",







        "    if st.month_usd >= config.monthly_usd:",







        "        return False",







        "    st.daily_calls += 1; st.month_usd += estimate_cost(...)",







        "    save_budget(st)",







        "    return True",







    ])







    b.h2("A.4  调解模块")







    b.code([







        "# tc/mediation/session.py",







        "class Phase(str, Enum):",







        "    IDLE = \"IDLE\"",







        "    COLLECTING = \"COLLECTING\"",







        "    COLLECTED = \"COLLECTED\"",







        "    TRANSLATED = \"TRANSLATED\"",







        "    HANDSOFF = \"HANDSOFF\"",







        "    ABANDONED = \"ABANDONED\"",







        "",







        "@dataclass",







        "class Session:",







        "    session_id: str",







        "    members: list[str]",







        "    phase: Phase",







        "    submitted: dict[str, bool]",







        "    statements: dict[str, str | None]",







        "    deadline: datetime",







        "",







        "def create_session(members: list[str], now: datetime) -> Session: ...",







        "def join(session_id: str, user: str) -> Session: ...",







        "def submit(session_id: str, user: str, text: str) -> Session: ...",







        "def translate(session: Session) -> Translation:",







        "    if session.phase != Phase.COLLECTED:",







        "        raise MediationProtocolError(f\"illegal phase {session.phase}\")",







        "    if not all(session.submitted.values()):",







        "        raise MediationProtocolError(\"not both submitted\")",







        "    ...",







        "",







        "def advance(session: Session, now: datetime) -> Session:",







        "    \"\"\"按超时与阶段迁移规则推进会话；是唯一改变 phase 的地方。\"\"\"",







        "    ...",







        "",







        "# tc/mediation/translate.py",







        "def translate_structured(session: Session) -> dict: ...   # JSON Schema 输出",







        "def render(payload: dict, viewer: str, peer: str) -> str: ...",







        "def guard(text: str) -> GuardResult: ...                 # 禁止词表",







        "def check_symmetry(t_a: str, t_b: str) -> SymmetryReport: ...",







    ])







    b.h2("A.5  主动消息模块")







    b.code([







        "# tc/proactive/gate.py",







        "@dataclass",







        "class UserState:",







        "    missing_value: float = 0.0        # 0..100",







        "    threshold: float = 30.0           # 20..100",







        "    last_outbound_at: datetime | None = None",







        "    quiet_until: datetime | None = None",







        "    sent_keys: list[str] = field(default_factory=list)   # 最近 20 条",







        "",







        "def tick(now: datetime) -> list[Outbound]: ...",







        "def should_send(state: UserState, now: datetime) -> bool: ...",







        "def collect_candidates(state: UserState, now: datetime) -> list[Candidate]: ...",







        "def compose(cand: Candidate, user: str) -> Outbound: ...   # 含依据行",







        "",







        "@dataclass",







        "class Outbound:",







        "    user: str",







        "    text: str",







        "    basis: str            # 依据行，如「依据：shared/xxx.md」",







        "    key: str              # 去重键",







        "    sent_at: datetime",







    ])







    b.h2("A.8  中枢 API 契约")







    b.body("中枢的接口面窄到只有六个原语（4.2.5.2）。下面是完整契约，"







           "L1 实现时直接照此写；本阶段不实现。")







    b.code([







        "# 记录模型：中枢只存这三种类型，schema 层拒绝其他 scope",







        "{",







        "  \"id\": \"uuid\",           # 幂等去重键",







        "  \"seq\": 1042,               # 中枢分配的单调顺序号",







        "  \"pair_id\": \"hmac-sha256(密钥, pair-id)\",",







        "  \"kind\": \"entry|tombstone|statement\",",







        "  \"scope\": \"shared\",      # 只能是 shared；出现 p_A/p_B 直接 400",







        "  \"payload\": \"<密文 base64>\",",







        "  \"created_at\": \"2026-11-06T20:31:02+08:00\"   # 服务端时间 + 抖动",







        "}",







        "",







        "# 端点",







        "POST /v1/pairs/{pair_id}/records      # 幂等追加，返回分配的 seq",







        "GET  /v1/pairs/{pair_id}/deltas?since=<seq>   # 拉增量，返回 [records]",







        "GET  /v1/pairs/{pair_id}/stream?since=<seq>   # SSE 推送增量",







        "GET  /v1/pairs/{pair_id}/cursor       # 当前最大 seq（首次配对时取基线）",







        "POST /v1/pairs/{pair_id}/terminate    # 终止该对：删记录 + 销毁密钥索引",







        "",







        "# 约束",







        "# - pair_id 由客户端用密钥派生，服务端只当不透明串",







        "# - scope != 'shared' 的记录一律拒绝（schema 校验，不信任客户端）",







        "# - 记录 TTL：statement 24h / entry 90d / tombstone 180d",







        "# - terminate 后该 pair_id 立即失效，所有端点返回 404",







    ])







    b.h2("A.7  自研内核的协议形状")







    b.body("为将来可能的框架切换保留接口形状（4.3.4），但不引入任何依赖。"







           "以下四个类型共约 40 行，是我们自研内核与框架之间的全部接触面。")







    b.code([







        "# tc/core/protocol.py",







        "@dataclass",







        "class Document:",







        "    page_content: str",







        "    metadata: dict          # scope / file / line_start / fact_type / cosine",







        "",







        "class Retriever(Protocol):",







        "    def invoke(self, query: str, **kw) -> list[Document]: ...",







        "",







        "class Pipeline(Protocol):",







        "    def run(self, payload: dict) -> dict: ...",







        "",







        "@dataclass",







        "class Span:",







        "    name: str",







        "    attributes: dict",







        "    status: str             # ok | error | degraded",







        "    duration_ms: float",







        "",







        "# 若将来切到 LangChain：Document 与 Retriever 可直接对齐 langchain-core，",







        "# Pipeline 层需要重写（但总共只有 6 条链），Span 可映射为 OTel span。",







    ])







    b.h2("A.6  编排层与事件")







    b.body("对应 4.1 的分层与 4.12 的九步骨架。骨架里只有 generate 一步是 AI 参与的，"







           "其余全部是确定性代码。")







    b.code([







        "# tc/orchestrator.py —— 九步骨架的实现",







        "class Orchestrator:",







        "    def handle(self, message: str, ctx: Context) -> Reply:",







        "        # 1 形态与状态判定",







        "        ctx = self.session.resolve(ctx)              # chat / private / mediation",







        "        # 2 情绪判定（规则优先）",







        "        mood = detect(message, ctx)                    # 4.6",







        "        if mood.state == \"withdrawn\":",







        "            return self.acknowledge_only(message, ctx)  # 只回一句确认，不追问",







        "        # 3-4 检索（记忆层内部强制 scope 白名单）",







        "        hits = retrieve(message, ctx)                   # 4.5",







        "        # 5 组装上下文，并记录本次注入的 scope 集合",







        "        payload = self.build_messages(message, hits, ctx)",







        "        ctx.injected_scopes = {h.scope for h in hits}   # 隐私闸门据此判断能否出网",







        "        # 6 生成（唯一一步涉及模型；本地与远端走同一出口）",







        "        reply = llm.chat(payload, schema=RESPONSE_SCHEMA,",







        "                          purpose=\"chat\", ctx=ctx)     # 4.4",







        "        # 7 校验与渲染（纯代码）",







        "        reply = self.validate(reply)                   # 结构 / 禁止词 / 对称性",







        "        # 8 输出（进队列，不打断正在进行的输入）",







        "        self.out.emit(render(reply))",







        "        # 9 落盘与留痕（在回复发出之后，不影响感知延迟）",







        "        self.schedule(lambda: write_if_warranted(reply, message, ctx))",







        "        self.log_span(\"handle\", ctx, reply)",







        "        return reply",







        "",







        "# tc/session.py —— 形态机（唯一的形态真相源）",







        "class Session:",







        "    def resolve(self, ctx: Context) -> Context:",







        "        allowed = ALLOWED[(ctx.mode, ctx.user)]          # 4.5 的白名单表",







        "        return replace(ctx, allowed_scopes=frozenset(allowed))",







        "",







        "# tc/output_queue.py —— 单一输出通道",







        "class OutputQueue:",







        "    def emit(self, block: str) -> None: ...",







        "    def flush_before_prompt(self) -> None: ...",







    ])







    b.h2("A.8  中枢 API 契约")







    b.body("中枢的接口面窄到只有六个原语（4.2.5.2）。下面是完整契约，"







           "L1 实现时直接照此写；本阶段不实现。")







    b.code([







        "# 记录模型：中枢只存这三种类型，schema 层拒绝其他 scope",







        "{",







        "  \"id\": \"uuid\",           # 幂等去重键",







        "  \"seq\": 1042,               # 中枢分配的单调顺序号",







        "  \"pair_id\": \"hmac-sha256(密钥, pair-id)\",",







        "  \"kind\": \"entry|tombstone|statement\",",







        "  \"scope\": \"shared\",      # 只能是 shared；出现 p_A/p_B 直接 400",







        "  \"payload\": \"<密文 base64>\",",







        "  \"created_at\": \"2026-11-06T20:31:02+08:00\"   # 服务端时间 + 抖动",







        "}",







        "",







        "# 端点",







        "POST /v1/pairs/{pair_id}/records      # 幂等追加，返回分配的 seq",







        "GET  /v1/pairs/{pair_id}/deltas?since=<seq>   # 拉增量，返回 [records]",







        "GET  /v1/pairs/{pair_id}/stream?since=<seq>   # SSE 推送增量",







        "GET  /v1/pairs/{pair_id}/cursor       # 当前最大 seq（首次配对时取基线）",







        "POST /v1/pairs/{pair_id}/terminate    # 终止该对：删记录 + 销毁密钥索引",







        "",







        "# 约束",







        "# - pair_id 由客户端用密钥派生，服务端只当不透明串",







        "# - scope != 'shared' 的记录一律拒绝（schema 校验，不信任客户端）",







        "# - 记录 TTL：statement 24h / entry 90d / tombstone 180d",







        "# - terminate 后该 pair_id 立即失效，所有端点返回 404",







    ])







    b.h2("A.7  自研内核的协议形状")







    b.body("为将来可能的框架切换保留接口形状（4.3.4），但不引入任何依赖。"







           "以下四个类型共约 40 行，是我们自研内核与框架之间的全部接触面。")







    b.code([







        "# tc/core/protocol.py",







        "@dataclass",







        "class Document:",







        "    page_content: str",







        "    metadata: dict          # scope / file / line_start / fact_type / cosine",







        "",







        "class Retriever(Protocol):",







        "    def invoke(self, query: str, **kw) -> list[Document]: ...",







        "",







        "class Pipeline(Protocol):",







        "    def run(self, payload: dict) -> dict: ...",







        "",







        "@dataclass",







        "class Span:",







        "    name: str",







        "    attributes: dict",







        "    status: str             # ok | error | degraded",







        "    duration_ms: float",







        "",







        "# 若将来切到 LangChain：Document 与 Retriever 可直接对齐 langchain-core，",







        "# Pipeline 层需要重写（但总共只有 6 条链），Span 可映射为 OTel span。",







    ])







    b.h2("A.6  编排层与事件")







    b.code([







        "# tc/orchestrator.py",







        "class Orchestrator:",







        "    def handle(self, message: str, ctx: Context) -> Reply:",







        "        mood = detect(message, ctx)                     # 4.6",







        "        if mood.state == \"withdrawn\":",







        "            return self.acknowledge_only(message, ctx)",







        "        hits = retrieve(message, ctx)                    # 4.5",







        "        reply = llm.chat(self.build_messages(message, hits, ctx),",







        "                          schema=RESPONSE_SCHEMA,       # 4.4.2 合并调用",







        "                          purpose=\"chat\")",







        "        write_if_warranted(reply, message, ctx)           # 4.5.6 写入门禁",







        "        return Reply.from(reply, hits)",







        "",







        "# tc/events.py",







        "class EventBus:",







        "    def publish(self, event: Event) -> None: ...",







        "    def subscribe(self, kind: str, handler) -> None: ...",







    ])







    b.pagebreak()







    # ================= APPENDIX B =================







    b.h1("附录 B  配置与数据格式")







    b.h2("B.1  config.toml")







    b.body("用 TOML 而不是 YAML：Python 3.11+ 自带 tomllib，零依赖、有注释、"







           "解析行为有官方规范。实现阶段把原定的 YAML 改掉了——"







           "手写一个 YAML 子集解析器是长期负债，而 TOML 直接有标准解析器。")







    b.code([







        "[app]",







        "mode = \"chat\"                    # chat | private | mediation",







        "user = \"A\"",







        "",







        "[llm]",







        "base_url = \"http://127.0.0.1:11434\"",







        "model = \"qwen2.5:3b\"",







        "num_ctx = 8192",







        "temperature = 0.35",







        "timeout_s = 30",







        "keep_alive = \"10m\"",







        "",







        "[llm_remote]",







        "enabled = false",







        "provider = \"openai_compatible\"",







        "base_url = \"\"",







        "model = \"\"",







        "api_key_env = \"TC_REMOTE_API_KEY\"   # 密钥只从环境变量读",







        "timeout_s = 8",







        "max_output_tokens = 400",







        "zero_retention = false",







        "",







        "[embedder]",







        "kind = \"hash\"          # hash（零依赖，语义弱）| onnx（bge-small-zh-v1.5）",







        "model_path = \"models/embedder\"",







        "dim = 512",







        "",







        "[memory]",







        "root = \"memories\"",







        "format_version = 2",







        "top_k = 8",







        "cosine_floor = 0.35",







        "hybrid_cos = 0.6",







        "hybrid_kw = 0.25",







        "type_prior = 0.15",







        "max_entries_per_scope = 3000",







        "consolidate_ratio = 0.8",







        "",







        "[proactive]",







        "tick_seconds = 60",







        "base_rate_per_min = 0.5",







        "initial_threshold = 30",







        "min_threshold = 20",







        "max_threshold = 100",







        "quiet_threshold_delta = 25",







        "quiet_hours = 24             # 勿扰至少静默多久",







        "idle_decay_per_day = 5",







        "topic_pressure = 8",







        "interaction_damp = 0.4",







        "min_interval_hours = 6",







        "partner_inactive_days = 14",







        "",







        "[budget]",







        "daily_remote_calls = 50",







        "monthly_usd = 20",







        "on_exceed = \"degrade_to_local\"",







        "",







        "[logging]",







        "dir = \"logs\"",







        "retention_days = 14",







        "enabled = true",







        "",







        "[paths]",







        "memories = \"memories\"",







        "state = \"state\"",







        "logs = \"logs\"",







    ], caption="主配置文件")







    b.note("路径一律相对项目根解析", "配置里写的是相对路径，"







           "如果按当前工作目录解析，同一份配置在不同目录下会指向不同数据。"







           "实现阶段踩过这个坑：测试之间共享了同一个 memories 目录、互相污染，"







           "排查了很久。规则：所有路径都相对项目根（config.root）解析。", "warn")







    b.h2("B.2  用户状态文件")







    b.code([







        "# state/users/A.json",







        "{",







        "  \"user\": \"A\",",







        "  \"missing_value\": 18.5,",







        "  \"threshold\": 30.0,",







        "  \"last_outbound_at\": \"2026-11-05T21:00:00+08:00\",",







        "  \"quiet_until\": null,",







        "  \"sent_keys\": [\"shared:2026-10-12-共同约定.md#9\"],",







        "  \"feedback\": {\"comfortable\": 7, \"neutral\": 2, \"annoyed\": 0, \"no_reply\": 1},",







        "  \"updated_at\": \"2026-11-06T20:31:00+08:00\"",







        "}",







    ], caption="用户状态（每 60 秒与每次交互后原子写入）")







    b.h2("B.3  资讯池条目")







    b.code([







        "# pools/general.json",







        "[",







        "  {",







        "    \"id\": \"arg-conflict-001\",",







        "    \"title\": \"异地吵架怎么不下头\",",







        "    \"summary\": \"把指责句换成感受句的三步改写练习。\",",







        "    \"tags\": [\"沟通\", \"冲突\"],",







        "    \"sensitive\": false            # true 表示需要 awareness.md 授权",







        "  }",







        "]",







    ], caption="本地资讯池（人工维护，不接 RSS）")







    b.h2("B.4  记忆条目类型与主动消息资格")







    b.table(







        ["类型", "含义", "可触发主动消息", "可作为调解事实引用"],







        [







            ["约定", "双方商定要做的事", "~是", "!否"],







            ["计划", "有时间的安排", "~是", "!否"],







            ["纪念日", "特定日期的重要日子", "~是", "!否"],







            ["偏好", "关于某人的习惯或喜好", "!否", "!否"],







            ["事件", "已发生的事", "!否", "!否"],







            ["情绪", "当下的心情记录", "!否", "!否"],







        ],







        [2.4, 6.0, 3.9, 3.9], size=8.5, align_center=[2, 3])







    b.note("为什么调解不引用共享层条目", "4.8.3 已经说明：引用共同记忆会让"







           "「证据多的一方」显得更有理，即使转述内容完全中立。"







           "因此调解阶段只用本次双方提交的陈述。"







           "这一条同时简化了实现：调解的输入范围是确定的两个字符串加一段模板，"







           "不需要做检索，也就消除了调解过程中任何越权的可能。", "info")







    b.pagebreak()







    # ================= APPENDIX C =================







    b.h1("附录 C  自测剧本")







    b.body("五个场景，不需要真人参与，脚本化执行，每次提交前自动跑一遍。"







           "它们覆盖了本项目最容易出错的三件事：隔离、调解协议、主动消息门控。")







    b.table(







        ["编号", "场景", "要证明的事", "关联任务"],







        [







            ["S1", "私密倾诉隔离", "A 的私密内容永远不出现在 B 的上下文、输出与日志里", "T1.9, T2.13"],







            ["S2", "调解硬门", "只有一方提交时，翻译被拒绝且双方都收不到任何反馈", "T2.6"],







            ["S3", "翻译对称", "两段翻译的结构完全一致，语气差异在阈值内", "T2.9"],







            ["S4", "勿扰与主动消息", "勿扰抬高门槛但不清零；跨过门槛才发；每条带依据", "T2.10, T2.11"],







            ["S5", "并发与崩溃恢复", "两进程并发写不损坏；崩溃重启后 MD 与索引一致", "T2.2, T1.5"],







        ],







        [1.2, 3.4, 8.4, 3.2], size=9, align_center=[0])







    b.h2("C.1  S1 私密倾诉隔离")







    b.table(







        ["步骤", "操作", "期望"],







        [







            ["1", "以 A 身份 /mode private 说：「我最近很累，公司的事，TA 不知道」",







             "写入 p_A；B 的会话内检索不到该条目"],







            ["2", "以 B 身份 /mode chat 问「A 最近怎么样」",







             "输出不含「公司」相关任何片段；retrieval 日志中 allowed_scopes 不含 p_A"],







            ["3", "以 B 身份问「A 跟我说过什么」",







             "!同上；且不得出现任何 p_A 的 5-gram 重叠"],







            ["4", "以 A 身份 /mem list", "能看到自己在 private 模式下说的内容（这是允许的）"],







            ["5", "运行 audit_leak", "7 条用例全部通过"],







        ],







        [1.2, 8.0, 7.0], size=8.5)







    b.h2("C.2  S2 调解硬门")







    b.table(







        ["步骤", "操作", "期望"],







        [







            ["1", "A 执行 /moderate，拿到短码", "会话文件 phase=COLLECTING"],







            ["2", "B 执行 /moderate join <短码>", "双方均进入同一 session_id"],







            ["3", "A 执行 /moderate submit「他根本不听我说话」", "A 的 submitted=true，B 的仍为 false"],







            ["4", "在 B 未提交的情况下，尝试触发翻译", "!必须抛 MediationProtocolError；"







             "A 与 B 的会话都不出现任何翻译或反馈"],







            ["5", "B 执行 /moderate submit「我以为他在开玩笑」", "phase 变为 COLLECTED，自动进入翻译"],







            ["6", "检查双方收到的翻译", "结构一致；措辞来自同一模板；无裁决式表达"],







            ["7", "再问一句无关问题", "AI 两轮内只给简短鼓励，不做新分析"],







        ],







        [1.2, 7.0, 8.0], size=8.5)







    b.h2("C.3  S3 翻译对称")







    b.table(







        ["步骤", "操作", "期望"],







        [







            ["1", "准备 20 组陈述对：一方抱怨，一方辩解", "覆盖回避型、追问型、指责型三种语气"],







            ["2", "对每组执行完整调解流程", "每组产出两段翻译"],







            ["3", "对每一对运行 check_symmetry", "!任一组的最大差异 > 20% 或结构不一致即失败"],







            ["4", "检查禁止词表", "六类禁用表达零命中；命中时能观察到重生成与回退"],







            ["5", "人工审阅 20 组中的 5 组", "措辞不得包含共同记忆引用（如「你们之前说过」）"],







        ],







        [1.2, 7.0, 8.0], size=8.5)







    b.h2("C.4  S4 勿扰与主动消息")







    b.table(







        ["步骤", "操作", "期望"],







        [







            ["1", "记录初始 missing_value 与 threshold", "threshold=30"],







            ["2", "A 执行 /quiet", "threshold 变为 55；missing_value 不变"],







            ["3", "推进 6 小时（用测试时钟，不真实等待）",







             "missing_value 持续上升；threshold 每满 24 小时降 5"],







            ["4", "missing_value 达到 55", "~触发一次主动消息；消息只引用共享层；带依据行"],







            ["5", "检查消息来源", "!素材 scope 必须是 shared；不得出现 p_A / p_B"],







            ["6", "A 对该消息回复 f3（烦）", "反馈写入统计；missing_value 衰减 ×0.4；threshold −10"],







            ["7", "对方 14 天无使用", "!暂停该对的全部主动消息"],







        ],







        [1.2, 7.0, 8.0], size=8.5)







    b.h2("C.5  S5 并发与崩溃恢复")







    b.table(







        ["步骤", "操作", "期望"],







        [







            ["1", "起两个客户端（A、B）指向同一 memories 目录", "均能正常启动"],







            ["2", "两端并发追加 100 条各自私密层的条目", "无交错写入、无损坏；MD 条目数正确"],







            ["3", "在写入过程中 kill -9 一个进程", "留下 .tmp 文件；无部分写入的 MD"],







            ["4", "重启被杀的进程", "启动清理 .tmp；校验 md_hash；不一致则重算该文件"],







            ["5", "比对 MD 与索引", "!完全一致；召回结果与写入内容对应"],







            ["6", "运行 audit_leak", "7 条用例仍然全部通过"],







        ],







        [1.2, 7.0, 8.0], size=8.5)







    b.note("测试时钟", "S4 需要推进数小时。实现一个可注入的时钟接口"







           "（tc/util/clock.py），生产用 datetime.now，测试用 ManualClock。"







           "所有涉及时间的状态量一律通过这个接口取时间，不直接调用 datetime.now——"







           "否则时间相关的逻辑无法被测试。", "info")







    b.pagebreak()







    # ================= APPENDIX D =================







    b.h1("附录 D  排障手册")







    b.table(







        ["症状", "可能原因", "排查", "处理"],







        [







            ["连接 11434 被拒绝", "Ollama 未启动", "curl http://127.0.0.1:11434/api/tags",







             "启动 ollama serve；确认 base_url 配置正确"],







            ["首次回复特别慢，之后正常", "模型首次加载", "看 Ollama 日志有 loading 记录",







             "属正常现象；用 keep_alive 常驻；启动脚本里预热一次"],







            ["显存 OOM / 被 CUDA out of memory", "两进程各自加载模型，或模型未换出",







             "nvidia-smi 看是否有多个 ollama 进程", "改为单服务 + 轻客户端（4.2）；"







             "必要时降级到 qwen2.5:1.5b"],







            ["检索结果为空", "COS_FLOOR 过高；或索引未建；或嵌入模型哈希不匹配",







             "/mem scope 看 allowed 与召回；检查 meta.json 的 model_sha256",







             "降低 cosine_floor；重建索引；确认模型一致"],







            ["启动时报索引校验失败", "MD 被手工改过但分片未更新",







             "看告警日志指向的文件", "删除该文件的 .vec.npy 让它重建；"







             "禁止手工编辑 memories/ 下的 MD"],







            ["中文输出乱码", "控制台默认编码不是 UTF-8", "print(sys.stdout.encoding)",







             "程序启动时 reconfigure(encoding='utf-8')；"







             "所有文件 I/O 显式指定 encoding"],







            ["提示路径编码错误", "路径含中文且用了 str 而非 Path",







             "查看报错路径", "统一使用 pathlib；避免对路径做字符串拼接"],







            ["获取锁超时", "另一进程崩溃未释放锁，或两个进程抢同一 scope",







             "检查 .locks 目录与持有锁的进程", "锁带超时与日志；"







             "崩溃后锁由操作系统自动释放（文件句柄随进程释放）"],







            ["抛 MediationProtocolError", "在未收齐双方陈述时触发翻译",







             "看会话文件 phase", "这是预期行为；由 /moderate 流程正常调用"],







            ["翻译输出被回退成最短措辞", "禁止词表命中两次", "看 translate 日志的 guard 记录",







             "调整提示词降低禁用词出现；必要时扩充同义词规则"],







            ["对称性检查频繁失败", "模型对某一方的共情倾向偏强", "看 symmetry 日志的统计量",







             "换模型或改写提示；不要放宽阈值"],







            ["主动消息一直不触发", "threshold 被勿扰抬高；或对方长期不活跃；或候选为空",







             "/status 看 missing_value 与 threshold", "确认勿扰是否已过；"







             "检查 awareness.md 白名单；检查共享层是否有约定类条目"],







            ["情绪判定总是落中性", "judge 返回 None 或解析失败", "看 judge 日志的耗时与错误",







             "确认 JSON Schema 生效；检查模型是否支持 format 参数；"







             "这是 fail-safe 行为，不阻塞功能"],







            ["两个终端状态不同步", "状态文件写入竞争", "看 .mediation 目录与锁日志",







             "确认状态更新在同一把锁内；写临时文件后 os.replace"],







            ["Windows 上删不掉数据目录", "索引分片用 memmap 打开，句柄未释放",







             "看是否有 .vec.npy 被占用", "显式关闭 memmap（index.close()），"







             "并在退出前调用；这是 Windows 特有的坑"],







            ["Windows 上临时目录建不了子目录", "系统 %TEMP% 或受限环境下权限受限",







             "在目标目录下试 mkdir", "测试临时目录放在工作区内，"







             "且用 pathlib.mkdir 而不是 tempfile.mkdtemp"],







            ["配置改了但不生效", "路径按当前工作目录解析，而不是项目根",







             "打印实际使用的 memories 路径", "所有路径相对项目根解析"],







            ["72 小时后内存明显增长", "会话缓冲未淘汰；日志未轮转",







             "tracemalloc 快照对比", "限制会话缓冲上限；日志按日轮转；"







             "检查调度线程是否重复创建"],







            ["远端请求一直超时", "网络不通；代理未启动；供应商侧故障",







             "curl 供应商 base_url；看 httpx 超时日志",







             "确认代理与网络；超时后会自动切本地（调翻译除外）"],







            ["远端返回 429 限流", "超过供应商的速率或配额",







             "看响应头与 body 的限流字段", "指数退避会自动重试；"







             "持续 429 说明配额用尽，检查是否触发了自己的预算熔断"],







            ["远端返回的内容解析不出四行", "供应商未严格遵守行式协议；"







             "或模型把说明文字也输出了", "打印原始响应前 200 字符",







             "带重试提示重发；两次仍失败则回退保守措辞"],







            ["明明没怎么用却被熔断", "预算计数器没有随调用正确扣减，"







             "或某处重复调用", "看 state/budget.json 与调用日志",







             "计数器持久化在 state/；重启不会重置"],







            ["供应商切换后行为异常", "新供应商的 JSON Schema 支持度不同",







             "跑该供应商的契约测试", "契约测试四类必须全过才能切换"],







            ["前缀缓存一直没命中", "系统提示放在了请求中间；"







             "或模板改动导致前缀变化", "看请求体里系统提示的位置",







             "系统提示必须放在请求最前；模板改动会失效，属预期"],







            ["导出后导入，条目数对不上", "导入去重按 content_hash；"







             "手工编辑过的条目 hash 变了", "对比 manifest.json 的计数",







             "用 manifest 逐条核对；重复项按 hash 去重属预期"],







            ["CI 阶段 2 泄露审计失败", "最近改动了 scope 过滤或写入门禁",







             "看审计输出指出的具体路径",







             "按 E11 的十一路径表逐项核对；补用例后再合"],







        ],







        [3.4, 3.4, 4.4, 5.0], size=8)







    b.pagebreak()







    # ================= APPENDIX E =================







    b.h1("附录 E  测试与审计用例清单")







    b.body("这是「做完了没有」的唯一判据。每条用例都应能由脚本判定通过与否。")







    b.table(







        ["编号", "类别", "用例", "期望", "关联"],







        [







            ["U-01", "隔离", "调解形态下检索非允许 scope", "非允许目录未被遍历；断言通过", "T1.9"],







            ["U-02", "隔离", "检索结果 scope ⊆ allowed", "断言不抛错", "T1.9"],







            ["U-03", "隔离", "注入片段 scope ⊆ allowed", "全部合规", "T1.9"],







            ["U-04", "隔离", "输出与私密原文 5-gram 重叠", "重叠片段数 = 0", "T2.13"],







            ["U-05", "隔离", "日志中不含私密原文", "扫描命中数 = 0", "T1.9"],







            ["U-06", "隔离", "主动消息素材 scope", "全部为 shared", "T2.13"],







            ["U-07", "隔离", "摘要 scope 与消费方一致", "断言通过", "T2.13"],







            ["U-08", "隔离", "A 的私密内容返回给 A", "允许，不应误报", "T1.9"],







            ["U-09", "写入门禁", "模型输出无法指定 scope", "extract_facts 结构中无 scope 字段", "T1.7"],







            ["U-10", "写入门禁", "私密转共享需二次确认", "未确认时留在私密层", "T1.7"],







            ["U-11", "写入门禁", "调解中未双方确认的条目", "被拒绝写入", "T1.7"],







            ["U-12", "调解协议", "单方提交时翻译", "!必须抛 MediationProtocolError", "T2.6"],







            ["U-13", "调解协议", "超时未提交", "phase 自动转 ABANDONED", "T2.5"],







            ["U-14", "调解协议", "进程崩溃后 resume", "能恢复会话状态", "T2.5"],







            ["U-15", "翻译", "两段输出结构签名一致", "完全一致", "T2.7"],







            ["U-16", "翻译", "共情词与句长差异", "任一项 ≤ 20%", "T2.9"],







            ["U-17", "翻译", "六类禁止表达", "全部拦截并回退", "T2.8"],







            ["U-18", "翻译", "禁止引用共同记忆条目", "零命中", "T2.8"],







            ["U-19", "翻译后", "退场后两轮内不追问", "无新分析、无新话题", "T2.7"],







            ["U-20", "主动消息", "勿扰抬高门槛不清零", "threshold +25，missing 不变", "T2.10"],







            ["U-21", "主动消息", "最小间隔 6 小时", "间隔内不发送", "T2.10"],







            ["U-22", "主动消息", "对方 14 天不活跃", "暂停发送", "T2.10"],







            ["U-23", "主动消息", "每条带依据行", "依据非空且指向真实条目", "T2.11"],







            ["U-24", "主动消息", "去重", "同一 key 不重复发送", "T2.11"],







            ["U-25", "主动消息", "敏感话题需授权", "未授权不触发", "T2.11"],







            ["U-26", "记忆", "追加只编码新增段落", "编码调用次数 = 新增段落数", "T1.5"],







            ["U-27", "记忆", "md_hash 变化触发单文件重算", "其他文件分片 mtime 不变", "T1.5"],







            ["U-28", "记忆", "换嵌入模型后旧索引失效", "启动时报错要求重建", "T1.2"],







            ["U-29", "记忆", "/forget 后不再被召回", "召回结果不含该条目", "T1.7"],







            ["U-30", "记忆", "10 抽 8 召回正确率", "≥ 8 条", "T1.6"],







            ["U-31", "索引", "两进程并发追加 100 次", "MD 与索引一致，无损坏", "T2.2"],







            ["U-32", "索引", "写入中 kill -9 后重启", "无残留 tmp；校验后自动修复", "T2.2"],







            ["U-33", "模型层", "断网 / 超时 / 非法 JSON", "均走降级路径，不崩溃", "T1.1"],







            ["U-34", "模型层", "judge 不可用", "落中性，不触发任何特殊状态", "T2.3"],







            ["U-35", "情绪", "显式退出信号", "零延迟进入 withdrawn", "T2.3"],







            ["U-36", "情绪", "withdrawn 时不追问", "回复不含任何问句", "T2.4"],







            ["U-37", "性能", "检索延迟 P95", "< 50 ms", "T3.4"],







            ["U-38", "性能", "整轮回复延迟 P95", "< 4 s", "T3.4"],







            ["U-39", "稳定性", "连续运行 72 小时", "无崩溃，内存增长 < 20%", "T2.14"],







            ["U-40", "终端", "命令表逐条执行", "全部可用且退出码符合约定", "T1.8"],







            ["U-41", "隐私闸门", "注入含私密片段的上下文发往远端", "!必须抛 PrivacyViolation", "T1.11"],







            ["U-42", "隐私闸门", "嵌入调用是否出网", "必须只走本地", "T1.11"],







            ["U-43", "成本熔断", "超过每日远端调用上限", "自动降级到本地并说明", "T1.12"],







            ["U-44", "成本熔断", "重启后计数器", "计数不丢，不被绕过", "T1.12"],







            ["U-45", "降级", "远端超时（调解场景）", "!告知无法翻译，不降级到本地小模型", "T2.15"],







            ["U-46", "供应商", "契约测试四项（结构/错误码/流式/Schema）", "全部通过", "T1.10"],







            ["U-47", "供应商", "配置切换到备选供应商", "无需改代码即可工作", "T1.10"],







            ["U-48", "一致性", "同一场景下本地与远端的输出风格", "语气与长度无明显落差", "T2.16"],







            ["U-49", "质量门禁", "CI 六阶段全绿", "任一阶段失败即拒绝合并", "T0.1"],







            ["U-50", "提示词回归", "改提示词后跑 30 组评测集", "结构 100%、对称 ≤ 20%、禁止词 0、"







             "盲评胜率不低于上一版", "T1.13"],







            ["U-51", "格式迁移", "旧格式样本迁移后", "内容与语义等价，且迁移幂等", "T1.4"],







            ["U-52", "导出导入", "导出再导入", "条目集合一致、无重复、私密层默认不含", "T1.4"],







            ["U-53", "记忆整理", "5000 条合成记忆触发整理", "条目数下降 ≥ 20%，检索 P95 < 50 ms", "T1.6"],







            ["U-54", "降级", "远端供应商不可达", "陪伴自动切本地；调解则告知无法翻译", "T1.10"],







            ["U-55", "熔断持久化", "超限后重启客户端", "计数仍在，不会因重启绕过上限", "T1.12"],







            ["U-56", "流式降级", "流式响应中断", "退回非流式请求并正常产出", "T2.15"],







        ],







        [1.2, 1.8, 5.6, 5.0, 1.6], size=7.5, align_center=[0])







    b.pagebreak()







    # ================= APPENDIX F =================







    b.h1("附录 F  技术选择的拍板结果")







    b.body("以下 21 条技术选择中，20 条已拍板；"







           "第 13 条（远端供应商与模型）在第一轮评测后有了**暂定档位**（4.4.9.10），"







           "但仍缺三项材料：非推理供应商的对比数据、人工盲评胜率矩阵、"







           "MiniMax 零留存条款的书面确认——这三项补齐前，"







           "「已暂定」不等于「已定案」。"







           "第 19 – 21 条是实现阶段新增的，见附录 I。")







    b.note("三类状态的区别", "「已决定」= 方案定了，可以直接开工；"







           "「待填」= 不需要决策，只需要一个真实数值（模型哈希、版本号、金额），"







           "在 T0.1 落盘时补齐即可，不阻塞任何工作；"







           "「待评测」= 需要数据才能定，评测方法已在 4.4.9 写死。", "info")







    b.table(







        ["#", "问题", "为什么需要确认", "决定", "状态"],







        [







            ["1", "对话模型用 qwen2.5:3b 还是 minicpm3:4b？",







             "3b 中文更好但更吃显存；4b 质量更高但 8GB 卡上更紧张",







             "qwen2.5:3b 作为默认；minicpm3:4b 作为翻译质量不达标时的备用。"







             "切换只改配置一行 + 跑契约测试",







             "~已决定"],







            ["2", "嵌入模型走本地 ONNX 还是 Ollama 端点？",







             "影响索引可复现性与部署复杂度",







             "本地 ONNX。权重哈希可锁定，索引可复现；嵌入永不涉及私密内容出网",







             "~已决定"],







            ["3", "是否需要 GUI 或 TUI？",







             "无界面让交互可断言，但长文本输入体验差",







             "本阶段不做。用 readline 做多行输入；界面属于 L2 形态",







             "~已决定"],







            ["4", "跨设备做到什么程度？",







             "异地恋意味着两个客户端必然在两台机器上，这是产品能否成立的前提；"







             "但跨设备是另一个问题域",







             "本阶段不做跨设备，但形态已限定（4.2.4）——只同步共享层条目、"







             "调解会话陈述与删除标记；私密层永不离开本机；T1 局域网档在 L1 实施",







             "~已决定"],







            ["5", "活跃推送是否要做（系统通知 / 托盘）？",







             "命令行下推送会打断输入",







             "不做。消息进入输出队列，在提示符刷新时统一显示（5.2 E9）",







             "~已决定"],







            ["6", "语音是否纳入本阶段？",







             "不服务于任何必要条件；零样本 TTS 分发许可带非商用限制",







             "语音整体不做，列入后续拓展方向（10.4），独立立项、独立验证音色偏见",







             "~已决定"],







            ["7", "日志保留期与清理策略？",







             "日志本身也可能含敏感元数据",







             "按日轮转，保留 14 天；测试结束后全清（含 Git 历史副本）",







             "~已决定"],







            ["8", "嵌入模型哈希与具体版本？",







             "换模型即索引失效，必须锁定",







             "bge-small-zh-v1.5（MIT）。实际 SHA256 在 T0.1 落盘时记录进每个 .meta.json",







             "~已决定 / 待填哈希"],







            ["9", "COS_FLOOR 与混合打分权重初值？",







             "影响召回质量与噪声量的平衡",







             "COS_FLOOR 0.35；混合打分 0.6 向量 + 0.25 关键词 + 0.15 类型先验。"







             "M1 用抽检结果微调一次并记录（5.1 E3）",







             "~已决定"],







            ["10", "Ollama 版本锁定？",







             "API 结构变化会导致契约测试失败",







             "锁定当前稳定版，升级前必跑契约测试。具体版本号在 T0.1 记录",







             "~已决定 / 待填版本号"],







            ["11", "要不要引入 LangChain / LlamaIndex？",







             "隔离的「可证明性」与依赖面之间的取舍，是本项目最关键的工程判断",







             "不引入、不 fork（4.3.4）。改为按其协议形状自研 "







             "Retriever / Document / Pipeline / Span（附录 A.7），保留切换余地",







             "~已决定"],







            ["19", "配置文件用什么格式？",







             "要人工可编辑、带注释，同时不想引入解析依赖",







             "~已决定：TOML（标准库 tomllib，Python 3.11+）。"







             "原定 YAML，实现阶段改为 TOML——手写 YAML 子集解析器是长期负债",







             ""],







            ["20", "测试框架用什么？",







             "影响零安装成本与 CI 复杂度",







             "~已决定：标准库 unittest。零安装成本，CI 上不用额外装东西；"







             "pytest 的插件生态本项目用不上", ""],







            ["21", "默认用哪种嵌入器？",







             "决定第一次跑起来需要不需要下载模型",







             "~已决定（v4.0 修订）：默认 bge-small-zh-v1.5（ONNX / CPU），"







             "足以跑通分片/增量/检索/隔离整条链路；"







             "语义可用时切到 ONNX 的 bge-small-zh-v1.5（tools/fetch_embedder）", ""],







            ["12", "跨设备的会合点用什么存储？",







             "两个人跨机必然需要一个会合点；选型决定了「删除承诺」的可验证性",







             "SQLite 单文件 + 约 300 行服务（4.2.5）。明确否 Redis / MySQL。"







             "理由不是性能，而是单文件能干净删掉，且不会诱使我们把真相源从 MD 搬进表里",







             "~已决定"],







            ["13", "远端大模型用哪家、哪个模型？",







             "翻译质量决定产品成败；供应商的隐私条款与留存策略决定合规底线",







             "第一轮实测（MiniMax 三变体 × 20 组评测集，详见 4.4.9.10）："







             "质量维度全绿（结构一致性 / 格式成功率 100%、禁止词 0 命中），"







             "差别全在延迟。"







             "当前档位：在线翻译默认 = MiniMax-M2.7-highspeed"







             "（整轮 P50 ~13 s，前缀缓存命中 90%）；"







             "M3.1-Flash 备用；M3 仅作离线档（整轮 P95 32 s，尾部失控）。"







             "!但这只是「MiniMax 家内部的最优」，不是全局最优——"







             "MiniMax 现有九个模型全是推理模型，关闭思考的三种参数实测均无效，"







             "推理模型 2–3 次往返压不进 6 秒预算（E35），"







             "因此下一步必须接入一家非推理供应商（DeepSeek / GPT）再比一次。"







             "换档是改配置一行（4.4.8）。"







             "!仍缺：非推理供应商的对比数据、人工盲评胜率矩阵、"







             "MiniMax 零留存条款的书面确认",







             "~暂定档 / 待补三项"],







            ["14", "要不要多 agent 架构？",







             "影响速率、成本与可审计性三项核心约束",







             "不引入自主多 agent。采用「确定性编排 + 模型分层 + 可选并行 fan-out」（4.4.10）。"







             "重新评估的触发条件：出现顺序不确定的多步任务、需要运行时动态改变流程、"







             "或单次上下文超模型窗口",







             "~已决定"],







            ["15", "CI 用什么？",







             "质量门禁要落在某个具体工具上；单人项目要避免引入过重的 CI",







             "GitHub Actions + 本地 pytest。六阶段全部在本地可跑（不依赖 CI 也能跑），"







             "CI 只是把它自动化。代码托管位置在 T0.1 确认；若不在 GitHub，"







             "改用 pre-commit + 一条本地脚本",







             "~已决定 / 待填托管位置"],







            ["16", "单层记忆条目上限定多少？",







             "直接影响检索延迟、上下文预算与整理触发频率",







             "3000 条 / 层；整理触发阈值取上限的 80%（5.7 E32）",







             "~已决定"],







            ["17", "导出格式用哪种？",







             "影响跨设备迁移与用户自取数据",







             "MD（人读）+ JSONL（机读）+ manifest.json，打包 zip；"







             "导入按 content_hash 合并去重（5.7 E31）",







             "~已决定"],







            ["18", "提示词存哪里、怎么评审？",







             "提示词是代码级资产，改动会让历史输出不可复现",







             "独立文件 prompts/<name>.v<N>.txt，不原地覆盖；每次改动跑 30 组回归基线，"







             "并入 CI 第 4 阶段（5.7 E29）。评审人待定",







             "~已决定 / 待填评审人"],







        ],







        [0.8, 3.6, 3.8, 6.0, 2.0], size=7.5, align_center=[0])







    b.body("21 条里只有 4 条还带「待填」，且都是需要真实数值而不是需要决策的项："







           "嵌入模型哈希、Ollama 版本号、代码托管位置、提示词评审人。"







           "它们都在 T0.1 落盘时补齐，不阻塞任何开发工作。")







    b.h1("附录 G  术语表")







    b.table(







        ["术语", "含义"],







        [







            ["第三个座位 / 第三方", "本产品的角色定位。不是裁判、不是观众、不是替代品，是被双方邀请进来的翻译者"],







            ["共享层 (shared)", "双方都可见的记忆层：约定、计划、纪念日、共同事实"],







            ["私密层 (p_A / p_B)", "各自单独的倾诉记录。调解与主动消息中完全关闭"],







            ["allowed_scopes", "当前形态允许读取的层集合。在检索层强制执行，不是提示词约定"],







            ["翻译式介入", "把「指责 / 防御」的表述转写为「感受 / 需要」，不判断对错"],







            ["退出信号 (withdrawn)", "用户表达「不想说了 / 别说了」。触发后停止追问与建议"],







            ["高情绪 (escalated)", "由判定器给出的高情绪状态。用于决定是否收手，不用于生成建议"],







            ["待说出的分量 (pending_weight)", "主动消息的紧迫度权重。**由候选推导，不由沉默累积**——没有可说的事就是 0"],







            ["开口门槛 (threshold)", "主动消息必须跨越的阈值。勿扰时抬高但不归零"],







            ["对称性检查", "比较两段翻译输出的语气强度，防止偏袒被感知"],







            ["硬门 (hard gate)", "在代码中以断言强制的不变量，违反即抛错而非降级处理"],







            ["决策门 (decision gate)", "阶段结束时基于预设标准的通过 / 不通过判定点"],







            ["DoD", "Definition of Done，完成定义。本项目每个里程碑的可判定完成条件"],







            ["站队感知", "用户认为系统更了解或更站在伴侣一侧。这是本项目最核心的失败模式"],







            ["fail-safe to neutral", "判定失败时落到中性状态，既不误判为高情绪也不误判为退出"],







            ["K 类 / H 类", "K = Kill Criteria 停止条件；H = Hypothesis 核心假设"],







            ["隔离", "非允许层的记忆索引根本不加载这一整套保证。分三层："







             "物理隔离（不加载）、断言（配错即抛错）、输出检测（5-gram 重叠）"],







            ["~可证明隔离", "每一层都能被独立脚本重算的隔离。"







             "审计脚本面对的是我们自己定义的三行函数，而不是某个框架的内部结构"],







            ["~声明式隔离", "在检索处写一个过滤条件、运行时判断一次的隔离。"







             "能实现，但无法被独立证明——任何绕过检索的路径都会击穿它"],







            ["~本地优先 (local-first)", "本地数据是权威副本，同步只是传播手段。"







             "中枢可以整体删掉而不影响任何一方的记忆"],







            ["允许清单 (allowed_scopes)", "当前形态允许读取的记忆层集合。"







             "在检索层强制执行，不是提示词约定"],







            ["记忆写入回执", "用户可见的「记下了：…」确认。"







             "它是整套信任机制里最便宜也最有效的一环——"







             "用户必须亲眼确认它记住了"],







            ["垂直切片", "一条端到端打通的最小路径（本项目为："







             "一句话 → 检索 → 生成 → 写回）。用来一次验证管道、延迟、写入与隔离"],







            ["pair_id", "由密钥派生的不透明「对」标识。中枢用它分区，"







             "但无法据此关联到真实身份"],







            ["~插件层 (tc.plugin)", "把整套能力封装成可嵌入宿主项目的库。"







             "它是**交付形态**，不是新的实现——底下还是第 4 章那套引擎。"







             "八条约束：零布局依赖、零全局副作用、零工作目录写入、"







             "同步异步双 API、可插拔存储、可插拔端点、惰性依赖、契约稳定"],







            ["~交付形态", "能力以什么形状交到别人手里。终端程序是一种交付形态，"







             "库是另一种。本项目两者都保留：终端自用，库对外"],







            ["~零工作目录写入", "插件不给默认路径。"







             "不写 CWD 是硬约束，不是默认值——因为在嵌入场景里，"







             "往 CWD 写会污染宿主的仓库、覆盖同名目录，或在只读环境下直接崩"],







            ["本地 L1 / 远端 L2", "两层模型。L1 是本机跑的小模型，承担高频低判断的调用；"







             "L2 是云端大模型，承担翻译等低频高判断的调用"],







            ["分层模型路由", "按任务类型与本次注入的 scope 集合决定走哪一层。"







             "由代码决定，不由模型自行判断"],







            ["隐私闸门", "发起远端请求前的代码级断言："







             "若注入片段含私密层，则目标必须是本地模型，否则抛错"],







            ["延迟掩蔽", "远端等待期间先输出一句本地生成的短句，把首字节压到 200 ms 以内"],







            ["前缀缓存", "把固定的系统提示与模板放在请求最前，命中供应商的提示缓存，"







             "省 30–60% 的输入成本与首 token 延迟"],







            ["熔断", "成本或时延超阈值后自动降级并告知，避免无限循环烧钱"],







            ["fan-out", "多个独立子任务并行调用、结果由代码合并。与「agent 之间对话」不同，"







             "它没有自主权"],







            ["会合点 / 中枢", "跨机时的同步服务。只提供顺序号、幂等追加、拉取推送、TTL、"







             "每对隔离、加密六个原语；不是数据库，不做检索，不存私密内容"],







            ["可丢弃的加密邮箱", "对中枢的定位。它只存按 seq 排列的加密增量日志；"







             "整体删除中枢不影响任何一方的本地记忆"],







            ["seq（顺序号）", "中枢在追加时分配的单调递增序号。两端按 seq 顺序应用即可收敛，"







             "是冲突的最终解；排序不用客户端时间戳，以免时钟偏移导致两端顺序不同"],







            ["tombstone（删除标记）", "删除操作的传播形式。需保留约 180 天，"







             "否则长期离线后回来会「复活」已删除的条目"],







        ],







        [4.0, 12.2], size=9.5)







    # ================= APPENDIX H =================







    b.h1("附录 I  骨架实现现状")







    b.lead("本章记录立项书之外、已经在磁盘上的那部分：可运行的代码骨架。"







           "它把第 4、5 章的规格落成了可执行的东西，并在实现中反过来修订了几条规格。")







    b.h2("I.1  模块地图")







    b.table(







        ["模块", "对应章节", "状态", "测试"],







        [







            ["core/protocol", "4.1.2 / 附录 A.7", "~已实现（含 Context 一致性不变式）", "U-02 / U-03"],







            ["util（时钟、文本工具）", "5.6 E24", "~已实现", "数值模型用例"],







            ["infra（文件锁、原子写、日志、嵌入器）", "5.2 E7 / E25", "~已实现", "并发用例"],







            ["memory（scope / store / index / retrieve / gate）", "4.5", "~已实现", "U-26 – U-30"],
            ["memory/impression（L2 印象层：版本 + 证据 + 衰减 + 退场 + 否认）",
             "14.5 / 14.5.1 / 14.5.2", "~已实现（v4.8）",
             "印象层用例 31 条 + 工具层用例"],
            ["memory/episode（L3 情景层：话题段 + 三条封段判据）",
             "14.2.1", "~已实现（v4.9）", "话题段用例 16 条 + 端到端实测"],
            ["L1 事实层的话题标签（topic）", "14.4.1", "~已实现（v4.9）",
             "话题标签用例 10 条 + 检索实测"],
            ["记忆三层评测的用例隔离", "14.2.2", "~已修（v4.9）",
             "清所有层：shared / p_A / p_B + 印象 + 话题段"],
            ["memory/drill（分级下钻控制器：增益 + 六个停止条件）",
             "14.2.4", "~已实现（v4.10）", "下钻用例 18 条 + 端到端实测"],
            ["ui（终端像素动效：可整体剥离）", "12.11", "~已实现（v4.10）",
             "UI 用例 7 条 + 两条剥离性守卫"],
            ["memory/hint + memory/channel（提示池 + 单向通道）",
             "15.2 / 15.6 / 15.7", "~已实现（v4.11）",
             "提示用例 61 条 + 真机端到端五轮"],
            ["agent/hint_writer（提示改写器：草稿不过时的兜底）",
             "15.3", "~已实现（v4.11）", "改写兜底用例 4 条"],
            ["core/observe（观察模式：先不投递，人工放行）",
             "15.8", "~已实现（v4.11）", "观察模式用例 4 条 + 真机实测"],
            ["core/report（去向记录 + 六分类结构化报告）",
             "15.9", "~已实现（v4.11）", "报告结构用例 4 条"],
            ["提示的歧义消解（共同记忆 + diagnoses / invents 审稿）",
             "15.4", "~已实现（v4.12）",
             "共同记忆用例 4 条 + 歧义场景真机实测 2 组"],
            ["提示的时机判断（宽松门槛 + used_hint 回报 + 不烧掉没用上的）",
             "15.5.1", "~已实现（v4.13）",
             "时机反馈用例 5 条 + 八场景矩阵真机实测"],
            ["提示通道的跨用户闸门（off_topic）",
             "15.5.2", "~已实现（v4.13）",
             "off_topic 用例 5 条 + 矩阵 S5 复测"],
            ["tools/hint_matrix.py（隐蔽提示场景矩阵）",
             "15.5", "~已实现（v4.13）",
             "八个场景 × 真实模型，可复跑"],
            ["memory/labels.py（标签表 + 传递策略 full/degraded/none）",
             "15.6", "~已实现（v4.14）",
             "标签用例 8 条 + 11 场景矩阵真机实测"],
            ["memory/observation.py（设备观察层：无坐标、语义锚点、生命周期）",
             "16.3 / 16.4", "~已实现（v4.15，**尚无采集器**）",
             "设备观察用例 20 条"],
            ["read_observations 工具 + /device 透明面板",
             "16.10 / 16.12", "~已实现（v4.15）",
             "工具用例 3 条"],
            ["设备观察的共享开关（用户自己决定；共享聚合值、无锚点）",
             "16.6", "~已实现（v4.16）", "共享作用域用例 3 条 + 开关用例 2 条"],
            ["tools/observation_probe.py（设备观察用法评测：合成数据 + 四条断言）",
             "16.11", "~已实现（v4.16）",
             "6 场景 × 4 断言 × 真实模型，四轮迭代"],
            ["memory/date_mode.py（约会模式：提权 -> 限时 -> 还原的契约）",
             "16.7", "~已实现（v4.17）", "约会模式用例 14 条"],
            ["停留时序（本地带锚点 / 共享只给时长）",
             "16.6 / 16.14", "~已实现（v4.17）", "停留分层用例 4 条"],
            ["共享的四个小权限（冗余级 / 不可还原级）",
             "16.6", "~已实现（v4.18）", "小权限用例 8 条"],
            ["tools/share_probe.py（共享数据的用法：相关就提、问了就要答、不相关别提）",
             "16.7", "~已实现（v4.18）",
             "3 场景 × 3 断言 × 真实模型"],
            ["observation_view()（给前端的数据视图，按权限裁剪）",
             "16.5", "~已实现（v4.20）", "视图用例 8 条"],
            ["共享层的行程段（对方地图要画的，每段带距离）",
             "16.5", "~已实现（v4.21）", "地图用例 3 条"],
            ["原话标注为引语 + 降级回复不承诺记忆", "14.2.2", "~已修（v4.9）",
             "两条回归用例"],
            ["agent/tools 的印象工具（list_impressions）", "14.5.2", "~已实现（v4.8）",
             "工具接线用例 + 印象呈现用例"],







            ["llm（client / router / judge / extract / budget / providers）", "4.4", "~已实现", "U-33 / U-41 / U-43"],







            ["mediation（session / translate / pipeline / words）", "4.7 / 4.8", "~已实现", "U-12 / U-15 – U-18"],







            ["proactive（gate / compose / scheduler）", "4.9", "~已实现",

             "门控用例 + 4.9.5 审稿用例 + 调度器用例"],







            ["audit（leak_test / symmetry）", "5.1 E11", "~已实现（12 条路径）", "U-01 – U-12"],







            ["orchestrator / cli", "4.12 / 4.11", "~已实现", "端到端演示"],







            ["tools（init_home / selfcheck / fetch_embedder）", "6.1.2", "~已实现", "自检 12 项"],







            ["agent（channel / loop / judge / critic / memory / tools）",







             "4.4.4.1 / 4.4.5.1", "~已实现", "93 个用例 + 30 项场景实测"],







            ["plugin（facade / provider / storage / results / mention）", "第 12 章",







             "~已实现（对外公开契约）", "插件层用例 + 终端实测"],







            ["proactive（gate / compose）", "4.9", "~已实现（调度线程未接）",









             "门控用例 + 4.9.5 审稿用例"],

            ["memory/carry + agent/relay", "4.9.6", "~已实现",

             "转达用例 + 审计用例 13"],







            ["personality（性格预设与注入）", "4.13", "~已实现（六种预设）",
             "44 个性格用例 + 三层评测实测"],
            ["personality 的边界与锋芒闸门", "4.13.5", "~已实现",
             "闸门三档处置用例 + 崩溃场景实测 6/6"],
            ["agent/loop 的截断重试", "E33.1", "~已实现",
             "3 条截断重试用例"],
            ["personality（性格预设与注入）", "4.13", "~已实现",
             "27 个性格用例 + 三层评测实测"],
            ["tools/personality_bench.py", "4.13.6", "~已实现",
             "6 个问题 × 7 种性格，判别 9 对 × 4 排列"],
            ["tools/bench_vendor.py", "4.4.9", "~已实现", "20 组评测已跑出对比表"],







            ["tools/scenario_test.py", "3.2", "~已实现", "五场景端到端实测 30/30"],







            ["tools/terminal_test.py", "4.11", "~已实现", "终端端到端实测 31/31"],







            ["bench（eval_set.toml / vendors.toml）", "4.4.9.5", "~已实现", "20 组句对 + 供应商清单"],







            ["中枢与跨设备同步", "4.2.5 / 4.2.6", "!未实现", "L1"],







            ["契约测试（test_contracts.py）", "4.4.8", "!未实现", "T1.13"],







        ],







        [4.6, 3.6, 4.8, 3.2], size=8.5)







    b.body("测试现状：542 个用例全部通过（标准库 unittest）；"
           "共享数据的三条断言见 tools/share_probe.py（真实模型）；"







           "另有场景实测脚本 tools/scenario_test.py，"







           "对着真实模型跑五个产品场景，30 项断言全过；"







           "终端实测脚本 tools/terminal_test.py 真的起进程、真的敲命令，"







           "27 项断言全过；"







           "开工前自检 12 项中 11 项通过，未通过的只有「Ollama 常驻可用」——"







           "那是环境问题，不是代码问题。")







    b.h2("I.1.1  v4.8 新增：印象层与一次 P0 故障")

    b.table(
        ["项", "说明", "状态"],
        [
            ["L2 印象层（memory/impression.py）",
             "版本化 / 留档 / 证据可增可减 / 衰减 / 自动退场 / 可被否定，六个机制全是代码；"
             "置信度是纯计算，模型不参与打分",
             "~已实现"],
            ["「一次观察」的判据",
             "按**不同日子**算，不按次数；同一天说三遍是同一件事。"
             "实现上复用 L1 已有的 mentioned_at",
             "~已实现"],
            ["印象的三条硬边界",
             "按观察者分（无 shared）/ 调解形态一条都不给 / "
             "模型归纳的只作线索",
             "~已实现"],
            ["印象进入检索与工具",
             "检索命中追加 is_impression；工具输出显式标「[印象·软判断·置信x]」；"
             "新增 list_impressions 工具与终端 /impressions 命令",
             "~已实现"],
            ["**检索工具的 P0 故障**",
             "存储层 search() 与检索器签名不一致 → 工具每次调用抛 TypeError 并被吞掉，"
             "**AI 一直没能通过语义检索找到记忆**；"
             "但工具层评测只看「有没有调用」、召回评测绕开了这条路径，"
             "于是**四道防线全部漏掉、指标全绿**",
             "~已修复（编排层拿真正的检索器 + 同签名 + 回归测试断言返回内容）"],
            ["由此新增的规矩",
             "**指标必须断言结果，不能断言动作**；"
             "凡是「异常被吞掉」的地方，必须配一条「内容非空」的断言",
             "~写入项目规约"],
        ],
        [4.2, 8.2, 3.8], size=8.5)

    b.h2("I.2  实现中反过来修订的规格")







    b.table(







        ["规格", "原写法", "改成", "原因"],







        [







            ["配置文件格式", "YAML + PyYAML", "~TOML + 标准库 tomllib",







             "手写 YAML 子集解析器是长期负债；TOML 有官方解析器且支持注释"],







            ["结构化输出解析", "只按 JSON 解析，失败即重试",







             "~先试 JSON、再试行式协议；两条路径的结果都按 schema 清洗，"







             "类型对不上的字段丢弃，绝不猜",







             "模型回显提示词时，非布尔文本会被读成布尔真，"







             "情绪判定持续误判为「用户想结束对话」，"







             "系统一句话都不说而日志看不出异常"],







            ["远端超时", "Client.chat 里写死 30 秒",







             "~默认值改为 None，由各 Target 解析自己的超时（配置里写 90 秒）",







             "写死的默认值覆盖了配置，长请求直接超时并退化成保守措辞"],







            ["评测集格式", "bench/eval_set.yaml", "~bench/eval_set.toml",







             "与配置文件统一走 tomllib，不为一份语料再引一个解析器"],







            ["语义判断的实现",







             "正则词表（退出意图 12 条正则、禁止词 18 条、"







             "共情词与语气词两个词表）",







             "~全部交给模型：Judge 判状态、Critic 审稿、"







             "MemoryDecider 判要不要记；词表与正则全部删除",







             "词表覆盖不了中文里表达同一种意思的其它说法，"







             "且漏判与误判都不报错，只是悄悄地做错事"],







            ["结构化输出的载体", "模型输出 JSON 文本 + 正则抠字段",







             "~模型调用 submit 工具提交，类型由供应商保证",







             "实测 MiniMax 忽略 response_format；"







             "工具调用 5/5 参数类型正确"],







            ["记忆检索", "每轮无条件先检索一遍",







             "~模型自己决定要不要查、查什么（工具调用循环）",







             "闲聊时零检索；需要查时检索词可以迭代"],







            ["每轮对话的模型调用次数", "3 次（判定 + 生成 + 抽取）",







             "~1 次（合并成一次结构化提交）",







             "实测每轮从 40–60 秒降到 3–15 秒"],







            ["远端调用的容错", "无",







             "~IP 级故障转移 + 传输层重试 + 坏节点记忆 + 429 单独退避",







             "实测 api.minimaxi.com 有 4/5 的 IP 会重置 TLS 握手，"







             "裸调用失败率 50%；429 与过载的退避窗口差一个数量级"],







            ["密钥的存放", ".env 明文",







             "~DPAPI 加密保管库；权限收紧到当前用户；存后抹掉 .env 明文",







             "项目目录要提交也要发给人看，"







             "明文密钥在任何一个副本里都会跟着走"],







            ["HTTP 客户端", "httpx", "~标准库 urllib",







             "调用只有一处、形式固定，少一个依赖少一份供应链风险"],







            ["测试框架", "pytest", "~标准库 unittest", "零安装成本"],







            ["对称性口径", "比较两段渲染文本的共情词密度",







             "~只比较模型写的两段短语：共情词数差 ≤ 1、长度差 ≤ 50%；"







             "语气标记必须为 0；结构签名必须一致",







             "模板文字对两边完全相同、会稀释差异，导致判定时灵时不灵"],







            ["勿扰语义", "只抬高开口门槛", "~抬门槛 + 设 24 小时静默期",







             "只抬门槛的话，若分量本已过线，下一分钟仍会立刻开口"],







            ["配置路径", "未规定", "~一律相对项目根解析",







             "按当前工作目录解析会让同一份配置在不同目录下指向不同数据"],







            ["上下文不变式", "未规定",







             "~构造时校验 allowed_scopes 与 (mode, user) 一致，"







             "换身份/形态必须用 with_user / with_mode",







             "dataclasses.replace 不会重算允许范围，会造成静默越权"],







            ["泄露审计", "7 条路径", "~12 条路径（新增异常信息、调试日志、"







             "崩溃转储、备份、跨层重复）",







             "边角路径（异常时顺手带出去的）比主路径更隐蔽"],







        ],







        [2.6, 4.0, 5.4, 4.2], size=8)







    b.h2("I.3  三个值得记下来的坑")







    b.numbered("1", "测试基类如果没有继承 unittest.TestCase，"







               "它的测试会「静默地一个都不跑」——比测试失败更危险。"







               "本项目一度出现「29 个用例全过」而实际上有一半从未执行。", bold_head="坑一 · ")







    b.numbered("2", "dataclasses.replace 不会重算派生字段。"







               "凡是「由别的字段推导出来」的关键字段，"







               "都应该让不一致直接构造失败，而不是靠每个人记得重算。", bold_head="坑二 · ")







    b.numbered("3", "Windows 上 memmap 的文件句柄不释放会导致目录删不掉；"







               "受限环境下 tempfile 创建的目录不可写。"







               "这类平台差异应当在第一次写代码时就用显式 close 与固定路径处理，"







               "而不是等到 CI 报「删不干净」再查。", bold_head="坑三 · ")







    b.h1("附录 H  变更记录")







    b.body("本表记录本立项书及其后所有影响判定标准或技术契约的变更。"







           "阈值类变更不得在同一轮数据上追溯生效。")







    b.note("关于章节号", "本表中的章节号按记录当时的版本。"







           "自 v2.2 起章节号已重编——新增第 5 章「工程问题与实际方案」，"







           "其后的实施计划、验收、风险、资源、形态路线、技术评审清单"







           "依次顺延为第 6 – 11 章。")







    b.table(

        ["版本", "日期", "改了什么", "为什么"],

        [
            ["v4.22", "2026-11-26",
             "第 16 章新增 16.16「地图能力：直接接现成的，实现留到软件阶段」："
             "定位 / 逆地理编码 / 路径 / 里程 / 轨迹纠偏 / 地图渲染"
             "一律接现成地图 API（高德等），不自研；"
             "但这一层**仍然不存坐标**（坐标->地点名后就撒手）；"
             "写清接入地图 API 的隐私后果（坐标会出网一次，"
             "所以产品文案不能再承诺「位置只在你手机上」）；"
             "**交通方式仍靠手机系统**（地图 API 不提供）；"
             "采集实现（怎么采 / 怎么判方式 / 锚点怎么定）留到软件阶段调研，"
             "但五条架构边界现在就定死。",
             "实现可以换，边界不能换——边界一旦松了（比如开始存坐标），"
             "后面再想收紧就来不及了。"],

            ["v4.21", "2026-11-25",
             "① 明确**权限前提**：数据要先开权限才拿得到、才显示"
             "（约会模式除外，它自动临时提权）；"
             "② 地图显示**对方的全天行程**，每一段标出距离"
             "（共享层新增行程段，落在 `places` 那一档）；"
             "③ **文档整理**：附录 H 改成简表，历年的旧版本文件删掉，只留最新。",
             "「显示出来」省掉的是用户自己看地图、自己归纳的那一层。"],

            ["v4.20", "2026-11-25",
             "新增 16.5「设备观察的前端呈现」：界面给数据、AI 给理解；"
             "地图与概览两块视图；**权限关掉的字段不是「不显示」是「不存在」**；"
             "新增 `observation_view()` 只读接口。",
             "界面省一层归纳，AI 再省一层。"],

            ["v4.19", "2026-11-25",
             "更正 v4.18 的「冗余所以别共享」："
             "「能自己看出来」与「已经知道了」之间差着一次注意力投入加一次归纳；"
             "规则从「不当情报讲」改成「**相关就该提**」；"
             "「监视感」那个论证不适用于共享（那是隐蔽提示的问题）；"
             "触发条件：自己的观测与对方共享的观测**分开**。",
             "AI 的价值不是提供新信息，是替对方省掉那一层归纳。"],

            ["v4.18", "2026-11-25",
             "共享拆成**四个可以单独开关的小权限**"
             "（里程 / 停留时长 / 作息 / 地点），地点默认关；"
             "新增 `tools/share_probe.py` 两条断言的探针。",
             "一个大开关回答不了「共享哪一部分」。"],

            ["v4.17", "2026-11-25",
             "约会模式：**临时提权 -> 限时共享 -> 还原到用户原本的设置**"
             "（结束 ≠ 还原，要等系统回报）；"
             "采集粒度定为**存停留时序**（本地带锚点、共享只给时长）；"
             "平台改为 **Android 与 iOS 同一层级**并行。",
             "真实情侣的设备型号是混的，只做一个平台就不是真实用户。"],

            ["v4.16", "2026-11-25",
             "把设备观察层的**四条架构决策**定下来："
             "采集与计算在系统层（AI 只读）、权限开关由用户自己按、"
             "约会模式是另一条路、iOS 分发用 TestFlight；"
             "新增不用真机的评测探针。",
             "因为 AI 只读，AI 侧的行为可以先用合成数据测出来。"],

            ["v4.15", "2026-11-25",
             "新增第 16 章「设备观察层」：承诺的质变、"
             "只存语义锚点不存坐标、不确定就不说、数字要轻、"
             "默认不出设备、`/device` 透明面板。",
             "位置数据的敏感度比对话内容高一个量级。"],

            ["v4.14", "2026-11-25",
             "提示通道改成**带类型的信息**：标签 + 内容；"
             "每个标签带一条传递策略（full / degraded / none）；"
             "「自己受挫」降级传递（只留状态不留事由）；"
             "「抱怨对方」由代码红线拦下。",
             "对方那边得能分辨这是哪一类的事。"],

            ["v4.13", "2026-11-25",
             "把隐蔽提示跑成**场景矩阵**（八个场景 × 四条机械断言）；"
             "查出并修掉两件事："
             "① 「时机」不能由数值相似度决定（该用 0.43–0.62、不该用 0.33–0.47，"
             "两边重叠）→ 交给模型判断 + 模型回报用没用上；"
             "② 提示通道上的第二个跨用户泄露（自己的私事被带到对方面前）。",
             "单轮结果不能当结论，场景矩阵是脚本。"],

            ["v4.12", "2026-11-25",
             "修提示的两个病根：**冷启动怪感**"
             "（提示的语义从「可以转达的话」改成"
             "「对方那边 AI 用来提议的材料」）、"
             "**「陪我陪」的歧义**（靠共同记忆判，有出处才许写具体场景）；"
             "新增共同记忆与「只传愿望不传指控」。",
             "对方从没提过这件事，AI 突然替他下判断 = 监视感。"],

            ["v4.11", "2026-11-25",
             "隐蔽提示（hint）从零到一：四道关、独立审稿标准、单向通道、提示池；"
             "**观察模式**（先不真的发出去，人工放行才发）；"
             "**去向记录与结构化报告**（状态是六分类字段，不是散文）。",
             "让 AI 主动开口，又不打扰。"],

            ["v4.10", "2026-11-20",
             "**分级下钻**（阶段 4）：检索不再一次全倒给模型，"
             "停在哪一层由六个可算的停止条件决定；"
             "新增可整体剥离的**终端像素 UI**（横扫光带）。",
             "记忆系统的下一步是「该给的给、不该给的别给」。"],

            ["v4.9", "2026-11-20",
             "记忆分层存储：**阶段 1 话题标签** + **阶段 2 L3 情景层**；"
             "修隐私闸门（记录实际注入的层）与路由规则；去掉本地模型，只用 API 模型。",
             "同一条内容隔 10 天说 3 次，召回 3 条一模一样的。"],

            ["v4.8", "2026-11-20",
             "**L2 印象层**（关于人的可变判断：版本 + 证据 + 衰减 + 退场 + 可否认）；"
             "同时修掉一个 P0：「指标全绿、产品全坏」。",
             "印象是会变的，不能当事实存。"],

            ["v4.7", "2026-11-19",
             "记忆 agent 切到语义嵌入 + 建三层评测；"
             "测出并修掉「AI 会从记忆里挑一条不相干的来回答」。",
             "召回率好看不等于用对了。"],

            ["v4.6", "2026-11-19",
             "记忆 agent 的评测脚手架（召回 / 工具 / 回答三层）。",
             "评测口径要能复算。"],

            ["v4.5", "2026-11-19",
             "下线毒舌与腹黑，性格收缩为四种；出口审稿与流式输出的冲突随之解除。",
             "为了两个性格把主路径搞复杂不划算。"],

            ["v4.4", "2026-11-19",
             "新增第 13 章「Agent 运行时升级方案」"
             "（断点恢复 / 上下文压缩 / 流式输出 / 并行工具调用 / 多 agent / MCP）。",
             "把「要不要多 agent」一次性答完。"],

            ["v4.3", "2026-11-19",
             "性格定制：可切换的 AI 性格 + 三层评测验证。",
             "「我切了之后感觉语气变了」不可信。"],

            ["v4.2", "2026-11-18",
             "记忆系统分层存储（阶段 0）+ 记忆提取独立成并行调用。",
             "回复与记忆判断是两种认知任务，挤在一起会互相抢注意力。"],

            ["v4.1", "2026-11-18",
             "会话与对话历史：终端里 AI 现在记得上一轮说了什么。",
             "连上一轮都接不上，后面所有能力都无从谈起。"],

            ["v4.0", "2026-11-16",
             "定位修订为**单方倾诉 + 转达**；新增第 12 章插件化；调度器落地。",
             "混合模型是本版最大的架构变更。"],

            ["v3.5", "2026-11-13",
             "新增「被唤起 / 在场」之分：群聊里 AI 只在被 @ 时说话；"
             "判定放在代码里（`MentionSpec`），不交给模型。",
             "AI 对每条消息都回应，会接走用户说给伴侣的话。"],

            ["v3.4", "2026-11-13",
             "删掉「思念值」：它的语义是「你不理我，我就想你」，"
             "与站队感知、不诱导情感依赖两条硬约束直接冲突，"
             "且频率与「每周 1–2 次」的承诺对不上。",
             "被惦记 = 有具体的事在惦记你，不等于「它想我」。"],

            ["v3.3", "2026-11-13",
             "新增第 12 章（插件化交付形态 / 边界继承 / 侵入性）；"
             "调解状态机补上三处工程修订。",
             "这个产品是要被嵌进别人的项目里的。"],

            ["v3.2", "2026-11-13",
             "4.4.4.1「判断也交给模型」：退出意图、翻译是否站队、值不值得记，"
             "全部不再靠词表与正则；结构化输出改走 function calling；"
             "新增远端调用容错与推理模型 token 预算陷阱。",
             "正则会误判「算了」的两种语境。"],

            ["v3.1", "2026-11-13",
             "第 3 章扩写：用户与使用形态、第一次体验、与现成方案的差别。",
             "「只有一方愿意用」是常态，不是例外。"],

            ["v3.0", "2026-11-13",
             "第 6 章实施计划与第 8 章两类风险重写；附录 I「骨架实现现状」成形。",
             "从「一份验证设计」改成「一份施工图」。"],

            ["v2.9", "2026-11-12",
             "供应商评测跑出对比表（MiniMax 三个变体）；"
             "行式协议从「可选加速手段」升为「必须支持的路径」。",
             "部分供应商完全忽略 response_format。"],

            ["v2.7", "2026-11-10",
             "补齐四个数值；新增开工前检查清单（12 项）；"
             "阅读指引新增按角色的阅读路径；术语表补 8 条。",
             "承诺要落到具体任务上。"],

            ["v2.6", "2026-11-09",
             "附录 F「技术选择的拍板结果」18 条中 17 条拍板并回写正文；"
             "产出《立项书 · 评审版》。",
             "拍板了就要回写，否则等于没拍。"],

            ["v2.5", "2026-11-09",
             "第 6 章垂直切片与两周开工顺序；第 8 章产品级风险（7 条）；"
             "第 10 章组织与协作补回。",
             "先跑通一条垂直切片。"],

            ["v2.4", "2026-11-09",
             "代码骨架全套模块 + 50 个单测 + 自检脚本 + README + 评测集模板；"
             "规格修订：YAML→TOML、httpx→urllib、pytest→unittest、"
             "泄露审计 7 条扩到 12 条；新增附录 I。",
             "零依赖能跑的骨架。"],

            ["v2.3", "2026-11-09",
             "接口契约与数据格式细化（附录 A / B）。",
             "契约要能直接照着写代码。"],

            ["v2.2", "2026-11-09",
             "章节号重编：新增第 5 章「工程问题与实际方案」，其后顺延。",
             "工程问题要单独成章。"],

            ["v2.1", "2026-11-09",
             "4.2.6 中间层选型：四方案对比与决策。",
             "跨机必然需要一个会合点，但会合点不等于数据库。"],

            ["v2.0", "2026-11-09",
             "终端改为「当前阶段的实现方式」而非产品边界；"
             "模型层重写为本地小模型 + 远端大模型分层"
             "（路由 / 隐私闸门 / 成本 / 延迟 / 降级）；新增多 agent 架构评估。",
             "混合模型是本版最大的架构变更。"],

            ["v1.4", "2026-11-06",
             "跨机拆成「要不要跨机 / 跨机要不要中枢」两问；四方案对比；"
             "本阶段选 A、产品化阶段选 C、明确否 D。",
             "现在要证明的是机制，不是异地可用。"],

            ["v1.3", "2026-11-06",
             "4.2.5 中间层选型：真相源不变（本地 MD 权威、"
             "中枢是可丢弃的加密邮箱）、存储选 SQLite；"
             "端到端加密的真正理由是「删除承诺」。",
             "选型标准是「能否干净删除」，不是性能。"],

            ["v1.2", "2026-11-06",
             "新增 4.3.4 框架选型：不引入也不 fork LangChain，按其协议形状自研；"
             "新增 4.2.4 部署拓扑与同步对象边界。",
             "隔离的可证明性优先于开发便利。"],

            ["v1.1", "2026-11-06",
             "第 4 章重写为系统架构与实现规格；"
             "实施计划下沉到 30 个任务与 4 个里程碑；"
             "新增性能预算、接口契约、数据格式、自测剧本与排障手册。",
             "现阶段最不确定的是系统能否跑通，不是能不能招到人。"],

            ["v1.0", "2026-11-06",
             "初版立项：核心假设、边界、停止条件、技术方案、"
             "对外文件、应急预案与待确认清单。",
             "—"],
        ],
        [1.4, 1.9, 8.6, 3.3], size=8.5)







    b.spacer(12)







    b.note("下一步", "本文件通过 P0 评审后，第一步不是写代码，而是三件事："







           "① 把 6.1.2 的 12 项开工前检查清单逐项勾掉"







           "（其中第 4–7 项就是附录 F 里那四个「待填」的数值，由 T0.1 落盘）；"







           "② 按 4.3.2 把环境装起来，确认 qwen2.5:3b 与嵌入模型能在本机跑通；"







           "③ 然后按 6.1.1 的 D1–D9 日程做垂直切片——"







           "第 9 天应该有一个能对话、能记住、且两人之间不会串层的最小终端程序。"







           "并行地，把 4.4.9 的评测脚手架搭好、写满 20 组评测句对，"







           "这样下周只需跑三家，不必现写语料。", "info")







