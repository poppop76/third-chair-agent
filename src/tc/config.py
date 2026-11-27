"""配置。

用 TOML 而不是 YAML：Python 3.11+ 自带 tomllib，零依赖、有注释、
解析行为有官方规范（一个手写的 YAML 子集解析器是长期负债）。
配置项与立项书附录 B 一一对应。
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]


@dataclass
class AppCfg:
    mode: str = "chat"
    user: str = "A"


@dataclass
class LlmCfg:
    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen2.5:3b"
    num_ctx: int = 8192
    temperature: float = 0.35
    timeout_s: float = 30.0
    keep_alive: str = "10m"


@dataclass
class RemoteCfg:
    enabled: bool = False
    provider: str = "openai_compatible"
    base_url: str = ""
    model: str = ""
    api_key_env: str = "TC_REMOTE_API_KEY"
    timeout_s: float = 30.0
    max_output_tokens: int = 2000
    zero_retention: bool = False
    supports_json_schema: bool = True
    env_file: str = ".env"
    keyring_service: str = ""     # DPAPI 保管库里的条目名；空则用 "remote"


@dataclass
class EmbedderCfg:
    kind: str = "hash"          # hash | onnx
    model_path: str = "models/embedder"
    model_name: str = "bge-small-zh-v1.5"
    dim: int = 512


@dataclass
class MemoryCfg:
    root: str = "memories"
    format_version: int = 2
    top_k: int = 8
    cosine_floor: float = 0.35
    # 强相关线：低于它的记忆**不给 agent 看**。
    # 实测：噪声记忆的相似度中位 0.467、最高 0.514，
    # 宽松线（0.35）拦不住——模型会从召回里抓一条不相干的当答案。
    # 0.52 是量出来的分界点（负样本误召 0/4）。
    strong_floor: float = 0.52
    hybrid_cos: float = 0.60
    hybrid_kw: float = 0.25
    type_prior: float = 0.15
    max_entries_per_scope: int = 3000
    consolidate_ratio: float = 0.8
    # 「AI 能不能用你私下说过的事」（v4.9）。
    #
    # 关着 = 检索只会拿共享层的记忆（双方都知道的事），
    #        私下说过的事它翻不出来。
    # 开着 = 私密层的记忆也可以随对话进入模型。
    #
    # 注意它挡的**不是**跨用户泄露（那由 allowed_scopes 硬隔离），
    # 也不是「你的话会不会出网」（你当场说的话本来就要给模型）。
    cloud_private: bool = True


@dataclass
class ProactiveCfg:
    """门控主动消息的数值参数。

    注意这里**没有**「思念值」这类以沉默为动机的量——
    分量只由「具体有什么事」决定，见 proactive/gate.py 的模块注释。
    """

    tick_seconds: int = 60
    initial_threshold: float = 30.0
    min_threshold: float = 20.0
    max_threshold: float = 100.0
    quiet_threshold_delta: float = 25.0
    quiet_hours: int = 24             # 勿扰至少静默多久
    idle_decay_per_day: float = 5.0   # 久未互动 -> 门槛降低
    min_interval_hours: float = 6.0
    max_per_day: int = 2              # 每天最多几条
    max_per_week: int = 2             # 每周最多几条（立项书 3.5：每周 1–2 次）
    chat_cooldown_minutes: int = 30   # 刚聊过就别凑上去
    partner_inactive_days: int = 14


@dataclass
class BudgetCfg:
    # 一天允许多少次**远端调用**。
    # 一轮对话约 2–4 次（生成回复 + 提取记忆 + 形态复核 + 审稿），
    # 所以 300 ≈ 每天 80–150 轮。
    # 这道熔断防的是失控循环（重试风暴、重复触发），
    # 不是日常用量——日常用量一个月也不到 1 美元。
    daily_remote_calls: int = 300
    monthly_usd: float = 20.0
    on_exceed: str = "degrade_to_local"


@dataclass
class LoggingCfg:
    dir: str = "logs"
    retention_days: int = 14
    enabled: bool = True


@dataclass
class PathsCfg:
    memories: str = "memories"
    state: str = "state"
    logs: str = "logs"


@dataclass
class UiCfg:
    """终端界面的开关。

    **只影响终端，不影响引擎。**
    关掉之后 UI 模块一行都不执行、一点输出都没有——
    这也是「把 UI 剥离掉」的第一步：先关，再删。
    """

    enabled: bool = True       # 像素动效
    fps: float = 14.0          # 动效帧率（横扫速度）
    color: bool = True         # 光带渐变配色


@dataclass
class Config:
    root: Path
    app: AppCfg = field(default_factory=AppCfg)
    llm: LlmCfg = field(default_factory=LlmCfg)
    remote: RemoteCfg = field(default_factory=RemoteCfg)
    embedder: EmbedderCfg = field(default_factory=EmbedderCfg)
    memory: MemoryCfg = field(default_factory=MemoryCfg)
    proactive: ProactiveCfg = field(default_factory=ProactiveCfg)
    budget: BudgetCfg = field(default_factory=BudgetCfg)
    logging: LoggingCfg = field(default_factory=LoggingCfg)
    paths: PathsCfg = field(default_factory=PathsCfg)
    ui: UiCfg = field(default_factory=UiCfg)

    def path(self, name: str) -> Path:
        return self.root / name


def _section(cls, data: dict[str, Any]):
    known = {f for f in cls.__dataclass_fields__}
    return cls(**{k: v for k, v in (data or {}).items() if k in known})


def load_config(root: Path | None = None, path: Path | None = None) -> Config:
    root = Path(root or Path.cwd())
    path = Path(path) if path else (root / "config.toml")
    data: dict[str, Any] = {}
    if path.exists():
        if tomllib is None:
            raise RuntimeError("Python < 3.11 没有 tomllib，请升级到 3.11+")
        with open(path, "rb") as f:
            data = tomllib.load(f)
    cfg = Config(root=root)
    cfg.app = _section(AppCfg, data.get("app"))
    cfg.llm = _section(LlmCfg, data.get("llm"))
    cfg.remote = _section(RemoteCfg, data.get("llm_remote"))
    cfg.embedder = _section(EmbedderCfg, data.get("embedder"))
    cfg.memory = _section(MemoryCfg, data.get("memory"))
    cfg.proactive = _section(ProactiveCfg, data.get("proactive"))
    cfg.budget = _section(BudgetCfg, data.get("budget"))
    cfg.logging = _section(LoggingCfg, data.get("logging"))
    cfg.paths = _section(PathsCfg, data.get("paths"))
    cfg.ui = _section(UiCfg, data.get("ui"))
    _apply_env(cfg)
    return cfg


def _apply_env(cfg: Config) -> None:
    """密钥只从环境变量读，绝不写进配置文件（配置可能被提交进版本库）。"""
    if cfg.remote.enabled and not cfg.remote.base_url:
        cfg.remote.enabled = False
    # 注意：密钥只在 remote_api_key() 里按需从环境变量读取，
    # 绝不写进 Config（配置可能被提交进版本库）。


def remote_api_key(cfg: Config) -> str:
    """取远端密钥。

    优先级：DPAPI 加密保管库 -> 环境变量 -> .env。
    详见 infra/keyring.py 的模块注释。
    """
    from .infra.keyring import resolve_key
    return resolve_key(cfg.root, cfg.remote.keyring_service or "remote",
                       cfg.remote.api_key_env)
