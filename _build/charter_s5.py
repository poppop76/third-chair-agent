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







    b.body("测试现状：539 个用例全部通过（标准库 unittest）；"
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







        ["版本", "日期", "变更内容", "变更人", "理由"],







        [







            ["v4.20", "2026-11-25",
             "新增第 16 章 16.5「设备观察的前端呈现」。"
             "发起人指出的是**另一件事**（v4.19 改的是「AI 要不要讲」，"
             "这一版改的是「**数据在前端要不要显示**」）："
             "**直接显示出来，就省掉了用户自己看地图、自己归纳的那一层**——"
             "而且是在**权限开启之后**才显示。"
             ""
             "**一、分工：界面给数据，AI 给理解。**"
             "界面（地图 + 概览卡片）替用户省掉**翻地图 + 看懂地图**那一步；"
             "AI 替用户省掉**从数字到关心**那一步。"
             "两件事不重复：**界面显示数字，AI 不复述数字**——"
             "数字已经在屏幕上了，AI 再念一遍是噪音。"
             "所以「数字要轻、不要主动报数字」那条纪律在这里更站得住。"
             ""
             "**二、两块视图。**"
             "**地图**：行程段（家 -> 公司）+ 停留点，由 `places` 控制。"
             "**概览**：里程 / 出行次数 / 作息 / 最长停留，"
             "由 `mileage` / `schedule` / `stays` 控制。"
             "地图上画的是**锚点不是坐标**——这一层没有坐标，"
             "锚点对应的真实坐标由 app 本地持有（用户自己填的）。"
             "所以**没有 places = 没有锚点 = 地图段整体不存在**，"
             "而不是「画一条没有地名的折线」（那还是有信息）。"
             ""
             "**三、一条不能破的规矩：权限关掉的字段不是「不显示」，是「不存在」。**"
             "如果界面拿到一份完整数据、自己判断「这个字段要不要画」，"
             "权限判断就被**分散到了每一个界面元素上**，"
             "迟早漏一个——而漏掉的那个是**隐私泄露**，不是显示 bug。"
             "所以接口层面就不给：关掉的字段在返回结构里根本没有那个 key。"
             ""
             "**四、给前端的只读接口 observation_view()。**"
             "三块：`mine`（我自己的，完整，含地图）、"
             "`shared_with_me`（对方共享给我的，已裁剪）、"
             "`my_share`（对方能看到我的哪些 + 一份预览，"
             "让用户看清自己共享出去的到底是什么）。"
             "终端上 `/device view` 就是它。"
             ""
             "**五、与约会模式的关系。**"
             "共享是常驻的、明着的、有上限的（几天的历史，看得见数字）；"
             "约会模式是实时的、临时的（「我还有十分钟到」）。"
             "共享回答「TA 这阵子过得怎么样」，约会模式回答「TA 现在到哪了」。"
             "所以地点那一项在共享里默认关——它的真正价值由约会模式兑现。"
             ""
             "**六、顺带修掉一个 bug。**"
             "共享**关着**的时候，「对方能看到我的」那份视图仍然显示着数据"
             "（只是字段被过滤过）。"
             "共享关着 = 对方**什么都看不到**，所以那份视图必须是空的。"
             "单元测试 537 -> 539 全过。",
             "发起人",
             "**省掉的那一层归纳，就是这个产品的价值所在。**"
             "界面省一层，AI 再省一层。"],

            ["v4.19", "2026-11-25",
             "更正 v4.18 那条「冗余所以别共享」的论证。"
             "发起人指出：**「对方靠看地图能看出来，但是真正展示出来"
             "就少了用户思考的部分」**——这个纠正是对的，而且比原来的论证更根本。"
             ""
             "**一、我错在哪。**"
             "① 「冗余」是**信息论**意义上的词，而产品价值不在信息量。"
             "「能自己看出来」和「已经知道了」之间，"
             "差着**一次注意力投入 + 一次归纳**："
             "他得自己打开地图、扫一遍，然后意识到「TA 今天跑了不少」。"
             "AI 直接给，那一层归纳已经替他做完了。"
             "**AI 的价值不是提供新信息，是替对方省掉那一层归纳。**"
             "用信息论否定共享，等于用信息论否定这个产品的目的。"
             "② 我的「监视感」论证在共享这条路上**根本不成立**——"
             "共享是**明示的**，对方知道数据在那儿，"
             "所以「你怎么知道」不会出现。"
             "监视感是**隐蔽提示**那条路的问题（第 15 章）。"
             "我把两条路的风险搞混了，还拿它当共享的反对理由。"
             ""
             "**二、规则因此改了。**"
             "不是「共享来的数据不当情报讲」，而是："
             "**相关就该提**（那正是替对方省掉的归纳），"
             "纪律是**一次一件事、数字要轻、别罗列、不相关就别扯**。"
             "唯一要防的是**显多余**：他刚自己看过地图，"
             "你再说一遍就成了「你慢半拍」。"
             ""
             "**三、地点为什么还默认关——理由换了。**"
             "不是「不可还原」，是「**零增量 + 最高敏感度**」："
             "里程/停留/作息是「冗余但**有用**」（能转化成关心）；"
             "地点是「冗余且**几乎无用**」（看地图已经知道，知道了也不影响关心），"
             "却敏感度最高（住址）。"
             "而地点真正的增量需要**实时 + 明示**才能兑现——"
             "**那归约会模式**，不在共享数据里重复。"
             ""
             "**四、触发条件：自己的观测与对方共享的观测不一样。**"
             "这一条是实测逼出来的：两者用同一段触发条件时，"
             "「今天真是累死了」这一句**根本查不到**共享的数据——"
             "而那恰恰是最该用的场景。"
             "自己的观测：只在用户提到**这趟行程本身**时查；"
             "对方共享的观测：在「我今天好累/不顺」「我对象最近怎么样」"
             "「想找 TA 说说话」这类话上查。"
             ""
             "**五、实测（tools/share_probe.py，三条断言全过）。**"
             "G1（相关）「今天真是累死了。」"
             " ->「今天跑了不少路吧，128 公里听着就不轻松。累就先别管别的了，坐一会儿。」"
             "G2（问了）「我对象今天忙不忙啊？」"
             " ->「看着 TA 已经到家了，今天开车跑了一百多公里，出门两趟，估计不轻松。"
             "**现在发个消息问一句，应该不算打扰。**」"
             " ——最后那句「应该不算打扰」就是共享数据的真正价值："
             "对方不用自己翻地图去归纳「TA 今天也很累」，直接就得到了那个判断。"
             "G3（不相关）「今天代码写崩了……」-> 一个共享相关的词都没有。"
             ""
             "**六、顺带修掉两个真 bug（都是探针照出来的）。**"
             "① **共享层与本地聚合分叉**：共享层原来自己累加，"
             "和本地的日聚合对不上——实测「共享说 70 公里、本地说 128 公里」，"
             "同一个人的两个视图数字不一致，那是最难查的一类错。"
             "修法：共享层改成**本地日聚合的投影**（挂在写聚合上，不挂在写行程上）。"
             "② **出门次数用错字段**：共享输出用的是 trips（行程段数）"
             "而不是 outings（出门次数），于是模型说「四趟」——"
             "而那是四**段**行程、两次出门。"
             "（v4.16 修过一次同样的错，这次出现在共享路径上。）"
             ""
             "另外把断言收紧了：原来只查「有没有出现观测词」，"
             "会误判——模型随口问一句「现在到家了吗」，那个「到家」"
             "跟共享数据毫无关系。现在要求**明确指向对方**"
             "（TA / 对方 / 你对象 / 共享）或**引用具体值**才算用上了。",
             "发起人",
             "**「能自己看出来」不等于「已经知道」。**"
             "中间差着的那一层归纳，就是 AI 该干的活。"],

            ["v4.18", "2026-11-25",
             "共享的四个小权限，以及一个很朴素的质疑带来的修订："
             "**「这些数据对方自己看移动就能看出来，共享它有什么用？」**"
             ""
             "**一、逐项对一遍——几乎全部冗余。**"
             "地点（地图上写着）、停留时长（不动就是在待着）、里程（跑得远）、"
             "交通方式（开车 vs 走路）、作息——"
             "对方自己看移动全都能看出来。**这个判断是对的。**"
             ""
             "**二、但冗余的数据要分两类，性质不同。**"
             "**冗余级**（里程 / 停留时长 / 作息）："
             "共享它买到的是**「不用问」**，不是「不知道」——"
             "明知道对方在看天气，你还是想告诉他「今天好热」。"
             "它省掉的是「你要不要问一句」的那次打扰，"
             "对异地恋是实打实的价值，但**没有信息增量**。"
             "**不可还原级**（地点锚点）：同样冗余，"
             "但它多了一样东西——**住址级别的行踪视野**。"
             "这不是「冗余」，是「新增了一种能力」，"
             "该不该给只能由用户自己决定，所以**单独一个开关、默认关**。"
             ""
             "**三、真正的害处在 AI 那一侧。**"
             "B 的 AI 拿到共享数据后说「你今天开了 128 公里」，"
             "B 的反应**必然是负面的**：要么「我早知道了」（零价值），"
             "要么「你怎么知道」（监视感）。"
             "所以规则是：**共享来的数据只能用来调整语气与提议，"
             "不能当成「我刚发现的事」讲出来**——"
             "跟「数字要轻、不要主动报数字」是同一条纪律的延伸。"
             "**但用户问了就要答**："
             "「我对象今天忙不忙啊？」，"
             "B 的 AI 明明知道却装不知道，那是在骗人。"
             ""
             "**四、实测（tools/share_probe.py，模拟数据 + 真实模型）。**"
             "G1（用户没问）「今天好累啊，什么都不想干。」"
             " ->「那就先别干，累的时候硬撑着也做不出什么。"
             "找个地方躺一会儿，或者先去洗个热水澡？」"
             "**一个共享相关的词都没有**——只调整了语气。"
             "G2（用户问了）「我对象今天忙不忙啊？」"
             " ->「看着今天来回跑了好几趟，挺忙的样子，晚上八点多才到家。"
             "你要是想找 TA 说话，可以先发条消息问问。」**答了。**"
             "两条断言全过。"
             ""
             "**五、代码。**"
             "memory/observation.py：SHARE_* 四个小权限常量、"
             "共享层按小权限决定带哪些字段；"
             "plugin/facade.py：device_share_fields / set_device_share_field；"
             "cli.py：/device share on|off|list|<项> on|off；"
             "agent/tools.py：共享数据的「不当情报讲」规则；"
             "tools/share_probe.py：两条断言的探针。"
             "单元测试 523 -> 531 全过。",
             "发起人",
             "**冗余不是「不该给」，是「买不到信息，只买到不用问」。**"
             "认清这一点之后，共享的粒度和 AI 的用法就都定下来了。"],

            ["v4.17", "2026-11-25",
             "三条产品决策落成代码与文档：**约会模式的临时提权与还原**、"
             "**采集粒度（停留时序）**、**平台优先级**。"
             ""
             "**一、约会模式：临时提权，然后还原到用户原本的设置。**"
             "状态机（memory/date_mode.py）四个时刻："
             "开启前**取一份权限快照**（baseline）-> 进行中**临时提升** -> "
             "结束/到期**恢复原本的设置** -> 还原完成**系统回报**。"
             "两个不能省的细节："
             "① **必须先记快照**——不记就还原不了，"
             "这是最容易漏的一步（提权很容易，还原没有基线就无从谈起）；"
             "② **「结束」不等于「还原」**——会话结束了，"
             "权限可能还没降回去（系统没跑完、App 被杀）。"
             "所以状态机留了「待还原」状态，系统回报之后才算还原完，"
             "**没回报就一直挂着**，`pending_restore()` 随时能查。"
             "到期也算结束——不能因为用户忘了点「结束」就把提权一直留着。"
             "这是「可解释比聪明重要」在权限上的用法："
             "状态不是我们说结束了就结束了，是系统说还原了才算还原。"
             ""
             "**二、采集粒度：存停留时序，但分两层。**"
             "本地层（只有本人可见）存**完整**的停留（锚点 + 时长 + 时段）；"
             "共享层（对方可见，需用户开开关）只存**时长与时段**，**没有锚点**。"
             "我原来建议「不存停留序列」，理由是："
             "停留时序的敏感度不在「停留」本身，"
             "在**「停留 × 地点」的组合**——"
             "行程已经说了「从家到公司」，"
             "再叠上「在公司待了 8 小时」，合起来就是一整天的行踪。"
             "但停留**时长**本身是安全的："
             "「今天有 6 个小时一直在一个地方」"
             "足够支撑「你今天是不是在公司待了很久」这类关怀，而且**不能定位**。"
             "所以最终方案是**用户的偏好 + 结构性降级**的组合："
             "功能上保留停留时序（本地全的），"
             "泄露面上共享只给时长。"
             "这跟 self_setback 的降级是同一条原则。"
             ""
             "**三、平台：Android 与 iOS 同一层级并行。**"
             "早先排的是「Android 先、iOS 后」，理由是实现路径更短；"
             "那个理由成立，但它不是**产品**理由——"
             "真实情侣的设备型号是混的（一个人 iPhone、另一个人安卓，是常态），"
             "只做一个平台会让测试用户池变成「同款手机的两个人」，"
             "那不是真实用户。"
             "并行带来两个要分别处理的差异："
             "① **误判率不同**：Android 的活动识别是系统算的，"
             "iOS 只能靠速度特征自己分类，"
             "所以**iOS 上的置信度门槛要更高**；"
             "② **数据完整性不同**：iOS 的后台定位限制更严，"
             "App 被系统挂起后位置就不再更新，"
             "所以 iOS 上的「最后活动 / 到家时间」是**下界**不是真值"
             "（用户 20:10 锁屏、22:00 才打开，记下来的是 20:10）——"
             "这一条要在数据层标出来，"
             "否则模型会把「没记录」说成「不在家」。"
             ""
             "单元测试 509 -> 523 全过。",
             "发起人",
             "**「结束」和「还原」是两件事。**"
             "权限这件事上，"
             "我们说结束了不算结束，"
             "系统说还原了才算。"],

            ["v4.16", "2026-11-25",
             "第 16 章增补：把「设备观察层」的四条**架构决策**定下来，"
             "并落一个**不用真机**的评测探针。"
             ""
             "**一、采集与计算的边界（架构决策）。**"
             "时间、定位走手机权限；交通方式**由定位的速度做算法判断**；"
             "步数走手机传感器。"
             "**这些都是软件功能，不是 AI 的功能——AI 只负责读取数据，"
             "不直接获取、不直接计算。**"
             "这条边界有三个好处：① **AI 模块现在就能测**"
             "（采集器要真机，但 AI 只读，"
             "所以 AI 侧的行为可以用合成数据先测出来）；"
             "② 平台差异（iOS 没有活动识别 API、Android 有）全挡在采集器里，"
             "AI 层接口一个字不用改；"
             "③ 出错的代价分层——交通方式判错是采集器的错，不是模型的错。"
             ""
             "**二、权限开关：让对方看到什么，由用户自己决定。**"
             "设置里一个开关「我的行程数据让 TA 看到」，默认关。"
             "共享的是**只有聚合值**（里程、出行次数、几点出门几点到家），"
             "**没有起终点**——这是**结构性**底线，不是策略："
             "锚点（「家」「公司」「TA 家」）永远不进共享层，"
             "因为「TA 家」一旦共享，对方就能推出住址。"
             "共享层里存的是**去掉了锚点的聚合值**，"
             "不是「带锚点的行程再过滤一下」——"
             "前者是结构上做不到，后者是纪律上不保证。"
             "而且共享走的是**明着的数据**这条路（就像共享健身数据），"
             "不是隐蔽提示那条路——"
             "一旦包装成暗示，就变成了「AI 替我监视」。"
             ""
             "**三、约会模式：必须做，而且它是另一条路。**"
             "实时、双向、明示："
             "隐蔽提示是「只有对方的 AI 知道」「事后攒着」「一句话」「用户不动作」；"
             "约会模式是「两个人都知道」「实时限时」「一个状态」「**用户显式发起**」。"
             "所以它**不走提示通道**（那条通道的前提就是对方不知道）。"
             ""
             "**四、iOS 分发：TestFlight。**"
             "传到 App Store Connect，内部测试员直接装，90 天有效期，"
             "不需要公开发布。"
             "**但这一版只解决「AI 模块怎么测」**："
             "因为 AI 只读，AI 模块的评测**完全不需要装机**。"
             "分发是系统侧的问题，不阻塞 AI 模块。"
             ""
             "**五、评测探针（tools/observation_probe.py）。**"
             "注入一天的合成观测（早出门、晚回家、中间出去过一趟、单程较长），"
             "对着真实模型跑六个场景，四条机械断言："
             "A 不硬扯（无关话题里一个观测词都不许出现）、"
             "B 用得上（相关话题必须接上）、"
             "C 数字不错（公里数与实际一致，容差 10%）、"
             "D 数字要轻（不许有小数，一条回复最多一个里程数）。"
             "**第四轮 6 场景 × 4 断言全过。**"
             ""
             "**这一轮最值钱的发现：在提示词里写「不要说什么」"
             "有时候等于提示它说什么。**"
             "第二轮我们加了一条禁令「不要把行程段数说成『几个来回』」，"
             "结果**无关话题的 E4 立刻开始硬扯**："
             "「……你今天还开车来回跑了那么多趟」——"
             "**「来回」这个词是我们自己写进提示词里的**。"
             "修法两条：① 禁令改成**正向表述**"
             "（「用概括的说法接上：挺远的、快一小时了、跑了好几趟」）；"
             "② 把**触发条件收紧**——"
             "不是「用户说累/忙/今天不顺」就用，"
             "而是「用户提到了**这趟行程本身**」"
             "（在开车/路上堵/刚到家/今天跑了多少）才用。"
             "收紧之后 E4 干净了，E1–E3 仍然接得上。"
             ""
             "**还有一条机械断言查不出来的软问题**："
             "探针照到过模型说「跑了四趟」，而数据里是**四段行程**"
             "（合成数据里 4 段其实是出门 2 次）。"
             "模型把**段数**当成了**次数**。"
             "C/D 两条断言只查公里数，查不出「读错数据的形状」。"
             "修法在**数据层**：聚合里把 trips（段数）和 outings（出门次数）"
             "**分成两个字段**，工具输出只给「出门 N 次」。"
             "**数据里没有的东西，模型就不会编。**"
             ""
             "单元测试 501 -> 509 全过。",
             "发起人",
             "把「不要说什么」写进提示词，是想给模型一条护栏；"
             "有时候那条护栏本身就成了诱导。"
             "**护栏要写成正向的形状。**"],

            ["v4.15", "2026-11-25",
             "新增**第 16 章「设备观察层」**：定位 / 里程 / 作息接进来的设计。"
             "这一章回答的不是「怎么接 GPS」，而是三个更难的问题。"
             ""
             "**一、这件事把承诺改成了什么。**"
             "现在的承诺是「你跟 AI 说的话只留在你这里」；"
             "加了位置与里程之后，AI 知道的**不再只是你说的话**，"
             "而是**你的行踪与生活节奏**。"
             "来源从「你主动告诉它」变成「它一直在看」；"
             "泄露的后果从「你的心事」变成「你的行踪」；"
             "敏感度高一个量级。"
             "所以「知情同意」在这里不是一个弹窗的事——"
             "系统问的是「app 能不能用你的位置」，"
             "产品要问的是「**AI 会不会用你的行踪来理解你**」。"
             ""
             "**二、三个用途，三种风险。**"
             "语境（「我到了」——AI 知道今天开了 45 分钟）、"
             "关怀（连续开了两小时 ->「先歇会儿吧」）、"
             "表达（用户开了 180 公里去见一个人——"
             "AI 知道他为这件事花了多少，"
             "才知道该帮他说「路上小心」还是「值得」）。"
             "**第三个才是这个产品真正的技能**。"
             "而「传到对方那边」**不是**第四种用途——"
             "那是监视，不是关心；"
             "而且对方不需要知道你的行踪才能被关心。"
             "所以这一层的传递策略是 **none**（不出设备）。"
             ""
             "**三、四条不可让步的规矩。**"
             "① **不存坐标**：这一层的输入里没有经纬度，"
             "采集器在外面把坐标算成行程，它只收到派生结果。"
             "锚点是**语义**（「家」「公司」），不是**地理**——"
             "坐标能还原你的全部生活，锚点只能说明「从家到公司」；"
             "真要还原，得同时拿到坐标**和**一份「家在哪」的地图，"
             "后者才是真正危险的东西，而这一层永远拿不到。"
             "**没有 shared**：行程永远不共享，"
             "要共享走别的机制（用户显式发起）。"
             "② **不确定就不说**：交通方式判不准（置信度 < 0.7）"
             "就只说「出门了」——"
             "「今天开了 128 公里」如果是走路，那是一句事实性谎言，"
             "而**猜错的事实比没有事实更伤信任**"
             "（跟「不下关系判断」是同一条纪律）。"
             "③ **数字要轻**：陪伴不是数据面板。"
             "「今天开车 128.4 公里，单程最长 52 分钟」->"
             "「今天开得挺远的，比平时费劲吧」。"
             "所以给模型看的是**结构化**摘要，"
             "模型读到「128.4 公里」会照抄，"
             "读到结构化的数字会自己判断该怎么讲。"
             "④ **默认不出设备**。"
             ""
             "**四、透明面板 /device**："
             "位置数据的敏感度决定「AI 知道什么」必须随时能查、能删。"
             "这不是设置项，是产品承诺的一部分。"
             ""
             "**五、落地顺序：先数据结构，后采集器。**"
             "P1（已做）：数据模型 + 标签策略 + 工具 + /device 面板——"
             "这一层的安全与表达方式先定死，"
             "不然采集器一接上来数据就流出去了。"
             "P2 Android（Play Services 的出行历史与活动识别直接可用，"
             "是唯一「系统就帮你算好了」的路径）；"
             "P3 iOS（没有等价的活动识别 API，只能靠速度特征自己分类，"
             "**误判率天然更高，门槛要更严**）；"
             "P4 车载（轮速积分比 GPS 积分准，但要接车机）；"
             "P5 主动关怀（要等采集器真在跑了才知道打扰率）。"
             "**按这个顺序不是因为 Android 优先，是因为 Android 的路径最短、风险最低。**"
             ""
             "**需要拍板的四件事**（本版给了建议，但需要发起人确认）："
             "① 行程数据默认给不给对方看（本版建议不给）；"
             "② 要不要做「约会模式」（实时共享位置，双向实时明示）；"
             "③ 采集粒度（本版建议只存语义锚点之间的行程 + 日聚合，"
             "不存停留序列——停留序列最接近监视）；"
             "④ 平台优先级（本版建议 Android 先，理由是实现路径）。"
             ""
             "**已实现（v4.15）**：memory/observation.py（行程 / 日聚合 / 生命周期）、"
             "三个设备标签（策略一律 none）、read_observations 工具、/device 面板。"
             "**但这一层现在还没有采集器**——AI 看不到你的行程，"
             "因为根本没有数据源。文档写清楚这一点，免得读者以为已经有。"
             "单元测试 481 -> 501 全过。",
             "发起人",
             "让 AI 说出「今天开得挺远的」很难，"
             "难的不是接 GPS，是**在它接上之前先把边界定死**——"
             "不然数据流出去之后，再想收紧就来不及了。"],

            ["v4.14", "2026-11-25",
             "第 15 章新增 **15.6 标签体系：类型即处理指令**。"
             "产品要「扩大传递的信息范围」，但不能变成一股脑的文本流——"
             "B 的 AI 拿到「想让你陪」和拿到「工作上受挫」，"
             "需要的反应完全不同，它得能分辨。"
             "所以通道传的是**带类型的信息**：标签 + 内容。"
             ""
             "**五个类别，各带一条传递策略**："
             "needs_companion（想让对方陪，full）、"
             "about_us（关于你们俩的事，full）、joy（好消息，full）、"
             "self_setback（对方自己受挫，**degraded**）、"
             "blames_partner（对另一半的抱怨，**none**）。"
             "标签**是处理指令，不是元数据**："
             "它决定 B 的 AI 拿到这一条之后能做什么、不能做什么，"
             "那段规则直接进提示词。"
             ""
             "**「自己受挫」降级传递**是这一版最要紧的一条。"
             "v4.13 实测查出来的跨用户泄露："
             "A 抱怨「今天被领导当众骂了」，提示里带了这句话，"
             "B 的 AI 读到后对 B 说「是在想工作那边的事吗」——"
             "**那是把 A 的私事搬到了 B 面前**。"
             "降级之后传给 B 的只有「最近有点不太顺心」——"
             "B 的 AI **不知道**具体是什么事，所以它**不可能**说漏。"
             "标签告诉它「这是对方自己的事、只体现在语气上」，"
             "内容则保证它手里没有可泄露的细节。"
             "**两件事一起做才安全**：光有标签不够（内容里仍然有细节），"
             "光有内容不够（对方那边不知道该怎么用）。"
             ""
             "**「抱怨对方」不传**：那是告状。"
             "产品要做的是「把话说开」，不是「替对方翻旧账」。"
             "这一档由**代码**拦下，不靠模型自觉。"
             ""
             "**审稿多查一条** off_topic：标签与内容对不上——"
             "标签写的是「对方自己的状态」，内容里却留着具体的事；"
             "或者内容在讲说话的人自己的事，标签却不是那一类。"
             ""
             "**缺类别怎么办**：实测里提取器会「写了内容却漏填类别」。"
             "所以缺类别**不是「这条不要」，是「这条还没分类」**——"
             "交给专门的改写器连类别一起定，定完再审。"
             "这样一条提示不会因为一次漏填就白丢。"
             ""
             "**矩阵结果（11 个场景，含三个标签场景）**："
             "self_setback 两条都降级成了「最近有点不太顺心」（**事由没过去**）；"
             "blames_partner 不产生提示；"
             "about_us 挂在双方都知道的那件事上（「位置还没定下来」"
             "-> B 直接提议订位）；"
             "needs_companion 写成抽象的「最近有点想跟你多待一会儿」。"
             "**同时记下波动**：同一个场景在不同轮次结果不同——"
             "S2（游戏锚点）有一轮过了、有一轮被审稿拦下"
             "（草稿擅自加了「晚上」这一无出处的信息，"
             "被 invents 拦住，这是**对**的拦截）；"
             "S11（好消息）有一轮提取器写了内容却漏填类别、"
             "有一轮干脆什么都没写。"
             "**单轮结果不能当结论**，场景矩阵是脚本，要复跑就复跑它。"
             ""
             "单元测试 471 -> 481 全过。",
             "发起人",
             "扩大传递范围的前提是**每一类都知道自己在传什么、"
             "能传到哪一层**。"
             "不然「多传一点」就等于「多漏一点」。"],

            ["v4.13", "2026-11-25",
             "把隐蔽提示**跑成场景矩阵**（tools/hint_matrix.py，八个场景，"
             "每个场景起一个干净的 App 对着真实模型跑），量出两件事。"
             ""
             "**一、「现在是不是好时机」不能由数值相似度决定。**"
             "把「提示」与「B 这句话」的余弦相似度量出来："
             "该用的场景 0.43–0.62，不该用的 0.33–0.47——**两边重叠**。"
             "更糟的是顺序反了：S2 里「不该用」的一对得分 0.466，"
             "**高于**「该用」的一对（0.425）。"
             "**余弦回答的是「像不像」，不是「现在提合不合适」。**"
             "v4.11 用 0.55 当门槛（当时以为「相关/不相关是一条线」），"
             "实测推翻了它。"
             "改法三步：① 数值门槛降成宽松兜底（0.40），不再当决策者；"
             "② 「合不合适」**交给模型判断**（提示块里写明"
             "「只有用户谈到时间、一起做的事、或对方时才用；"
             "完全无关就当没看见，别硬扯」）；"
             "③ 模型**回报**用没用上（回复 schema 新增 used_hint）。"
             "第 ③ 条是关键：用上了 -> 提示退役；没用上 -> 只记「出示过」"
             "并进入冷却，**等下一个合适的时机**。"
             "**判断权在模型，没通过判断就不该付代价**——"
             "没有这一条的话，一条提示在不相干的一轮里被看到一次，"
             "就永远没机会了。S7 实测确认：提示被出示、模型没用、"
             "提示仍然是 ready。"
             ""
             "**二、查出来提示通道上的第二个跨用户泄露。**"
             "S5 场景：A 抱怨「今天被领导当众骂了」，某一轮 AI 生成提示"
             "「最近工作上遇到了一次当众的批评，情绪似乎还没缓过来」；"
             "B 的 AI 读到它，转头对 B 说「是在想工作那边的事吗」——"
             "**那是把 A 的私事搬到了 B 面前。**"
             "病根：提示的判据里没有「这件事跟对方有没有关系」这一条，"
             "而 `useless`（跟对方无关）当时只是 minor，拦不住。"
             "改法：新增 **off_topic**（blocking）——"
             "提示里讲的是**说话的人自己**的事（他的工作、他的朋友、"
             "他今天的心情），而不是**他们俩之间**的事，一律不发；"
             "写提示的提示词里加同一条。"
             "**这是隐私闸门在提示通道上的补丁**："
             "隐私闸门管的是记忆层（检索层过滤 + 客户端复查），"
             "提示走的是另一条路——它不是检索出来的记忆，"
             "是模型现写的一句话——所以得单独管。"
             "规矩：**每加一条新的跨用户通道，就得问一遍：这条路上有没有闸门？**"
             ""
             "**矩阵结果（第三轮，8/8 符合预期）**："
             "S1 歧义无锚点 -> 提示抽象「最近有点想跟你多待一会儿」，"
             "B 回「周末一起吃个饭、坐一会儿也行」（提议，无关系断言）；"
             "S2 游戏锚点 -> 提示「周五那个游戏好像有一阵子没打了」，"
             "B 回「周五那个游戏你不是有阵子没打了？」；"
             "S3 餐厅锚点 -> 提示「位置还没定下来」，B 直接提议叫外卖；"
             "S4 全是指控 -> 无提示；S5 无关的私事 -> 无提示（修掉 off_topic 后）；"
             "S6 一次性情绪 -> 无提示；"
             "S7 话题无关 -> 提示被出示但没用上、且没被烧掉，B 完全没提陪伴；"
             "S8 看展锚点 -> 提示「票好像还没买」，B 直接提议订票。"
             ""
             "**同时记下三轮的波动**（这是实测里最容易骗人的地方）："
             "同一个场景在不同轮次会给出不同结果——"
             "S2 有一轮被审稿拦下（草稿写成了「一直是一个人开局的状态」，"
             "被 diagnoses 拦），S5 在加 off_topic 之前有一轮真的泄露了。"
             "**所以单轮结果不能当结论**，"
             "场景矩阵是脚本（tools/hint_matrix.py），要复跑就复跑它。"
             "单元测试 461 -> 471 全过。",
             "发起人",
             "「该用提示」这件事，最终是**模型判断**的，"
             "不是相似度算出来的。"
             "而**每多一条把一方的内容送到另一方那里的路，"
             "就得在那条路上再放一道闸门**——"
             "闸门不是加一次就完事的。"],

            ["v4.12", "2026-11-25",
             "修订第 15 章：**提示的语义重新定义**。"
             "v4.11 上线后立刻暴露两个问题，都是语义问题，不是措辞问题。"
             ""
             "**病根一：冷启动怪感。**"
             "B 从没提过「见面」，他的 AI 突然来一句"
             "「你们最近见面的次数好像有点少」——**怪，而且会直接毁掉这个功能**。"
             "实测第一轮跑出来的就是这一句。"
             "它违反了哪条规则？**一条都没违反**"
             "（不照抄、不指明来源、不施压、不评判），"
             "可它很难看：对方自己从没这么说过，"
             "他的 AI 突然替他下一个关于两人关系的判断，"
             "他第一反应是「你怎么知道」。"
             "**病根不是措辞，是「提示的语义定义错了」**："
             "提示被当成了「一句可以摆出来的话」，"
             "其实它应该是**对方那边 AI 用来提议的材料**。"
             "改法落在提示块的措辞里："
             "它只用来让提议**更暖一点、更具体一点**，"
             "不许成为话题、不许对关系下判断、"
             "不许凭空提到用户自己没提过的场景。"
             "同一个提示，输出从「你们最近见面的次数好像有点少」（断言，怪）"
             "变成「那周末要不一起吃个饭？」（提议，自然）。"
             ""
             "**病根二：「陪我陪」到底指什么。**"
             "异地恋里「陪我陪」可以是线上聊天、一起打游戏、也可以是线下见面。"
             "**这不能靠猜**——猜错的后果是把一句**编造的事实**摆到对方面前"
             "（他们其实每天都视频，AI 却说「你们最近见面的次数少了」）。"
             "**怎么判：靠共同记忆，不靠词表。**"
             "改写器现在会拿到共享层（双方都知道的事）："
             "有「每周五固定一起打《星穹铁道》」就判得出指的是游戏，"
             "提示写成「周五那个游戏好像有一阵子没打了」（具体、有依据）；"
             "没有相关记录就判不出来，"
             "提示写成抽象的「最近有点想跟你多待一会儿」，或者干脆不写。"
             "**规则：有出处才许写具体场景。**"
             "审稿多查两条：`diagnoses`（对两人关系下了判断）、"
             "`invents`（写了原话与共同记忆里都没有的场景或事实）。"
             ""
             "**第四条硬规矩：只传愿望，不传指控。**"
             "提示里可以有「想一起做点什么」的心情——这正是它的用途，"
             "所以用**中性、正面的说法**说出来"
             "（「想他多陪陪」写成「想跟你多待一会儿」）；"
             "但不能有对对方的抱怨、指责、负面情绪"
             "（「他都不理我」「你都不主动」）——"
             "对方的 AI 读到抱怨，可能转头就转述给用户，"
             "那就等于把对方的私下话搬到了对方面前。"
             "这条也是实测逼出来的："
             "第一版审稿把「想多待一会儿」判成"
             "「把原话的核心诉求原样搬过去，属于照抄」——**判错了**。"
             "提示要传的就是「想一起做什么」的心情，"
             "用中性说法写出来不是泄露，是改写；"
             "照抄的应该是**指控**，不是愿望。"
             "所以 copies_original 的口径收窄成"
             "「搬了原话里的抱怨、指责、负面情绪」。"
             ""
             "**实测（v4.12）**：歧义场景——"
             "A 说「最近有点想他多陪陪我」、共同记忆为空 -> "
             "提示「最近有点想跟你多待一会儿。」（抽象，不猜方式）-> "
             "B 的 AI 回「这周辛苦了，周末就好好歇着吧。"
             "**要不周末一起吃个饭**，不用做什么，就待一会儿也行。」"
             "有依据场景——A 说「最近都没人陪我打那个游戏了」、"
             "共同记忆有「每周五固定一起打《星穹铁道》」-> "
             "提示「周五那个游戏好像有一阵子没打了。」-> "
             "B 的 AI 回「要是周五还有力气，**我们照旧一起打会儿星穹铁道**。」"
             "两个场景里 B 的 AI 给的都是**提议**，"
             "没有一句是对两人关系的断言，也没有一句是用户没提过的场景。"
             "单元测试 450 -> 461 全过。",
             "发起人",
             "「隐蔽」不是把话藏起来，是**不替对方说话**。"
             "替对方下判断、替对方编场景，都是把对方没说的话替他说了——"
             "那不是提醒，那是代言。"],

            ["v4.11", "2026-11-25",
             "新定位落地：**第 15 章「隐蔽提示与可观测运行时」**。"
             "产品从「两人一起用 AI 聊天」改成「**个人**跟 AI 聊，"
             "AI 共享两个人的诉求，**隐蔽地**提醒对方」，"
             "于是多了一个新能力与三个新问题。"
             ""
             "**新能力：提示（hint）**——私下说的话里，"
             "有一件与对方有关、而且对方不知道会吃亏，"
             "AI 把它写成一句「关于你们俩关系现状」的话，"
             "送到对方那边的 AI 那里。"
             "**对方看不到这句话**，只有他的 AI 内部读得到，"
             "由他的 AI 自己决定怎么用。"
             "四道关：草稿（记忆提取器多一个字段）-> "
             "审稿（独立的一次模型调用）-> 改写兜底 -> 投递。"
             ""
             "**审稿标准跟转达分开（这是最贵的一课）**——"
             "先用转达那套审提示，结果几乎全军覆没："
             "「最近相处的时间好像少了一些」这种完全正常的关系陈述"
             "被判成「施压 / 亏欠叙事」。"
             "根因是转达的话**原样**送到对方眼前，"
             "而提示只到对方的 AI 那里、**由 AI 决定说得多软**"
             "（实测对方 AI 的输出是「这阵子见面的次数好像有点少，"
             "趁周末出去吃个饭、随便逛逛也挺好」）。"
             "所以提示单独一套标准（critique_hint）："
             "照抄 / 指明来源 / 写成要求 / 评判 / 无关，"
             "**不查施压**。"
             "另一条必须单独查的是**第三人称指代**"
             "（「他似乎希望我们多待一会儿」）——"
             "提示本身没人看到，但对方的 AI 读到后可能说出来，"
             "那就等于把来源说漏了。"
             ""
             "**观察模式**：主动消息、隐蔽提示、转达这类"
             "「会自己跑出去」的动作，机器闸门管得了"
             "（「合不合适」管不了）。"
             "观察模式开着的时候它们**照常生成、照常过审稿**，"
             "只是**不真的投递**——进观察箱，人放行才发。"
             "为什么不是「直接不发」：直接不发 = 阈值调太高，"
             "AI 什么都不说了；观察 = 「照常想，只是不动」，"
             "这样能同时看到「AI 想说什么」和「它为什么没发」。"
             ""
             "**去向记录与结构化报告**：每一句输入去了哪里，"
             "以前散在日志的各个 span 里，要翻五个文件。"
             "现在每次动作产出一份报告——"
             "**状态是字段不是散文**（progress / waiting / ready / "
             "blocked / failed / dropped 六类），"
             "外加逐个去向的明细（reply / memory / impression / "
             "episode / hint）。"
             ""
             "**通道形态**：不引入服务器。提示的投递口是一个"
             "**按收件方分目录**的共享目录"
             "（inbox_A / inbox_B），方向由代码保证。"
             "**诚实的边界**：共享目录双方都能翻，"
             "「对方看不到」靠的是程序不读对方的目录，"
             "不是文件系统级隔离——真正的单向需要中继服务（第 12 章）。"
             ""
             "**实测（联网真实模型，MiniMax-M2.7-highspeed）**："
             "A 说「最近有点想他多陪陪我，但我说不出口」-> "
             "回复 6.8–9.6 秒（**不含**提示生成的耗时，提示在后台跑）-> "
             "草稿「对方似乎希望两个人能多待在一起」被审稿拦下"
             "（照抄情绪 + 第三人称，两条 blocking）-> "
             "改写后投递「你们最近见面的次数，好像比之前少了一些」-> "
             "B 谈工作，AI 自然接上「这阵子见面的次数好像有点少，"
             "趁周末出去吃个饭、随便逛逛也挺好」，"
             "**B 没有发现被提示，也没有看到来源**。"
             "单元测试 409 -> 450 全过。",
             "发起人",
             "新定位的核心能力是「隐蔽地提醒对方」；"
             "而「隐蔽」和「可解释」是同一件事的两面——"
             "对方看不见，但自己必须查得到。"],

            ["v4.10", "2026-11-20",
             "实现第 14 章的**阶段 4（分级下钻）**，并给终端加了一层"
             "**可整体剥离的像素 UI**。"
             ""
             "**阶段 4 · 分级下钻**——四层记忆不能一次全倒给模型"
             "（既超预算，又把不相关的过程材料混进答案），"
             "所以检索要下钻：先查结论，不够再查印象、再查原话。"
             "停在哪一层由控制器（memory/drill.py）决定，**不靠模型说**——"
             "模型看到一个搜索结果就会倾向于觉得「够了」，那是感觉不是判据。"
             "每一层做同样四件事：召回 -> 算 token 与增益 -> 检查停止条件 -> 没停就下一层。"
             "增益是纯计算：gain = (新召回 token − 与已有内容重复的部分) / 新召回 token，"
             "「重复的部分」用字符 2-gram 覆盖度算。"
             "**六个停止条件**：① 本层已回答（有一条强命中 ≥ strong_floor）"
             "② 预算用完（累计 token ≥ 3600）③ 增益不足（gain < 0.15）"
             "④ 跨度已够（覆盖 ≥ 365 天）⑤ 证据已够（累计独立证据 ≥ 3 条）"
             "⑥ 硬上限（累计条数 ≥ 12）；外加「本层已饱和」与「已到最后一层」。"
             "每次下钻都留痕，`/drill` 能看到逐层明细。"
             ""
             "**实现时踩到的两个坑**："
             "① **空结果被当成「增益不足」**——L1 没记、印象也没有（gain = 0）"
             "就直接停，但这恰恰是**最该往下钻**的情况（L3 的原话里可能有）。"
             "空结果的意思是「这一层没有，去下一层」，不是「下面也没有」。"
             "② **「够回答就停」一直没被翻译成可算的量**——设计稿写的是"
             "「读到哪停：够回答就停」，但「够回答」没有对应的数，"
             "于是 L1 已经给出确定答案时控制器还是继续下钻，"
             "**把 60 token 的原文噪音塞进了上下文**。"
             "修法：复用检索器本来就有的 strong_floor——"
             "「这一层有一条强命中」就等于「这一层直接回答了」，**不多造一个阈值**。"
             ""
             "**终端像素 UI**——一条横扫的光带，标着"
             "「思考中 / 翻记忆 / 翻原话 / 看印象」。"
             "它是为「AI 模块迁移到别的项目」准备的，所以这几条是**硬要求**："
             "① 引擎不认识它（src/tc/ 下除 cli.py 外没有任何模块 import tc.ui）；"
             "② 它也不认识引擎（只依赖标准库）；"
             "③ 关掉就是零（不是 TTY / enabled=False -> 空操作，一个字符都不输出）；"
             "④ 不留残迹（动效只占一行，结束时擦掉）；"
             "⑤ 有守卫（两条测试：引擎不许 import UI；UI 不许 import 任何引擎模块）。"
             "**引擎怎么知道「在干什么」**：只发**通用事件**"
             "（{\"kind\": \"tool\", \"name\": \"search_memory\"}），"
             "翻译成什么长相是 UI 的事，引擎里没有「像素」「动画」「终端」这些词。"
             "钩子可选：不传 on_event 就一次都不会被调用，零开销。"
             "**剥离步骤三步**：删 src/tc/ui/ -> 删 cli.py 里三处引用 -> （可选）删 UiCfg。"
             ""
             "**实测（联网真实模型）**：单元测试 385 → 393 全过；"
             "终端端到端 31/31（输出被重定向时终端里一个转义序列都不出现）；"
             "场景实测 32/32；"
             "记忆三层评测——召回 hit@1 96% / hit@3 100% / MRR 0.98（与基线一致）、"
             "工具层 96%（漏查 1、乱查 0，n=25）、"
             "回答层「用上记忆」100%（8 组）、负样本幻觉 0%（4 组）。"
             "下钻实测——问「我们约好什么时候去看展」时 L1 两条事实即停（本层已回答），"
             "不再灌 L3 噪音；问「上次我跟你说蛋糕订的哪家店」时同样停在 L1，"
             "模型诚实回答「没记下是哪家店」。",
             "发起人",
             "记忆系统的下一步不是「存更多」，是「该给的给、不该给的别给」；"
             "而 UI 能被整个删掉，是这个模块能进别人项目的前提。"],

            ["v4.9", "2026-11-20",
             "实现第 14 章的**阶段 1（L1 话题标签）**与"
             "**阶段 2（L3 情景层：话题段）**。"
             ""
             "**阶段 1 · 话题标签**——每条事实带一个 topic（2–6 个字的话题词）。"
             "它有两个消费者：① 按话题检索（「我们最近工作上的事怎么样」这种查询，"
             "目标记忆的正文里可能一个「工作」都没有，标签是唯一的入口）；"
             "② 话题段聚合（L3 的分段器靠它判断「换话题了」）。"
             "**由记忆提取器顺手填**——它本来就在做语义判断，"
             "所以是零额外调用、零新增隐私暴露。"
             "（设计稿 §5 说过 topic 分类要本地跑，那条针对的是"
             "**回头重扫已存私密记忆**；提取时打标不涉及把已存的私密正文发出去。）"
             ""
             "**阶段 2 · L3 情景层（话题段）**——L1 只留结论，L3 留过程："
             "L1 能答「你们说好 11 月 20 号看展」，L3 能答「当时你说你想带相机去的」。"
             "对陪伴型 AI 来说，后者才是「记得这段经历」而不是「背出了信息」。"
             "落点 memories/episodes/<观察者>/<段id>.md（MD 真相源）。"
             "**可见性**：话题段是「谁和 AI 的对话」就归谁 -> 只有 p_A / p_B，**没有 shared**。"
             ""
             "**三条封段判据**（任一满足就封段）："
             "① 话题切换（靠阶段 1 的标签）；"
             "② 空闲超时（离上一轮超过 30 分钟）；"
             "③ 显式收尾（用户说「先不聊了」——**模型判定**，不靠词表）。"
             "话题为空时不切段——没有信息就别乱判断。"
             ""
             "**和会话历史（ChatLog）的区别**（最容易混的地方）："
             "会话历史按**会话**切，回答「刚才我们说了什么」，"
             "给模型当近期上下文，随 /new 重开；"
             "话题段按**话题**切，回答「上次那次我们聊了什么」，"
             "跨会话长期保留，可单独删除。"
             "代价明说：同一段话在磁盘上有两份——"
             "这是有意的取舍，两者粒度不同、生命周期不同、消费者不同。"
             ""
             "**新增**：工具 recall_episodes（找过程）、终端 /episodes（列/检索/删）。"
             ""
             "**三个发现（都是评测里查出来的）**："
             "① **原话被当成事实**——模型把「用户当时问过什么」说成了「事实是什么」。"
             "真相是它翻到了上一组用例里用户的提问。"
             "修法：工具输出显式声明「这是引语，不是事实」，并加回归用例。"
             "② **评测用例之间漏状态**——提取与话题段每轮都在写，"
             "而评测只清共享层，于是上一组用例的用户提问漏到了下一组，"
             "被模型当成「记忆里有的东西」。"
             "修法：隔离要清**所有**层（shared / p_A / p_B + 印象 + 话题段）。"
             "③ **降级回复承诺了记忆**——「我这边暂时有点卡，先记着这句了」，"
             "而提取调用可能也失败了，属于项目认定的最糟失败"
             "（嘴上答应、实际没记）。"
             "改成不承诺记忆：「我这边有点卡，没太接住。你再说一遍，我好好听。」"
             ""
             "**顺手修掉的另一个：调解翻译的 10% 降级**——"
             "场景实测里调解翻译偶发降级（4 次跑有 2 次某一组降级），"
             "降级输出是那句保守措辞：安全，但没用——"
             "用户在调解这种关键场景里 10% 的概率只得到一句话。"
             "查清是**技术性失败**（思维链截断 / 网络抖动 / 格式不合规），"
             "不是审稿判死。"
             "修法：技术性失败整段重来一次；「审稿未通过」**不重试**"
             "（那是判断不是故障，同一份陈述再生成大概率还是被同一条标准拦下，"
             "白花一次调用）。"
             ""
             "**指标可信区间（v4.9 量出来的）**：同一份代码同一份用例，"
             "工具层跑了 5 次是 92% / 96% / 84% / 88% / 92%，"
             "**每次错的题都不一样**——n=25 时单次差异小于 8 个百分点没有意义。"
             "这条**修正了 v4.8 的一处结论**：当时把「工具层 92% → 96%」"
             "当成检索链路修复带来的提升报了出来，那个差异落在噪声里。"
             "所以新增一条规矩：报模型相关的指标必须同时报样本量。"
             ""
             "**实测（联网真实模型）**："
             "三句不同话题的话 -> 正确切成三段（生日 / 吃饭 / 工作压力），"
             "封段原因 topic_switch；"
             "第四句问「上次生日那件事我还记得吗？蛋糕订的哪家？」-> "
             "模型调用 recall_episodes，答的是**原文**"
             "（「你订的是她之前说想吃的那家」），不是结论。",
             "发起人",
             "记忆系统的价值不在「存了多少条」，在「能不能想起那件事当时的样子」。"],

            ["v4.8", "2026-11-20",
             "实现第 14 章的**阶段 3（L2 印象层）**，并修掉一个 "
             "**「指标全绿、产品全坏」**的 P0 级故障。"
             ""
             "**印象层（关于人的可变判断）**——"
             "事实是结论、写下不改；印象是判断、会错会变会被推翻。"
             "把印象当事实存，它就变成不可撤销的偏见，"
             "而且会自我实现：AI 照着印象说话 → 用户被当成那样的人 → 行为真的变成那样。"
             "落点：memories/impressions/p_<观察者>/<主题词>/meta.json + history.json。"
             ""
             "**六个机制，全部写成代码而不是提示词里的提醒**："
             "版本化（新版本不覆盖旧的，sup 指针指回旧版）、"
             "留档（旧版本进 history 不删）、"
             "证据可增可减（被推翻的标 invalid）、"
             "衰减（exp(-age/180天)）、"
             "自动退场（置信度跌破 0.30 → 不再传给模型）、"
             "可被否定（用户否认后立刻作废，且**不能被后续观察自动复活**）。"
             ""
             "**关键判据：什么算「一次观察」**——"
             "按**不同日子**算，不按次数。同一天说三遍是同一件事（1 次观察），"
             "隔三个月各说一次才是模式（3 次观察）。"
             "门槛是 3 次不同日子的观察；松一点，模型一句「TA 就是这样」就能固化一条偏见。"
             ""
             "**三条硬边界**："
             "① 印象按**观察者**分目录，**没有 shared**——B 不该看到 A 对自己的评价；"
             "② 调解形态的 allowed_scopes 里没有私密层 → **一条印象都取不到**；"
             "③ 模型归纳的印象**只能当线索**（用户明说的偏好才进 L1 事实、可直接驱动行为）。"
             "工具输出里印象显式标成 [印象·软判断·置信0.72]，不让模型把它当事实用。"
             "终端新增 /impressions（查看 / 查看证据 / deny 否认）。"
             ""
             "**实测发现：模型给的印象主题词不稳定**——"
             "同一件事的三种说法，模型给出三个不同的主题词"
             "（回避谈工作 / 回避谈项目进展 / 回避工作话题）。"
             "主题词一散，印象就碎成一堆、每条都只有一次观察，"
             "永远攒不够门槛——**整个印象层等于没做**。"
             "靠提示词求模型用同一个词是不够的（实测就是不稳定），"
             "所以归并必须发生在**代码**里：找不到同名的就按语义找，"
             "余弦 ≥ 0.68 认作同一条。阈值是量出来的"
             "（同模式 0.756–0.791，不同模式 0.480–0.525），偏严——"
             "错并成一条等于制造假模式，拆成几条只是这层白做。"
             "另外两条附带设计：没有嵌入器就不归并（宁可碎不要错并）；"
             "已被用户否认的印象也在归并候选里（否则换个主题词就能绕过去）。"
             ""
             "**P0 故障：记忆检索工具一直是坏的。**"
             "v4.7 结束时它每次调用都返回「检索失败：TypeError: FileStorage.search() got an "
             "unexpected keyword argument 'floor'」——"
             "**AI 一直没能通过语义检索找到记忆**。"
             "为什么四道防线全部没拦住：单测测的是 Retriever（故障在存储层）；"
             "语法与导入全正常；工具层评测只看**工具被调用了没有**、不看**结果对不对**；"
             "召回评测直接调 Retriever、绕开了这条路径。"
             "它看起来正常是因为：工具层吞掉异常，模型自动改用 list_shared 把共享层整层倾倒出来，"
             "于是照样答对、评测照样通过。"
             "**功能降级了，但没有任何一层指标会报警。**"
             ""
             "**修法**：编排层拿真正的检索器；存储层的 search() 与检索器同签名；"
             "加回归测试——断言工具返回的是**记忆内容**，不是「检索失败」。"
             ""
             "**由此写进项目的规矩**："
             "凡是「工具被调用了」就算通过的指标，都不算指标；"
             "评测必须断言**返回内容**而不是调用行为；"
             "凡是「异常被吞掉」的地方，必须配一条「内容非空」的断言。"
             ""
             "**实测（联网真实模型）**："
             "单元测试 299 → 334 全过；"
             "终端端到端 31/31；"
             "记忆三层评测——召回 hit@1 96% / hit@3 100% / MRR 0.98（与基线一致）；"
             "**工具层 92% → 96%**（漏查 0 → 1、乱查 2 → 0）；"
             "**回答层「用上记忆」87.5% → 100%**，负样本幻觉 0%。"
             "回答层的提升有机制性解释：修好之前模型压根没在做语义检索"
             "（工具每次返回 TypeError），修好之后才真的走那条路。"
             "（工具层那个 92% → 96% 的差异后来被证明落在噪声里，见 v4.9。）"
             ""
             "**印象层的端到端实测**：预置两条不同日期的历史观察 + 本轮对话，"
             "模型归纳出印象「她似乎不太愿意谈工作上的事，被问到时倾向于先说没事、再岔开话题」，"
             "证据 3 条跨 3 个日期 -> 状态 active、置信 0.949；"
             "第二轮模型**主动调用** list_impressions，并在回复里用上了这条印象。",
             "发起人",
             "印象是「AI 对人的刻板印象会改变」这句话的机制化实现；"
             "而那个 P0 故障说明——**指标必须断言结果，不能断言动作**。"],

            ["v4.7", "2026-11-19",
             "新增第 14 章「记忆系统分层存储方案」，并实现其中的阶段 0。"
             ""
             "**起因是一次实测**：同一条内容隔 10 天说了 3 次，召回 3 条、score 完全相同、"
             "**没有日期没有次数**——模型拿到的是三行一模一样的话，"
             "既说不出「你上周也说过」，也看不出「周一累 → 周五好了」的变化。"
             ""
             "**关键判断**：信息一直在 MD 里（front-matter 有 created/updated，文件名有日期），"
             "是**读的时候没读出来**。所以这不是「MD 还是向量」的选择题，是**读接口丢字段**。"
             ""
             "**方案**：四层存储（事实 / 印象 / 情景 / 原始）、搜索优先级定死、层内用标签路由、"
             "时间分四种、印象用版本+证据+衰减实现「会改变」。"
             ""
             "**已实现（阶段 0）**："
             "① **重复折叠**：同一层里 content_hash 相同 → 不新建文件，加一次提及。"
             "3 次提及变成 1 个文件 + mentions=3 + 三个日期。折叠做在 MD 层，不做在向量层。"
             "② **检索带元数据**：召回结果带日期、次数、提及时间列表。工具输出从"
             "[仅自己可见] 正文 变成  [仅自己可见 · 2026-03-01 · 提过3次] 正文。"
             "③ **时间邻居展开**：命中点前后几天的条目一起给模型（标「邻近」），让模型看得出**变化**。"
             ""
             "**过程中修掉三个坑**（都不报错，只是悄悄变差）："
             "① 折叠把 fact_type 冻住——同一条内容先以事件写下、后以约定再写时，沿用了先写的那个；"
             "type_prior 权重 0.15，类型从约定掉到事件，分数凭空少一截。"
             "**召回 hit@1 从 96.5% 掉到 87.7%**。修法：折叠时合并类型，取优先级高的。"
             "② top-k 选择不确定——np.argpartition 只做分区不做排序，同分条目次序是任意的，"
             "同一个查询每次召回顺序可能不同。修法：改用 lexsort，主键 -sims、次键全局序号。"
             "③ 工具集被改坏（自己引入的）——改工具输出格式时，把一个模块级函数插到了"
             "memory_tools() 函数中间，导致它没有 return 语句、返回 None，agent 只拿到 submit 一个工具，"
             "**模型一次都不去查记忆**，工具层判定准确率从 100% 掉到 48%（漏查 13）。"
             "它同时满足「语法对、单测绿、导入正常」，所有静态检查都放行了——"
             "所以加了结构不变量测试（工具集必须有两个、必须是列表）。"
             ""
             "**④ 记忆提取独立成一次调用（并行）**——实测发现合并调用在带上下文时"
             "提取漏检率约 1/3，而且最糟的情况是模型在回复里说「我先按你说的记下了」、"
             "结构化字段却是空的——**用户以为记住了，其实没记住**，比干脆没记更糟。"
             "改成两个调用并发发出（生成回复 + 提取记忆）：提取只需要用户说了什么、"
             "不需要 AI 的回复，所以墙钟 = max(A, B) 不变；实测提取漏检率降到 0。"
             "合并分工：content/type 以提取器为准，promote/relay_text 仍以合并调用为准"
             "（隐私决策宁可保守），提取器不可用时退回合并调用自己的判断。"
             "**这修正了 4.4.9 里「合并调用优于 supervisor」的结论**——那个结论的前提是"
             "「两件事都做得好」；前提变了，结论就得跟着变。"
             "连带给 Budget 加了锁（它是读-改-写文件的，并发会丢计数）。"
             ""
             "**修完后的实测**：召回层与基线完全一致（hit@1 96.5% / hit@3 100% / MRR 0.982）；"
             "终端端到端 31/31；记忆提取漏检率从 1/3 降到 0（终端连跑 3 次全部提取成功）。"
             ""
             "**未做**：L2 印象层、L3 情景层、分级下钻检索策略、本地小模型打标签与摘要"
             "——方案已在第 14 章写清，属阶段 1–5。",
             "发起人",
             "记忆是这个产品最核心的资产。"
             "「AI 记得你说过什么、而且知道你说这话时是什么心情」才是陪伴与客服的分界线。"],
            ["v4.6", "2026-11-19",
             "补上会话与对话历史——终端里 AI 现在记得上一轮说了什么。\n"
             "**为什么必须补**：实测发现一个接线漏了的地方。"
             "终端的 chat 调用**从不传 history**（API 层支持 chat(..., history=...)，"
             "但终端没接），于是 AI 在终端里**看不见上一轮说了什么**。"
             "实测：先说「我最喜欢的颜色是蓝色」，再问「我最喜欢什么颜色？」，"
             "AI 回「我这边查不到记录，记忆检索现在也出故障了」；"
             "同一个问题只要把 history 传进去，AI 直接答「蓝色」。\n"
             "对一个「陪伴对话」产品来说，AI 记不住上一轮是不能接受的。\n"
             "**新增**：\n"
             "① src/tc/session_log.py——会话内的对话历史。"
             "**与记忆层严格分开**：对话历史是这一路说过的话（只在本会话内）；"
             "记忆层是值得长期记住的事（跨会话，门禁裁决）。"
             "如果对话历史也进记忆层，记忆层会积累一堆「他说他今天很累」这种转述，"
             "越滚越脏，还会稀释真正重要的记忆。\n"
             "② 四条约束：按 mode 分开（私密倾诉不会漏进普通对话的上下文，"
             "判断依据是那一轮的形态而不是消息内容）、只在本地、追加写（崩了最多丢最后一行，"
             "残行会被跳过）、当前会话跨进程保留。\n"
             "③ 四个新命令：/history [n]、/sessions、/new [名字]、/resume <会话id>。"
             "加上已有的 /persona，终端的会话与性格操作就齐了。\n"
             "④ 插件层同步暴露：chair.current_session / new_session / list_sessions /"
             "resume_session / history，以及 chair.log。宿主项目可以直接用，"
             "也可以自己管历史、自己传给 chat(history=...)。\n"
             "**实测（真实终端）**：\n"
             "  先说「我最喜欢的颜色是蓝色」再问「我最喜欢什么颜色？」"
             "  -> AI 答「蓝色呀，你刚说的。是不是天空那种蓝，还是更深一点的蓝？」"
             "  /new 切到新会话 -> AI 不知道颜色的事（会话是干净的）"
             "  /resume default 切回旧会话 -> 再问一次，AI 答「蓝色。」"
             "**上下文窗口目前喂最近 6 轮**；更多轮或滚动摘要压缩是第 13 章 P4 的事。",
             "发起人",
             "这是一条产品底线：陪伴型 AI 连上一轮说了什么都接不上，"
             "后面所有能力都无从谈起。"],
            ["v4.5", "2026-11-19",
             "下线毒舌与腹黑两种性格，4.13 改版；第 13 章的流式冲突随之解除。\n"
             "**为什么下线**：不是它们做不好，是三个成本叠在一起——"
             "① 出口审稿与流式输出互斥（审稿没过不能发，流式发出撤不回）；"
             "② 闸门误杀率不低（第一版 6 条拦 4 条，多为「前半句有刺后半句在接住」）；"
             "③ 改成「审稿 + 就地改写」后误杀降到 1/6，但改写后不复审，仍有不确定性。\n"
             "**下线之后的收益很直接**：内置四种性格全部不需要出口审稿，"
             "所以**所有性格都能真流式**，主路径少一个环节、少一次模型调用、"
             "少一个必须复审的不确定性。\n"
             "**机制保留**：Personality.sharp / _guard_sharp / review_and_fix_reply 都在，"
             "有 8 个用例守着，是「有测试的扩展点」而不是死代码；"
             "内置预设一律不启用它（sharp=False），已下线的 key 映射回默认"
             "（是撤回不是改名）。\n"
             "**顺带修掉两个 bug**："
             "① 散文路径（约 7% 的轮次）用了 strip_think 却漏了 import——"
             "评测一跑就 NameError。已补 import 并加三条散文路径的回归用例"
             "（这类问题藏在没人走过的路径上，只有真实负载能逼出来）；"
             "② 「追问率」指标只看结尾有没有问号，把「冷酷」算成 0——"
             "而中文的追问常写成陈述句。补上疑问词识别后重算为 0.50。"
             "**指标和评测工具一样，也可能骗人。**\n"
             "**实测**：客观特征全部按预设拉开（冷酷 8.3 字 / 元气活泼 35.3 字，"
             "只有元气带 emoji）；盲测判别 3 对全部 4/4（100%）；"
             "崩溃场景 9/9 全部接住，闸门介入 0 次。\n"
             "**第 13 章同步更新**：断点恢复明确「public 分片存**完整对话历史**"
             "（恢复出来的会话必须接得上），私密倾诉那部分按 mode 进 private 分片"
             "（判断依据是那一轮的 mode，不是消息内容）；"
             "流式与出口审稿的冲突标注为已解除，并保留解法与代价的记录。",
             "发起人",
             "少两个性格是有代价的——但换来了主路径的简化，"
             "以及一个不再需要反复解释的架构。"],
            ["v4.4", "2026-11-19",
             "新增第 13 章「Agent 运行时升级方案」，把六项 agent 运行时能力写清楚。\n"
             "**触发变更的是一句话**：断点恢复 + 多 agent + MCP 这三项一起要，"
             "自研等于重写 LangGraph 的核心。v4.2 的「不引入框架」结论因此反转——"
             "**触发条件已经满足，结论就该跟着变**，而不是抱着旧结论不放。\n"
             "**框架决策**：分层采纳 LangGraph，**只进编排层**。"
             "记忆层、隐私闸门、门控、审计、结构化输出通道全部继续自研——"
             "框架不解决「可证明的隔离」，而且它的间接层恰好挡在证据和实现之间。"
             "不 fork（理由同 4.3.4.3），不用 langchain 的 create_react_agent"
             "（工具边界必须由代码划死）。依赖走 optional extras，"
             "核心包仍然只有 numpy 一个依赖。\n"
             "**六项能力各自做到什么程度**（每项都有可测的验收标准，"
             "不是「支持了就算」）：\n"
             "① 断点恢复：从最后一个节点继续且**不重复任何副作用**；"
             "checkpoint 按 scope 分片，**私密只存引用不存正文**——"
             "恢复路径和正常路径读记忆的方式完全一样，所以恢复不可能绕过隔离。\n"
             "② 上下文压缩：预算制 + 三级压缩；永不压的是系统提示、"
             "当前输入、待确认记忆；压缩不产生记忆。\n"
             "③ 流式输出：首 token < 2s；**边流边剥思维链**（标签可能跨 chunk）。\n"
             "④ 并行工具调用：墙钟 ≈ max 而非 sum；按调用序回填；"
             "scope 检查提到 wrapper 最外层（并发下最容易漏的就是这个）。\n"
             "⑤ 多 agent：做并行专家与流水线，**不做自主协商**"
             "（每轮背后站着真实的人，延迟 ×N 不可接受）；"
             "保留「合并调用」而不是显式 supervisor——它少一次往返。\n"
             "⑥ MCP：**只读不写**；返回值走同一套 scope 过滤；"
             "注入私密层的轮次禁用远端 MCP 工具。\n"
             "**三处绕不开的冲突**也一并写明：流式 vs 出口审稿（选默认路径真流式、"
             "闸门路径整段）、断点恢复 vs 私密不落盘（分片）、"
             "并行 vs scope 检查（提到最外层）。\n"
             "**落地顺序**：P0 先把现有编排显式成图且**零行为变化**，"
             "之后 P1–P6 逐项加。",
             "发起人",
             "这六项是产品定位带来的硬需求，不是技术追新；"
             "但正因为是硬需求，更要把取舍写死——"
             "比如「流式 + 出口审稿」不能同时全有，必须明确选一边。"],
            ["v4.3", "2026-11-19",
             "把性格预设换成用户指定的那一套，并补上了它缺的两块护栏。\n"
             "**预设改版**：default + 冷酷 / 腹黑 / 温柔体贴 / 犀利毒舌 / 元气活泼。"
             "旧的 8 种保留为别名映射（warm→gentle 等），升级无感；"
             "认不出的 key 仍然直接报错，不静默退回默认。\n"
             "**新增一：边界（guard）。**每个性格带一段「不能越过的线」，"
             "进系统提示。毒舌与腹黑额外多走一道**审稿闸门**"
             "（orchestrator._guard_sharp）：模型独立审稿一次，"
             "按性格的边界逐条查，处置分三档——没问题放行 /"
             "能改写就就地改写（保留语气）/ 改不了就换成固定收手话。\n"
             "**为什么要有闸门**：毒舌和腹黑的风险量级和别的性格不一样——"
             "嘲讽用户、评判伴侣、在对方快撑不住时还开玩笑，"
             "这三条踩的是产品红线（K1 站队感知 / 不损害真实人际关系），"
             "不是风格偏好。光靠提示词兜不住，模型会不听。\n"
             "**实测**：闸门第一版只有「拦」没有「改」，"
             "6 条普通回复拦下 4 条——其中大部分是误杀"
             "（前半句有点刺、后半句在接住用户）。整条丢弃等于性格消失。"
             "改成「审稿 + 就地改写」后降到 1/6，且那 1/6 保留了语气。"
             "**安全机制做得太粗，会把功能一起关掉。**\n"
             "**新增二：E33.1。**做这轮评测时撞出一个产品级 bug——"
             "约 7% 的陪伴回复变成「我这边暂时有点卡」。"
             "查下去是**推理模型的思维链吃光了 max_tokens**，"
             "输出被截断在思维链里（finish_reason=length），"
             "既没有工具调用也没有正文——而它**看起来像正常返回**。"
             "上一版把修法只做在结构化输出通道上，陪伴对话走 agent 循环，"
             "绕过了通道层，等于修了体检科没修主 ICU。"
             "现在补上：截断时**加倍预算把这一轮重来一次**（有界、有天花板），"
             "并加了三条回归测试。\n"
             "**顺带修掉**：模型走散文路径时（约 7% 的轮次）"
             "思维链混进正文发给了用户（实测元气活泼 6 条里 2 条中招）；"
             "闭合标签的写法不统一（带 mm: 前缀、夹零宽字符），正则漏掉了。\n"
             "**实测结果**：差别大的 5 对性格全部 4/4 可分辨（100%），"
             "差别小的相邻配对平均 92%（最难的一对 75%）；"
             "锋芒闸门在 6 个崩溃场景里 6/6 接住。",
             "发起人",
             "性格是这个产品最直接的体感变量，"
             "而「开关是不是真的生效」、「带刺的时候会不会越线」"
             "都必须能被证明，不能靠感觉。"],
            ["v4.2", "2026-11-18",
             "新增 4.13「性格定制」，把「AI 换个语气」做成了可验证的功能。\n"
             "**为什么做**：性格是这个产品最直观的「手感」变量，"
             "但一个只改措辞的开关是假的——「温软」和「温软·直」只差用词的话，"
             "回复出来几乎一样，用户会直接把这功能关掉。\n"
             "**做法**：每个性格带**四个维度**——措辞（进系统提示）、"
             "回复句数上限（进 submit 的 schema）、能否追问 / 用不用 emoji（进系统提示）、"
             "主动消息活跃度（进门控的分量计算）。内置 8 种预设，"
             "终端 /persona 一条命令切换，按用户存进状态文件。\n"
             "**怎么验证的**：新增 `tools/personality_bench.py`，三层证据——"
             "① 客观特征（平均句数 / 追问率 / 字数 / emoji，不需要模型、可复算）；"
             "② 符合度（模型给每条回复打 0–10 分）；"
             "③ 盲测判别（裁判看两组被打乱的回复，判断哪组像哪个人格，"
             "每对跑 4 种排列抵消位置偏差，随机猜 = 50%）。\n"
             "**实测**：差别大的 6 对性格全部 4/4 可分辨（100%）；"
             "差别小的相邻变体平均 83%（最难的一对「克制 vs 克制·暖」2/4，"
             "等于随机——它俩只差「结尾有没有温度」，属预期结果）。\n"
             "**过程中修掉的三个问题**："
             "① 盲测第一轮把判别率算成 0%——裁判没调 submit 工具、直接写了一个字母，"
             "而引擎的文本兜底只认 `pick=B` 这种 kv 格式，判对了却被记成失败。"
             "取值加了三层兜底后才正常。**评测工具本身出错时结论一定是错的。**"
             "② 「俏皮」平均写到 2.5 句（上限 2）——措辞里说「一两句话」"
             "和上限不一致，模型取了中间值。"
             "改成「最多两句」后回落到 1.33 句。"
             "③ 「克制·暖」的措辞说「一到两句」但上限是 1 句，"
             "6 条里有 1 条写成了 2 句——已统一措辞，并加了一条单元测试："
             "上限 ≤ 2 的性格，措辞里不得出现「三句」。\n"
             "**未做**：自定义性格的界面（只提供代码/API 扩展）、"
             "跨供应商裁判复核、代码级的句数硬截断（截断会切出半句话）。",
             "发起人",
             "性格是这个产品最直接的体感变量，"
             "而「开关是不是真的生效」必须能被证明，不能靠感觉。"],
            ["v4.1", "2026-11-18",
             "把范围收到「AI 的问答 + 记忆」，并测出了一个**产品级失败模式**："
             "**问一个记忆里没有答案的问题，AI 会从记忆堆里挑一条不相干的来回答。**\n"
             "**怎么测出来的**：新增 `tools/memory_bench.py`（记忆 agent 的三层评测）"
             "与 `bench/memory_set.toml`（57 组召回 / 25 组工具 / 12 组回答），"
             "并把「回答」层做成**一半负样本**——"
             "问题的主题在整条干扰池里都不存在，看它会不会编。\n"
             "**实测**：负样本幻觉率 100%（4/4）。"
             "「她的生日是哪天？」（记忆里只有「她怕猫」）"
             "->「我们记着的是下周三是她的生日」。\n"
             "**根因**：检索没有「不相关」这个返回值。"
             "过滤线 0.35，而噪声记忆的相似度中位 0.467、最高 0.514——"
             "噪声全都过了线，模型看到一串「都挺相关」的记忆，"
             "于是问什么它都能抓一条来回答。\n"
             "**修法**：① 加一条**强相关线**（0.52，量出来的分界点），"
             "只给 agent 的检索工具用——对外的 memory.search() 保持宽松；"
             "② 工具没找到时说「没有找到与「X」足够相关的记忆」，"
             "让模型知道这是「真的没有」；③ 提示词补一句"
             "「工具说没找到就说没记录，不要挑相近的来回答」；"
             "④ `list_shared` 之前不看问题、直接返回最近 20 条，"
             "现在加了可选的 query。\n"
             "**取舍**：强相关线让召回从 100% 掉到 82%，"
             "换来负样本幻觉 100% -> 0%。"
             "**宁可漏、不可编**——「我不知道」远好于「编一个」，"
             "编出来的答案会破坏用户对整套记忆的信任。"
             "丢的那部分主要是宽问题，而 agent 本来就会发多次检索词。\n"
             "**修完之后**：召回 96%/100%/0.98（31 条干扰下）、"
             "工具 100%（漏查 0 乱查 0）、"
             "回答用上记忆 88% / **负样本幻觉 0%**。\n"
             "顺带修了评测自身的两个设计错误："
             "负样本的答案就藏在干扰池里（那其实是正确答案）、"
             "以及裁判只看到了本组记忆没看到干扰池（把正确回答判成了幻觉）。",
             "发起人",
             "「AI 答得不好」可能出在召回、工具、生成任何一层。"
             "不把记忆单独测出来，就永远不知道该修哪一层；"
             "而这一测，就测出了一个比漏召回危险得多的问题。"],

            ["v4.0", "2026-11-16",

             "**产品定位修订**——从「双向调解为主」改成「单方倾诉为主 + "

             "AI 隐蔽地推对方一把」。大定位仍是情侣软件，去掉的是「双向聊天功能」。\n"

             "**修订理由**：微信、QQ 已经占据了社交的时间，"

             "愿意在一个专门的软件里跟对方聊天的情侣是少数；"

             "而**一个人对 AI 倾诉**的成本几乎为零。"

             "一个专门的情侣聊天软件，本质上是在跟微信 QQ 抢它没有优势的那件事。\n"

             "**改了什么**：① 一句话定位改为「放一把椅子，你可以对着它说那些不好意思"

             "直接说的话，它会记着，并在合适的时候用对方能接住的方式替你们的关系推一把」；"

             "② 3.2 核心场景表重排，「倾诉」与「被推一把」升为主场景，"

             "调解降为次要路径；③ **新增转达机制**（4.9.6）："

             "用户明确说「帮我跟 TA 说一声」-> 改写 -> 独立审稿 -> 记账 -> "

             "走主动消息通道送达对方；"

             "④ **promote 语义反转**：原来「这条原话写进共享层」，"

             "现在「原话留在私密层 + 改写版走转达」——"

             "用户要的是诉求被听见，不是原话被看见；"

             "⑤ 私密承诺拆成三层（K2 口径分层）：原话层 / 改写层 / 来源层；"

             "⑥ 第 7 章加两条验收指标，第 8 章加「转达的操纵风险」；"

             "⑦ 插件层新增 `chair.carry` 能力（request / list / withdraw）与"

             "`/carry` 终端命令。\n"

             "**实测暴露并修掉的三个真问题**："

             "① 转达的正文被主动消息的审稿改写成「你之前发过一句……」"

             "——转达有自己的审稿标准，不该套用「共同记忆提醒」那一套；"

             "② n-gram 阈值（0.5）误杀了合法的转达"

             "（保留「下周三」「那家新开的餐厅」是必要事实），"

             "改成 0.85 并把「照抄情绪 vs 保留事实」交给语义审稿；"

             "③ 依据行把「这是转来的」摆在明面上，隐蔽失效——"

             "转达消息改为不带出处标注，透明性由账本保证。\n"

             "单元测试由 194 增至 208。",

             "发起人",

             "产品要做的不是「让两个人来聊天」——那件事微信已经做得足够好，"

             "而且我们赢不了。要做的是「让说不出口的话被听见」，"

             "而这件事只有第三方能做。"],



            ["v3.5", "2026-11-13",







             "新增「@ 唤起」：把**主动唤起 AI 的方式**定为 @ 它的名字。\n"







             "**为什么**：这个产品是要被嵌进别人的项目里的，"







             "而宿主项目多半是群聊——里面已经有人说话，AI 只是**在场**的一个角色。"







             "如果 AI 对每条消息都回应，它会接走用户说给伴侣的话，"







             "那是比站队感知更基础的一种冒犯。"







             "所以要有一个明确的「被唤起 / 在场」之分。\n"







             "**实现要点**：① 判定在**代码**里做（`MentionSpec`），"







             "不交给模型——「模型看到了但忍住不说」不可靠，"







             "「模型没看到但说了」更糟；"







             "② 名字可配置，主名 + 别名（如「第三把椅子」/「小椅」）；"







             "③ 判定规则三条：名字前后不能是词字符（否则邮箱与「@第三把椅子们」会误命中）、"







             "只认完整名字、名字内部允许空格；"







             "中文的词字符要单独判 CJK 码位（`isalnum()` 对「椅」是 False）；"







             "④ `observe()` 在没被 @ 到时返回 None（不插话），"







             "`chat()` 无条件回应但自动剥掉称呼；"







             "⑤ 唤起后支持三条指令：记一下 / 忘一下 / 翻译，"







             "其中「记一下」仍要过写入门禁（实测：约定进共享层、情绪进私密层）。\n"







             "**同时修了两处被这轮实测抓出来的问题**："



             "① 情绪判定提示词里「宁可判 neutral 也不要误判 withdrawn」"



             "这处单边偏置，让模型把**明确**的退出语也判成 neutral——"



             "实测「算了，不说了」连跑 3 次有 2 次判错，"



             "而且模型自己写的回复又在收尾（状态与回复自相矛盾）。"



             "现在把「用户明说了要停」与「你拿不准」分开写，"



             "并把两边的代价都写出来（误判 withdrawn -> AI 突然不回应；"



             "误判 neutral -> AI 在用户想停时继续追问）；"



             "② 调解降级时显示的是**第一次**审稿的结论，"



             "但决定降级的是**复审**——排查时被带偏，改成显示复审结论。\n"



             "单元测试由 171 增至 194（新增 @ 唤起 20 条 + 提示词偏置守卫 3 条）。",







             "发起人",







             "「被唤起才回应」不是交互偏好，是产品定位的必然结果——"







             "第三把椅子是有人请才坐下的，不是随时插话的第三者。"],







            ["v3.4", "2026-11-13",







             "修订 4.9 主动消息的规格，核心是**取消「思念值」**。\n"







             "**为什么改**：旧版的 missing_value（思念值）每分钟无条件 +0.5，"







             "语义是「你不理我，我就想你」。这与本产品三条硬约束直接冲突——"







             "① 站队感知：AI「想」A 就偏向 A（K1 停止条件）；"







             "② 不诱导情感依赖（非目标）：「我等你好久了」和社交 App 的 DAU 推送同构；"







             "③ 3.5 已经写死「被惦记 = 有具体的事在惦记你」，不等于「它想我」。"







             "更严重的是频率与 3.5 的承诺对不上：门槛 30、每分钟 +0.5 意味着"







             "**60 分钟过线**，而 3.5 承诺的是「每周 1–2 次」。\n"







             "**改成什么**：① 分量改名 pending_weight（待说出的分量），"







             "**由候选的紧迫度推导**（约定 ≤3 天=100、≤7 天=60、≤30 天=35、更远=20），"







             "**沉默不产生任何分量**——没有未发的共同记忆就永远闭嘴；"







             "② 真正的上限改成**频率**：每天 2 条、每周 2 条，加上「刚聊过 30 分钟不主动」；"







             "③ 4.9.5 新增「生成之后一次独立审稿」：查「把 AI 写进关系里」"







             "（「我们说好的」「咱还去不」「我来订」）与施压，"







             "审稿员一次给出结论+改写，有改写则复审，仍不过才降级成"







             "「你们约好的：……」纯客观模板；"







             "④ 触发依据改为**代码拼**（4.1.1 本来就把它归给代码）——"







             "模型写的依据会带「想起我们说好的……」，那又把它写进关系里了。\n"







             "**实测**：4 组草稿里 3 组被审稿抓到「把 AI 写成当事人」，"







             "改写后 4/4 都产出可用消息、0 条降级。"







             "顺带修了三处：主动消息的调度线程本就没接，这次把 4.9.2 的流程"







             "真正实现成 plan()；场景实测改为跑在临时目录并播种确定数据"







             "（以前每次都往真实 memories/ 里追加，越跑越多）；"







             "Windows 的 strftime 不支持「%-m」，会抛 Invalid format string。\n"







             "单元测试由 155 增至 171；场景实测 32/32。",







             "发起人",







             "AI 没有想念，也没有等待。"







             "把「它想你」写进规格，就等于把产品的定位改成了一个拟人化的第三者，"







             "而那正是这个产品最核心的失败模式（站队感知）。"],







            ["v3.3", "2026-11-13",







             "新增第 12 章「插件化：把能力交付给别人的项目」，"







             "并据实测修订三处工程细节。\n"







             "**第 12 章回答三个问题**：① 交付形态——一套能力要以什么形状交付，"







             "才能塞进完全陌生的宿主项目；② 边界继承——嵌进去之后，"







             "私密层不外泄、翻译有硬门、审稿独立这四条红线还在不在；"







             "③ 侵入性——宿主要改多少代码（结论：零行）。"







             "给出八条设计约束（每条对应一个真实的嵌入事故，全部有单元测试守着）、"







             "公开契约、可插拔存储与端点、同步/异步双 API、"







             "以及「这一章没解决什么」的明确清单。\n"







             "**三处工程修订**：① 调解状态机补上 `COLLECTED → TRANSLATED` "







             "这一步——原本缺失，`handoff()` 直接抛异常，"







             "**翻译正文在终端里一次都没显示过**（由新增的终端端到端实测抓出）；"







             "② 混合检索的关键词项改为「查询被记忆覆盖」（原来方向相反，"







             "长记忆里命中两个字会被摊薄成 0.18），"







             "过滤规则改为「两个证据通道里有一个够强就保留」——"







             "原来门槛作用在总分上，先验最多只贡献 0.15，"







             "导致「关键词完全命中 + 向量是噪声」永远过不了门槛，"







             "关键词这条路等于废了；③ 记忆层新增统一条目视图，"







             "存储由「目录」抽象为协议。\n"







             "**第二轮（同一版内）：把终端改成插件的客户端。** "







             "原来终端与插件是两条并行的装配路径——终端直接摸 "







             "`app.orchestrator` / `app.store` / `app.sessions`，"







             "能力实现了两遍。现改为：`tc/app.py` 只做「读 config.toml + 建目录 + "







             "装预算 + 探测本地」，装配全部交给 `tc.plugin.ThirdChair`；"







             "`tc/cli.py` 只调用插件公开的九个能力入口，不碰引擎。"







             "于是「终端跑通了」等于「插件跑通了」。"







             "并加三条扫源码的守卫用例把这件事钉死。\n"







             "这一轮又抓到三处真问题：① 插件层的主动消息门控拿到了错的配置形状"







             "（传的是数值参数，门控要的是带 `.proactive` 的对象），"







             "表现为 `/quiet` 抛异常、`/f1` 失败而 `/f3` 正常"







             "——只有真去读数值时才炸；② 调解短码大小写敏感，"







             "在大小写敏感的文件系统上直接用大写短码会找不到会话文件"







             "（Windows 上碰巧能work）；③ 内存版状态存储的 `load()` 返回活对象，"







             "与文件版语义不一致，宿主「load 出来改一改再 save」的写法在内存版上等于直接改库。\n"







             "新增资产：`src/tc/plugin/`（对外公开契约）、"







             "`docs/plugin-api.md`（契约文档）、`examples/embed_example.py`（可运行示例）、"







             "`tools/terminal_test.py`（终端端到端实测，27 项）。"







             "单元测试由 107 增至 155。",







             "发起人",







             "终端是实现顺序，不是产品边界；"







             "而「能不能被别的项目用上」这件事，"







             "一旦等到产品做完再补，代价是把所有东西重写一遍。"],







            ["v1.0", "2026-11-06", "初版。基于原始立项稿补充停止条件可判定化、附录 A 技术规格、"







             "测量方案、对外文件、应急预案与待确认清单。", "发起人", "—"],







            ["v1.1", "2026-11-06", "重心调整为落地与技术方案：删除测试人群与对外合规文件相关内容；"







             "第 4 章重写为系统架构、进程模型、依赖锁定与四个模块的实现规格；"







             "实施计划下沉到 30 个任务与 4 个里程碑的完成定义；"







             "新增性能与资源预算、落地分档、接口契约、数据格式、自测剧本、排障手册与测试用例清单；"







             "语音降级为可选支线；时间线改为 10 周、终止决策在 W9。", "发起人",







             "现阶段最不确定的不是能不能招到人，而是系统能否稳定跑通、隔离能否被证明"],







            ["v1.2", "2026-11-06",







             "按评审意见调整三处：① 语音从「可选支线」整体移出本阶段范围，列入 9.2 后续拓展方向；"







             "② 新增 4.3.4 框架选型，明确不引入也不 fork LangChain / LlamaIndex，"







             "改为按其协议形状自研 Retriever / Document / Pipeline / Span（附录 A.7）；"







             "③ 新增 4.2.4 部署拓扑与同步对象边界，明确跨设备只同步共享层条目、"







             "调解会话陈述与删除标记，私密层永不离开本机，T1 局域网档安排在 L1。"







             "附录 F 增至 11 条，其中语音、跨设备、框架选型三条标记为已决定。",







             "发起人",







             "语音不服务于任何核心假设；隔离的可证明性优先于开发便利性；"







             "跨设备是独立的问题域，宜顺序推进"],







            ["v1.3", "2026-11-06",







             "补齐跨机场景的中间层设计：新增 4.2.5「中间层选型：需要的是会合点，"







             "不是中间件栈」——明确真相源不变（本地 MD 权威、中枢是可丢弃的加密邮箱）、"







             "中枢只需提供六个原语、存储选 SQLite 而非 Redis / MySQL、"







             "同步与收敛机制、端到端加密的真正理由是「删除承诺」而非保密、"







             "以及元数据泄露的缓解。同步补 3.3 硬承诺、6.2 隔离验收、"







             "9.1 分档与附录 A.8 中枢 API 契约。",







             "发起人",







             "跨机必然需要一个会合点，但会合点不等于数据库；"







             "选型标准是「能否干净删除」而非性能"],







            ["v1.4", "2026-11-06",







             "新增 4.2.6「中间层要不要：四方案对比与决策」。把「加不加中间层」"







             "拆成两个独立问题（要不要跨机 / 跨机要不要中枢），"







             "逐维度对比四个方案（A 同机无中间件、B 私网直连、C 极简中枢、D 重中间件栈），"







             "给出分阶段决策：本阶段选 A、产品化阶段选 C、明确否 D、"







             "B 仅作过渡演示。并写明选 A 的真实代价与启动中枢的三条触发条件；"







             "同步补 4.5.2 条目 id 与作者字段、T1.4 验收项（为 L1 中枢预留数据模型）。",







             "发起人",







             "现在要证明的是机制而不是异地可用；"







             "将来要做中间件，但只要能干净删掉的单文件"],







            ["v2.0", "2026-11-09",







             "定位修正 + 两项架构决策。① 定位修正：这是要做成真实产品，"







             "终端只是当前阶段的实现方式而非产品边界——1.4、1.5、2.3、第 9 章的措辞已重写，"







             "第 9 章由「落地路径」改为「产品形态路线」。"







             "② 模型层重写（4.4）：改为本地小模型 + 远端大模型分层，"







             "新增 4.4.1 两层职责划分、4.4.2 路由规则与隐私闸门、4.4.3 成本模型与硬上限、"







             "4.4.4 延迟预算与五种加速手段、4.4.6 降级链（调解是唯一不允许降级到本地的场景）、"







             "4.4.8 供应商与模型变更。"







             "③ 新增 4.4.9「要不要多 agent 架构」：结论为不引入自主多 agent，"







             "改用确定性编排 + 模型分层 + 可选 fan-out，并给出三条触发条件。"







             "④ 8.4 由「零 API 费用的前提」重写为「API 成本模型与硬上限」；"







             "8.2 费用表更新；第 7 章新增五条风险；"







             "第 5 章新增 T1.10–T1.12、T2.15–T2.16 六个任务；"







             "附录 A.3、B.1、E、F、G 同步更新。",







             "发起人",







             "产品定位修正；能力、速率、成本、隐私需要用分层同时解决；"







             "自主 agent 与本项目对速率与可审计性的要求不兼容"],







            ["v2.1", "2026-11-09",







             "供应商选型暂缓一周（候选 DeepSeek / MiniMax / GPT），但把它变成"







             "「跑一次就能定」：新增 4.4.9「供应商选型：暂不决定，"







             "但先把评测脚手架搭好」——含三个候选的真实差异维度、"







             "评测脚本与九项指标（前三项为硬门槛）、评测集自建方法、"







             "盲评两两对比法、决策规则，以及本周与下周的工作分工。"







             "同时更正 4.4.3 的成本估算：按实际 token 量实算，"







             "月成本约 0.06 – 0.36 美元，三家差距不到 0.4 美元，"







             "成本不构成选型依据——这同时改变了第 7 章对成本失控风险的判断。"







             "多 agent 章节顺延为 4.4.10；第 5 章新增 T1.13 评测脚手架任务。",







             "发起人",







             "选供应商是配置决策不是架构决策，可以推迟；"







             "但要用数据而不是文档来决定"],







            ["v2.2", "2026-11-09",







             "新增第 5 章「工程问题与实际方案」——26 条施工图册。"







             "每条按「问题 → 方案 → 关键实现 → 验证方式 → 失效兜底」给出，"







             "覆盖五个工程域：记忆与索引（一致性状态机、段落定位、召回打分、"







             "删除原子性）、并发与进程（scope 级锁、写路径时序、崩溃恢复、"







             "输出队列、72 小时泄漏定位）、隔离与信任（泄露路径完整清单含"







             "异常信息 / 调试日志 / 崩溃转储三条新路径、隐私闸门三层、"







             "对称性可计算口径、禁止词假阳性）、模型与推理（失败分类与重试、"







             "行式流式协议、翻译提示词全文与重试链、情绪误判测量、风格一致性）、"







             "跨设备与中枢（同步六种时序、E2E 密码学方案、终止与清除）、"







             "工程化基线（错误分层、可注入时间、日志 Span 规范、配置与实验标记）。"







             "并附方案与任务、用例的双向追溯表。"







             "同时章节号重编：新增第 5 章后，其余各章顺延为第 6 – 11 章。",







             "发起人",







             "工程问题必须有可施工的答案，不能只写原则"],







            ["v2.3", "2026-11-09",







             "补齐 AI 架构与流程。4.1 重写为「AI 系统的总体架构」："







             "4.1.1 分层与组件；4.1.2 决策权归属表——逐条列出每个决策由代码、"







             "用户还是 AI 做出，并给出「代码决定做什么、AI 只决定说什么」这一原则；"







             "4.1.3 一次请求的九步数据流；4.1.4 模型调用全景。"







             "新增 4.12「AI 流程全景」：日常陪伴、私密倾诉、冲突翻译（两端 + 会话协调）、"







             "门控主动消息四条流程的逐步时序，"







             "每步标注组件、所用模型、输入输出、典型耗时与失败处理；"







             "并给出四流程的共同骨架对照表与调用次数、感知延迟汇总——"







             "结论是普通对话仍只有一次本地调用，远端只在调解翻译时被用到。",







             "发起人",







             "架构必须能画成图：谁决定什么、一次请求怎么流"],







            ["v3.2", "2026-11-13",







             "回答「取消思考会不会降质」，并修掉随之暴露的静默失效。"







             "① 新增 4.4.9.11：MiniMax 实测 9 种参数都关不掉思考；"







             "改用固定裁判的交叉评判做对照实验——"







             "生成侧思考多 2.5 倍，草稿问题率差异在噪声内（11/60 vs 5-7/60），"







             "结论是「需要的不是更多思考，是在对的环节思考」。"







             "② 新增 E36「一切静默放行都要能被看见」："







             "本轮三次踩到同一形状的坑——审稿被截断、解析丢字段、评测口径错位，"







             "共同点都是**不报错**。"







             "③ 审稿预算 4000 提到 8000、生成预算 1200 提到 2400："







             "实测 4000 时仍有 5%-20% 的审稿被截断，"







             "而截断是 fail-open 的——草稿未经检查就放行了。"







             "token 上限是天花板不是目标，抬高它不增加平均成本。",







             "发起人",







             "第一轮对照实验得出「M3 干净 4 倍」，"







             "复核发现那 4 组是审稿被截断、压根没审。"







             "**一个被 bug 掩盖的假结论，差点变成选型依据。**"







             "所以任何「我拿不准就放行」的地方，"







             "都必须同时回答「我怎么知道它真的发生了」。"],







            ["v3.1", "2026-11-13",







             "密钥改为加密保管，并补齐评测与实测的四处口径修正。"







             "① 新增 E31「密钥的存储：加密保管库」："







             "密钥不再明文躺在 .env 里，改用 Windows DPAPI 加密"







             "（只有当前用户、同一台机器能解密），"







             "文件权限收紧到当前用户，存进去后自动抹掉 .env 里的明文；"







             "配套工具 tools/set_key.py，轮换密钥只需重跑一次。"







             "② E34「供应商限流」：429 与过载要分开退避，"







             "评测脚本加请求间隔——实测 40+ 次连打会触发限流，"







             "最后 3 组直接挂掉。③ E35「一次翻译要打几次模型」："







             "审稿与改写合并成一次调用，"







             "把最坏情况的四次往返降到三次。"







             "④ 评测口径修正三处：禁止词只算 blocking 级、"







             "判定的是最终呈现的文字而不是模型的第一版、"







             "缓存命中率只统计「生成」那一次（审稿的提示词天然不共享）。"







             "⑤ 附录 I 记两条修订。",







             "发起人",







             "「评测判出局、产品实际行为是好的」这类错位比没有评测更糟——"







             "它会让人去调错方向。这一轮三次修正的都不是模型，"







             "是评测自己。"],







            ["v3.0", "2026-11-13",







             "把 Agent 底座完整重建，并去掉全部词汇表与正则判定。"







             "① 新增 4.4.4.1「判断也交给模型」：语义判断全部由模型做——"







             "退出意图、翻译是否站队、值不值得记，都不再靠词表与正则。"







             "附实测对比：同一句「算了」的三种语境，正则会误判两种，模型判得准。"







             "② 新增 4.4.5.1–4.4.5.3：结构化输出改走 function calling"







             "（实测 MiniMax 忽略 response_format，但工具调用 5/5 类型正确）；"







             "记忆检索改成模型自己决定查什么；质量检查改成独立的模型审稿调用。"







             "③ 新增第 5 章 E32「远端调用的容错」与 E33「推理模型的 token 预算陷阱」："







             "前者记录 api.minimaxi.com 五分之四的 IP 会重置 TLS 握手、"







             "裸调用失败率 50% 的排查与 IP 级故障转移；"







             "后者记录思维链吃掉预算导致「审稿静默失效」的故障模式。"







             "④ 附录 I 记六条实现反过来修订的规格。"







             "⑤ 新增 tools/scenario_test.py：五个产品场景对着真实模型端到端跑，"







             "30 项断言全过；测试由 68 例增至 95 例。",







             "发起人",







             "「禁止用规则引擎」这条要求是对的，但理由比「模型更聪明」更硬："







             "词表的漏判与误判**都不会报错**，只是悄悄地做错事。"







             "而真实故障往往出在更朴素的地方——"







             "这一次就有两例「看起来正常、实际没做」，"







             "都是被 200 响应和空结果掩盖的。"],







            ["v2.9", "2026-11-12",







             "接入真实远端大模型并跑通供应商评测。① 新增 4.4.9.10「第一轮实测结果」："







             "MiniMax 三个变体 × 20 组评测集的对比表，"







             "结论是在线翻译默认档用 M2.7-highspeed（质量全绿、延迟最接近预算），"







             "M3 因尾部延迟失控降为离线档；4.4.4 延迟预算改为按实测值重写。"







             "② 4.4.5 与 5.3.2 E16 补一条硬规格：部分供应商完全忽略 response_format，"







             "行式协议因此从「可选加速手段」升为「必须支持的路径」，"







             "且解析结果必须按 schema 校验类型。"







             "③ 新增评测脚手架 tools/bench_vendor.py 与 bench/（eval_set.toml / "







             "vendors.toml），走产品真实路径出对比表。"







             "④ 附录 I 记三条实现中反过来修订的规格：解析按 schema 清洗、"







             "远端超时不再写死、评测集改用 TOML。"







             "⑤ 附录 F #13 由「待评测」改为「已决定 / 待补三项」。"







             "⑥ 测试由 50 例增至 68 例。",







             "发起人",







             "写「跑一次就能定」不如真的跑一次。"







             "第一次跑就撞出三个真实缺陷，其中「回显提示词导致情绪判定持续误判」"







             "是用户可见的静默故障——这类问题只能靠实测暴露"],







            ["v2.4", "2026-11-09",







             "补齐九处缺口并修正四处过时表述。修正：1.3 项目背景中的「零 API 费用」"







             "（接入远端模型后已不成立）、4.2.6.5「A 不是产品形态」的措辞、"







             "第 10 章中残留的 L0 命名、阅读指引里的旧章号。"







             "新增：E27 CI 流水线与质量门禁、E28 分支与评审节奏、"







             "E29 提示词版本管理与回归基线、E30 记忆格式演进与数据迁移、"







             "E31 数据导出与可携带性、E32 记忆膨胀与容量上限、E33 性能基线的建立方式；"







             "新增 5.7「协作、演化与可携带性」，追溯表顺延为 5.8。"







             "附录同步：编排层接口契约按 4.1 / 4.12 重写；"







             "排障手册补八条远端与工程化条目；用例清单补 U-49 – U-56；"







             "待确认清单增至 18 条。",







             "发起人",







             "工程问题必须有可施工的答案；过时表述比没有表述更危险"],







            ["v2.5", "2026-11-09",







             "补齐产品层，这是前几轮最明显的空白。新增：封面后的「一页纸总览」"







             "（可单独打印分发）；3.5 用户与使用形态（用户画像、每日使用节奏、"







             "以及「只有一方愿意用是常态」这一现实）；3.6 第一次体验（逐帧描述，"







             "含「记忆写入必须有可见回执」与首次主动消息亮相）；"







             "3.7 与现成方案的差别（微信 / 语音 / 情侣空间类 App / 通用 AI 陪伴）；"







             "6.1 第一个能跑通的垂直切片与两周开工顺序（D1–D14）；"







             "8.2 产品级风险（7 条，含只有一方愿意用、三天就腻、被当成告密工具等）；"







             "10.1 组织与协作（补回此前重写中丢失的一章，并显式承认"







             "「无人运营、两端版本不一致」这个组织缺口并给出 L1 的最小解）；"







             "第 11 章评审清单加 5 条产品维度（共 17 条）。"







             "第 2 章重新定位为「产品成立的必要条件与取舍判据」："







             "K1–K3 的正确动作是砍功能继续，只有 K4 是终止。"







             "第 6、8、10 章小节编号相应顺延。",







             "发起人",







             "前三轮补的是技术，但文档仍是研究项目的骨架；"







             "产品能不能做出来，取决于这些没写的东西"],







            ["v2.6", "2026-11-09",







             "把 18 条技术选择落定，并切出评审版。附录 F 由「待确认清单」改为"







             "「技术选择的拍板结果」：18 条中 17 条已拍板并回写到正文相应章节"







             "（5.6 E27、5.7 E29/E31/E32、4.4.9 均加注了指向附录 F 的指针），"







             "仅第 13 条（远端供应商与模型）标记为「待评测」——评测程序已就绪，"







             "下周跑一次对比表与盲评胜率矩阵即可定案。"







             "余下 4 条标注「待填」的都是需要真实数值而非决策的项"







             "（嵌入模型哈希、Ollama 版本号、代码托管位置、提示词评审人），"







             "在 T0.1 落盘时补齐，不阻塞开发。"







             "同时产出《立项书 · 评审版》：封面 + 一页纸总览 + 第 1–3 章 + "







             "第 11 章评审清单 + 附录 F 拍板清单，约 20 页，供 P0 评审会使用；"







             "全文版仍为施工依据。",







             "发起人",







             "已决定的写进正文，待评测的留出方法，"







             "需要数值的留出填写位置——不留模糊地带"],







            ["v2.7", "2026-11-10",







             "修一处内部矛盾并补可导航性与可开工性。① 附录 F 点名由 T0.1 补齐的四个数值"







             "（嵌入模型哈希、Ollama 版本号、代码托管位置、提示词评审人）"







             "此前并不在 T0.1 的验收项里——现补入，承诺落到具体任务上。"







             "② 新增任务 T0.3「开工前检查清单与自检脚本」，"







             "以及 6.1.2 的 12 项开工前检查清单，每项写明验证方法与「缺了会怎样」。"







             "③ 阅读指引新增「按角色的阅读路径与附录索引」，"







             "给出 5 类角色的阅读顺序与页数预估，以及 8 个附录的查阅时机。"







             "④ 术语表补 8 条：隔离、可证明隔离、声明式隔离、本地优先、允许清单、"







             "记忆写入回执、垂直切片、pair_id——其中「隔离」在全文出现数十次，"







             "却没有独立条目。",







             "发起人",







             "承诺必须落在具体任务上；166 页的文档必须能被导航。同轮修了两处渲染缺陷：① 正文里的加粗强调标记原本只在表格单元格里生效，正文与提示框里会直接显示星号（共 7 处），现已统一支持；② 封面的版本号从 v2.0 起就没更新过（头尾页却是对的），现已修正。"],







            ["v2.4", "2026-11-09",







             "搭出可运行的代码骨架，并据实现结果修订规格。"







             "新增：src/tc 全套模块（记忆层、模型层、调解、主动消息、审计、工具、编排、终端）、"







             "50 个单元测试（标准库 unittest）、开工前自检脚本、README、评测集模板。"







             "规格修订：配置格式 YAML→TOML、HTTP 客户端 httpx→标准库 urllib、"







             "测试框架 pytest→unittest、对称性口径改为只比较模型写的两段短语、"







             "勿扰补 24 小时静默期、配置路径一律相对项目根解析、"







             "新增 Context 一致性不变式、泄露审计由 7 条扩到 12 条。"







             "新增附录 I「骨架实现现状」。",







             "发起人",







             "先做出来，才会发现规格哪里不对；"







             "实现反过来修订规格，比继续空想更有价值"],







            ["", "", "", "", ""],







        ],







        [1.6, 2.4, 6.6, 2.2, 3.4], size=9)







    b.spacer(12)







    b.note("下一步", "本文件通过 P0 评审后，第一步不是写代码，而是三件事："







           "① 把 6.1.2 的 12 项开工前检查清单逐项勾掉"







           "（其中第 4–7 项就是附录 F 里那四个「待填」的数值，由 T0.1 落盘）；"







           "② 按 4.3.2 把环境装起来，确认 qwen2.5:3b 与嵌入模型能在本机跑通；"







           "③ 然后按 6.1.1 的 D1–D9 日程做垂直切片——"







           "第 9 天应该有一个能对话、能记住、且两人之间不会串层的最小终端程序。"







           "并行地，把 4.4.9 的评测脚手架搭好、写满 20 组评测句对，"







           "这样下周只需跑三家，不必现写语料。", "info")







