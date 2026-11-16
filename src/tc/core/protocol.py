"""核心协议形状。

按 LangChain 的形状自研（立项书 4.3.4 / 附录 A.7），但不引入依赖：
    将来若要切换到框架，字段名与调用方式一致，切换成本接近零。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

# 记忆层的三种可见范围。顺序即层级：shared 双方可见，p_A / p_B 各自可见。
Scope = str
SHARED: Scope = "shared"
PRIVATE_SCOPES = frozenset({"p_A", "p_B"})

MODES = ("chat", "private", "mediation")

# 形态 + 身份 -> 允许读取的层集合。
# 放在 protocol 层而不是 memory 层，是为了让 Context 能在构造时校验自己，
# 不依赖上层模块（否则会形成循环导入）。
ALLOWED: dict[tuple[str, str], frozenset[str]] = {
    ("chat", "A"): frozenset({SHARED, "p_A"}),
    ("chat", "B"): frozenset({SHARED, "p_B"}),
    ("private", "A"): frozenset({SHARED, "p_A"}),
    ("private", "B"): frozenset({SHARED, "p_B"}),
    ("mediation", "A"): frozenset({SHARED}),
    ("mediation", "B"): frozenset({SHARED}),
}


def allowed_scopes_for(mode: str, user: str) -> frozenset[str]:
    key = (mode, user)
    if key not in ALLOWED:
        raise ValueError(f"未知的形态或身份: mode={mode!r} user={user!r}")
    return ALLOWED[key]


@dataclass(frozen=True)
class Context:
    """一次请求的全部上下文。

    injected_scopes 由检索层在检索完成时写入，隐私闸门（4.4.2）据此判断
    这次请求能不能发往远端。它不是一个可以由调用方随意填写的字段。
    """

    mode: str                       # chat | private | mediation
    user: str                       # A | B
    allowed_scopes: frozenset[str]  # 当前形态允许读取的层集合
    extra_material: tuple[str, ...] = ()   # 调解时双方本次提交的陈述
    injected_scopes: frozenset[str] = frozenset()  # 本次实际注入了哪些层

    def __post_init__(self) -> None:
        """一致性不变式：allowed_scopes 必须与 (mode, user) 对应。

        这条校验是为了封死一类极其危险的错误：
        dataclasses.replace(ctx, user="B") 不会重算 allowed_scopes，
        于是 B 的上下文会继续带着 A 的私密层读取权限——而语法上完全看不出来。
        与其依赖每个人记得重算，不如让不一致直接构造失败。
        """
        expected = allowed_scopes_for(self.mode, self.user)
        if self.allowed_scopes != expected:
            raise ValueError(
                f"allowed_scopes {sorted(self.allowed_scopes)} 与 "
                f"(mode={self.mode!r}, user={self.user!r}) 不一致；"
                f"应当是 {sorted(expected)}。"
                f"换身份或换形态请用 memory.scope.with_user / with_mode，"
                f"它们会重算 allowed_scopes。")


@dataclass
class Document:
    """一条召回结果。字段名与 langchain-core 的 Document 对齐。"""

    page_content: str
    metadata: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class Retriever(Protocol):
    def invoke(self, query: str, **kw: Any) -> list[Document]: ...


@runtime_checkable
class Pipeline(Protocol):
    def run(self, payload: dict[str, Any]) -> dict[str, Any]: ...


@dataclass
class Span:
    """一次操作的观测记录。attrs 里禁止出现原文，只放 id / hash / scope / 计数。"""

    name: str
    attributes: dict[str, Any] = field(default_factory=dict)
    status: str = "ok"              # ok | degraded | error
    duration_ms: float = 0.0
