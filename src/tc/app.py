# -*- coding: utf-8 -*-
"""组合根 —— 现在是「配置 -> 插件外观」的适配器。

**这一层不再自己装配引擎。**

以前 App 在这里 new 出 Client / Orchestrator / Critic ……
插件层又 new 了一遍同样的东西。两条并行的装配路径意味着：
    - 装配层的修复可能只落到一边；
    - 终端验证的是引擎，插件用户验证的是另一套接线；
    - 「终端能不能代表插件能不能用」这件事说不清。

现在装配全部交给 `tc.plugin.ThirdChair`，
App 只负责三件终端/工具才需要的事：
    1. 读 config.toml 与 .env（插件层刻意不读——它要嵌进别人的项目）；
    2. 建目录、开日志、装预算熔断；
    3. 探测本地模型是否可用。

于是终端成了这个插件的**第一个用户**：
它跑通了，插件才算跑通。
"""

from __future__ import annotations

from pathlib import Path

from .config import Config, load_config, remote_api_key
from .core.protocol import Context
from .events import Event, EventBus
from .infra.atomicio import cleanup_tmp
from .infra.dotenv import load_env
from .infra.embedder import load_embedder
from .infra.logging import SpanLog
from .llm.budget import Budget
from .llm.providers.base import MockTarget, OllamaTarget, OpenAICompatibleTarget
from .memory.scope import make_context
from .plugin import ThirdChair
from .plugin.storage import FileSessionStore, FileStorage
from .core.userstate import StateStore
from .util.clock import SystemClock


class App:
    def __init__(self, cfg: Config, *, use_mock: bool = False) -> None:
        # 先加载 .env（密钥不进配置文件）
        load_env(cfg.root / cfg.remote.env_file)
        self.cfg = cfg
        self.use_mock = use_mock
        self.clock = SystemClock()
        self.bus = EventBus()

        # 路径一律相对项目根解析：配置里写的是相对路径，
        # 如果按当前工作目录解析，同一份配置在不同目录下会指向不同数据。
        self.memories = cfg.root / cfg.paths.memories
        self.state_dir = cfg.root / cfg.paths.state
        self.logs_dir = cfg.root / cfg.paths.logs
        for d in (self.memories, self.state_dir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)

        self.span_log = SpanLog(self.logs_dir, enabled=cfg.logging.enabled,
                                 retention_days=cfg.logging.retention_days)
        self.budget = Budget(self.state_dir / "budget.json",
                             daily_calls=cfg.budget.daily_remote_calls,
                             monthly_usd=cfg.budget.monthly_usd)

        # v4.9：只接 API 模型，不再有本地小模型这一档。
        #
        # 为什么去掉（不只是「手机跑不动」这么简单的理由）：
        #   1. 手机是主场景，而手机跑不动 7B（整机内存就那么多）；
        #   2. 把本地模型搬到服务器上，它就不再是「本地」——
        #      隐私承诺从「不出设备」变成「到我们的服务器」；
        #   3. 成本还比按量调 API 更贵（要租着 GPU 跑 24/7）。
        # 所以：**一个模型全搞定**。
        self.local = self._build_local()
        self.remote = self._build_remote()

        # ---------- 装配交给插件层 ----------
        self.chair = ThirdChair(
            local=self.local,
            remote=self.remote,
            cloud_private=getattr(cfg.memory, "cloud_private", False),
            storage=FileStorage(
                cfg.root,
                embedder=load_embedder(cfg),
                top_k=cfg.memory.top_k,
                cosine_floor=cfg.memory.cosine_floor,
                strong_floor=cfg.memory.strong_floor,
                memories_dir=self.memories,
                state_dir=self.state_dir,
            ),
            # 会话放在 memories/.mediation（沿用既有布局，不是 root/.mediation）
            session_store=FileSessionStore(self.memories),
            state_store=StateStore(self.state_dir),
            mode=cfg.app.mode,
            user=cfg.app.user,
            clock=self.clock,
            span_log=self.span_log,
            budget=self.budget,
        )
        # 本地模型不再参与（v4.9）。
        self.chair.client.local_available = False
        # 隐私档位：文件优先于配置（用户改过就以用户为准）。
        self.chair.load_cloud_private(
            getattr(cfg.memory, "cloud_private", False))

        # ---------- 兼容视图 ----------
        # 下面这些属性是给工具脚本（bench / scenario / 审计）用的，
        # 它们要直接读引擎对象。**终端不用它们**——
        # 终端只走 self.chair 的公开 API。
        self.storage = self.chair.storage
        self.store = self.storage.store
        self.embedder = self.storage.embedder
        self.index = self.storage.index
        self.retriever = self.storage.retriever
        # L2 印象层（v4.8）
        self.impressions = getattr(self.storage, "impressions", None)
        self.output = self.chair.output
        self.client = self.chair.client
        # 进度转发：引擎发 progress 事件 -> 这里转成总线事件，
        # 宿主项目订阅 "progress" 就能实时显示「正在思考…」这类状态。
        self.chair.progress_tracker.subscribe(
            lambda ev: self.bus.publish(
                Event(kind="progress", payload=ev.to_dict())))
        # 用量观测：账本装在 client 上（模型层的唯一出口），
        # 每次调用记一笔；这里再挂一个回调，把每笔账发到事件总线，
        # 宿主项目订阅 "usage" 事件就能实时拿到 token 与缓存命中。
        from .llm.usage import UsageMeter
        self.client.usage_meter = UsageMeter(
            on_record=lambda u: self.bus.publish(
                Event(kind="usage", payload=u.to_dict())))
        self._usage_meter = self.client.usage_meter
        self.judge = self.chair.judge
        self.critic = self.chair.critic
        self.decider = self.chair.decider
        self.orchestrator = self.chair.orchestrator
        self.translator = self.chair.translator
        self.states = self.chair.states
        self.sessions = self.chair.sessions

        self.mode = cfg.app.mode
        self.user = cfg.app.user

    # ---------- 目标装配 ----------
    def _build_local(self):
        """本地目标：**没有**（v4.9 起只用 API 模型）。

        保留这个方法，是为了让「宿主自己接一个本地 Target」这条路还在——
        插件层的意义就是宿主可以换实现（立项书第 12 章）。
        """
        return None

    def _build_remote(self):
        cfg = self.cfg.remote
        if self.use_mock:
            # mock 优先于「远端有没有配」——
            # 否则测试环境（没有密钥）会一个端点都没有。
            return MockTarget("mock:remote", is_local=False, span_log=self.span_log)
        if not cfg.enabled or not cfg.base_url:
            return None
        key = remote_api_key(self.cfg)
        if not key:
            print(f"[warn] 已启用远端但环境变量 {cfg.api_key_env} 未设置，远端调用会被拒绝")
            return None
        return OpenAICompatibleTarget(
            cfg.base_url, cfg.model, key, span_log=self.span_log,
            supports_json_schema=cfg.supports_json_schema,
            timeout_s=cfg.timeout_s, max_output_tokens=cfg.max_output_tokens,
            fast_model=cfg.fast_model)

    def _probe_local(self) -> bool:
        """探测本地模型是否可用。

        v4.9 起没有本地模型了，永远返回 False——
        状态面板要如实显示「没接本地模型」，而不是「本地模型坏了」。
        """
        return False

    # ---------- 生命周期 ----------
    def startup(self) -> dict:
        """清理崩溃遗留的 tmp、重建过期索引。返回统计。"""
        removed = cleanup_tmp(self.memories)
        stats = self.chair.sync()
        return {"tmp_removed": removed, **stats}

    def close(self) -> None:
        """释放资源。memmap 句柄必须显式关闭，否则 Windows 上删不掉目录。"""
        self.chair.close()

    def usage(self):
        """用量快照：调用次数、token、缓存命中率。

        宿主项目接监控的入口。
        """
        return self.client.usage_snapshot()

    def progress(self):
        """当前进度：「正在思考…」「查看 TA 的位置…」。

        也可以订阅总线上的 "progress" 事件拿实时推送。
        """
        return self.chair.progress()

    def progress_history(self):
        """进度流水（最近若干条）。"""
        return self.chair.progress_history()

    def context(self) -> Context:
        return make_context(self.mode, self.user)

    def switch_user(self, user: str) -> None:
        if user not in ("A", "B"):
            raise ValueError(f"未知身份: {user}")
        self.user = user
        self.chair.user = user

    def switch_mode(self, mode: str) -> None:
        if mode not in ("chat", "private", "mediation"):
            raise ValueError(f"未知形态: {mode}")
        self.mode = mode
        self.chair.mode = mode

    def rebuild_index(self, scope: str | None = None) -> int:
        if scope:
            return self.index.rebuild_scope(scope)
        n = 0
        for s in ("shared", "private"):
            n += self.index.rebuild_scope(s)
        return n


def build(root: Path | None = None, *, use_mock: bool = False) -> App:
    cfg = load_config(root or Path.cwd())
    return App(cfg, use_mock=use_mock)
