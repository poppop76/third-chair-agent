# -*- coding: utf-8 -*-
"""第三把椅子 · 可嵌入插件层。

把整个产品（陪伴对话、冲突翻译、分层记忆、模型审稿）
做成一个**能塞进任何宿主项目**的库。

三十秒上手：

    from tc.plugin import ThirdChair, openai_compatible

    chair = ThirdChair(
        provider=openai_compatible(
            base_url="https://api.minimaxi.com/v1",
            model="MiniMax-M2.7-highspeed",
            api_key=MY_KEY,
        ),
        root=Path("./data"),          # 记忆落在这里；不给就用内存存储
    )

    reply = chair.chat("今天做了红烧肉")
    print(reply.text)

    result = chair.translate(a_said="你每次都说下次。", b_said="我最近真的很忙。")
    print(result.for_user("A"))

嵌入到自己的项目里时，**不需要改宿主的核心代码**：
    - 端点由宿主显式传入（provider= / target=）；
    - 存储由宿主决定（root= / storage=）；
    - 插件不读 config.toml、不改环境变量、不往工作目录写东西。

公开契约见 docs/plugin-api.md。
"""

from __future__ import annotations

from .facade import (
    AsyncThirdChair, InMemoryStateStore, MemoryAPI, MediationAPI, MemoryRejected,
    PendingNotFound, PluginError, ThirdChair,
)
from ..mediation.session import MediationProtocolError
from .mention import Mention, MentionSpec
from .provider import Provider, ProviderError, ollama, openai_compatible
from .results import (
    ChatReply, CommandResult, CritiqueResult, PendingMemory,
    SessionInfo, TranslationResult,
)
# 可见级别（隐私 / 公开）——日记卡片上让用户选的那一格。
# 终端要用这些常量，但它**不许直接摸引擎内部**（见 tests/test_plugin.py），
# 所以从插件层公开出去。
from .results import (
    LEVEL_HINTS, LEVEL_LABELS, LEVEL_PRIVATE, LEVEL_SHARED, LEVELS,
)
from .storage import (
    FileSessionStore, FileStorage, InMemorySessionStore, InMemoryStorage,
    SessionStore, Storage,
)

__all__ = [
    # 外观
    "ThirdChair", "AsyncThirdChair",
    # 端点
    "Provider", "ProviderError", "openai_compatible", "ollama",
    # 存储
    "Storage", "FileStorage", "InMemoryStorage",
    "SessionStore", "FileSessionStore", "InMemorySessionStore",
    # 能力
    "MemoryAPI", "MediationAPI", "InMemoryStateStore",
    # 返回类型
    "ChatReply", "TranslationResult", "CritiqueResult", "SessionInfo",
    "PendingMemory", "CommandResult",
    # 唤起
    "Mention", "MentionSpec",
    # 可见级别
    "LEVEL_PRIVATE", "LEVEL_SHARED", "LEVELS",
    "LEVEL_LABELS", "LEVEL_HINTS",
    # 错误
    "PluginError", "MemoryRejected", "MediationProtocolError", "PendingNotFound",
]

__version__ = "0.3.0"
