# -*- coding: utf-8 -*-
"""记忆层。

**惰性导出**：只有向量索引与混合检索依赖 numpy，
其余（scope / store）只用标准库。

为什么要惰性：
    插件被宿主项目引入时，如果 `import tc.plugin` 就把 numpy 拉进来，
    那么「只要一个翻译能力」的主机也得装 numpy——
    这是一个不必要的硬依赖，也是嵌入时最常见的抱怨。
    PEP 562 的模块 __getattr__ 让 `from tc.memory import VectorIndex`
    照样能用，但只有真的用了才加载 numpy。
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

from .impression import (
    BaseImpressionStore, Evidence, Impression, ImpressionMatch,
    ImpressionStore, InMemoryImpressionStore, compute_confidence,
    decide_status, decay,
)
from .scope import (
    ALLOWED, allowed_scopes, contains_private, make_context, private_scope,
    scope_dir, with_injected, with_mode, with_user,
)
from .store import (
    FACT_TYPES, PROACTIVE_TYPES, Entry, MemoryItem, MemoryStore,
)

# 名字 -> 所在子模块。只有依赖 numpy 的放这里。
_LAZY: dict[str, str] = {
    "ChunkMeta": ".index",
    "FileMeta": ".index",
    "FileState": ".index",
    "VectorIndex": ".index",
    "Hit": ".retrieve",
    "Retriever": ".retrieve",
}


def __getattr__(name: str) -> Any:
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module, __name__), name)
    globals()[name] = value          # 缓存，之后不再走 __getattr__
    return value


def __dir__() -> list[str]:
    return sorted(list(globals()) + list(_LAZY))


__all__ = [
    "ChunkMeta", "FileMeta", "FileState", "VectorIndex",
    "Hit", "Retriever",
    "ALLOWED", "allowed_scopes", "contains_private", "make_context",
    "private_scope", "scope_dir", "with_injected", "with_mode", "with_user",
    "FACT_TYPES", "PROACTIVE_TYPES", "Entry", "MemoryItem", "MemoryStore",
    "BaseImpressionStore", "Evidence", "Impression", "ImpressionMatch",
    "ImpressionStore", "InMemoryImpressionStore", "compute_confidence",
    "decide_status", "decay",
]
