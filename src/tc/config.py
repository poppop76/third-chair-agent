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
    # 本机用户是谁。
    #
    # 这**不是**「A 方 / B 方」——两个伴侣之间靠邀请码或二维码匹配绑定
    # （见 core/relation.py），绑定后各自拿到自己的成员标识。
    user: str = "u_dev"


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
    # 流式调用要不要向供应商索取 usage。
    #
    # 为什么默认开：**OpenAI 兼容的流式默认不返回 usage**，
    # 不显式要的话，流式这一路（也就是陪伴对话的主路径）
    # 的 token 数与缓存命中率全是黑的。
    # 端点不认 stream_options 这个参数时置 false。
    include_stream_usage: bool = True
    # 快模型（可选）：**这一轮没有图片时**用它。
    #
    # 为什么要有这一档：
    #     deepseek-flash 支持视觉（能真的看见用户发来的图），
    #     但它是**推理模型**——思维链占时间，
    #     实测首字延迟中位 5.4 秒；deepseek-chat 只要 1.4 秒。
    #     而大部分轮次没有图。
    #
    # 同一个端点、同一个 key，只是另一个档位。
    # 留空 = 一律用主模型。
    fast_model: str = ""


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
class LoggingCfg:
    dir: str = "logs"
    retention_days: int = 14
    enabled: bool = True


@dataclass
class PathsCfg:
    memories: str = "memories"
    state: str = "state"
    logs: str = "logs"
    # 单向提示通道（投递口）。跟同步盘走。
    #
    # 为什么它也要能配：
    #     审计/测试会把数据根换成临时目录，
    #     但这个目录以前是**写死在 storage 里**的（root/hint_channel），
    #     于是审计每跑一次，真实 hint_channel/ 里就多一条假提示 ——
    #     审计工具污染被审计对象。
    #     路径能改之后，审计把它一起搬进沙箱。
    hint_channel: str = "hint_channel"


@dataclass
class Config:
    root: Path
    app: AppCfg = field(default_factory=AppCfg)
    remote: RemoteCfg = field(default_factory=RemoteCfg)
    embedder: EmbedderCfg = field(default_factory=EmbedderCfg)
    memory: MemoryCfg = field(default_factory=MemoryCfg)
    # 模型价格表（美元 / 百万 token）。
    # 形如 {"deepseek-chat": {"prompt": 0.27, "completion": 1.10,
    #                        "cache_hit": 0.07}}
    # 没配的模型算不出费用，调用链里会标 priced=false。
    pricing: dict = field(default_factory=dict)
    logging: LoggingCfg = field(default_factory=LoggingCfg)
    paths: PathsCfg = field(default_factory=PathsCfg)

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
    cfg.remote = _section(RemoteCfg, data.get("llm_remote"))
    cfg.embedder = _section(EmbedderCfg, data.get("embedder"))
    cfg.memory = _section(MemoryCfg, data.get("memory"))
    # 价格表是「模型名 -> 费率」，不是固定形状，用 dict 直接装。
    pricing = data.get("pricing") or {}
    cfg.pricing = pricing if isinstance(pricing, dict) else {}
    cfg.logging = _section(LoggingCfg, data.get("logging"))
    cfg.paths = _section(PathsCfg, data.get("paths"))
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
