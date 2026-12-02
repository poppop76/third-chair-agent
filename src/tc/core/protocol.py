"""核心协议形状。

按 LangChain 的形状自研（立项书 4.3.4 / 附录 A.7），但不引入依赖：
    将来若要切换到框架，字段名与调用方式一致，切换成本接近零。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

# 记忆层的可见范围：**只有两层**——shared 双方可见，private 只有己方可见。
#
# **私密层只有一个**，不分 A / B。
# 理由：A 和 B 各跑在**各自本机**上，
# 每一台机器的 memories/ 里只有本机用户自己的私密数据，
# 不存在「同一台机器上放两个人的私密内容」这件事。
# 所以物理上就是一个目录：memories/private/。
#
# A / B 仍然存在，但它是**身份**，不是**层**：
#     - 上下文里的 ctx.user（这一轮是谁在说话）
#     - 记忆条目 front matter 里的 owner（这条是谁的）
#     - 提示的收发方（to_user / from_user）
# 这三处记的是「谁」，不是「哪一层」。
Scope = str
SHARED: Scope = "shared"
PRIVATE: Scope = "private"
PRIVATE_SCOPES = frozenset({PRIVATE})

MODES = ("chat", "private", "mediation")

# 哪些记忆类型要走**日记卡片**（等用户点头才落盘）。
#
# 为什么放在 protocol 层：
#     编排层决定「要不要弹卡片」，
#     形态闸门决定「回复能不能说『已经记下了』」——
#     两边必须对**同一份清单**达成一致，
#     否则会出现「弹了卡片、AI 却宣布记下了」这种自相矛盾：
#     用户以为记住了，其实还在等他点头。
DIARY_TYPES = ("约定", "计划", "纪念日", "事件")

# 记忆的可见级别——日记卡片上让用户选的那一格。
#
# 为什么是枚举而不是布尔：
#     以后要加第三档（比如「限时公开」）时，
#     布尔会变成三态布尔，越改越乱。
LEVEL_PRIVATE = "private"   # 隐私：只有自己看得到
LEVEL_SHARED = "shared"    # 公开：双方都知道
LEVELS = (LEVEL_PRIVATE, LEVEL_SHARED)

# 给用户看的名字与含义。
# 卡片上必须写清楚「这一档意味着什么」——
# 让用户猜「公开」是不是「公开给全世界」，那是设计失职。
LEVEL_LABELS = {
    LEVEL_PRIVATE: "隐私",
    LEVEL_SHARED: "公开",
}

LEVEL_HINTS = {
    LEVEL_PRIVATE: "只有你看得见",
    LEVEL_SHARED: "双方都知道，对方也看得到",
}

# 形态 + 身份 -> 允许读取的层集合。
# 放在 protocol 层而不是 memory 层，是为了让 Context 能在构造时校验自己，
# 不依赖上层模块（否则会形成循环导入）。
#
# 为什么允许范围**只按形态**决定、与身份无关：
#     私密层是**本机用户自己的**，换身份不换层——
#     因为本机只有一个人的私密数据。
#     隔离靠的是**物理边界**（私密层的文件只在 private/ 里，
#     共享层的只在 shared/ 里），不是靠 scope 字符串里的身份编码。
#
# 为什么以前是 (mode, user) 的字面量表：
#     那时候把「A 方 / B 方」当成了产品概念。
#     它不是。两个人之间靠**邀请码或二维码匹配绑定**，
#     绑定后双方拿到的是**成员标识**（member id），
#     不是「我是 A 方」。所以这张表不该按身份分叉。
ALLOWED_BY_MODE: dict[str, frozenset[str]] = {
    "chat": frozenset({SHARED, PRIVATE}),
    "private": frozenset({SHARED, PRIVATE}),
    "mediation": frozenset({SHARED}),
}

# 旧名字的别名：外部代码引用的是 ALLOWED。
ALLOWED = ALLOWED_BY_MODE


def allowed_scopes_for(mode: str, user: str) -> frozenset[str]:
    """形态 + 身份 -> 允许读取的层集合。

    user 是**成员标识**（member id），不是「A 方 / B 方」。
    """
    if mode not in ALLOWED_BY_MODE:
        raise ValueError(f"未知的形态: mode={mode!r}")
    if not user:
        raise ValueError("身份不能为空")
    return ALLOWED_BY_MODE[mode]


class InjectionLog:
    """记录这一轮**真正把哪些层的内容放进了提示词**。

    为什么必须有它（v4.9 查出来的）：
        隐私闸门判断「这次能不能发往远端」，依据是「注入了哪些层」——
        而这个数**从来没被设置过**。
        于是两条本该拦住的规则全是空转：
            router：注入含私密层 -> 走本地
            client：私密上下文禁止发往远端
        而记忆检索的结果是通过**工具消息**回灌进上下文的，
        闸门只看初始 ctx、不看工具结果——
        结果是**私密记忆的原文一直在发给远端模型**
        （实测 5 次远端调用里有 2 次带着私密原文）。

        闸门要有输入，先得有人记账。这就是那个人。

    只记层与条数，**不记原文**——它会被写进日志。
    """

    def __init__(self) -> None:
        self.scopes: set[str] = set()
        self.counts: dict[str, int] = {}

    def note(self, scope: str, count: int = 1) -> None:
        """记一笔：往提示词里放了 count 条 scope 层的内容。"""
        if not scope:
            return
        self.scopes.add(scope)
        self.counts[scope] = self.counts.get(scope, 0) + max(0, int(count))

    def clear(self) -> None:
        self.scopes.clear()
        self.counts.clear()

    def as_dict(self) -> dict:
        return {"scopes": sorted(self.scopes), "counts": dict(self.counts)}


@dataclass(frozen=True)
class Context:
    """一次请求的全部上下文。

    injection（注入记账）由检索层在检索完成时写入，
    隐私闸门据此判断这次请求能不能发往远端。
    它不是一个可以由调用方随意填写的字段。

    release 是**产品开关**：AI 能不能用「你私下说过的事」来回应你。
    关掉它 = 这一轮只能用共享层的记忆；打开 = 你私密层里的话它也能翻。
    它由 cloud_private 开关派生（见 plugin/facade.py::release_scopes）。

    它**不**管内容能不能发给模型服务商——那一侧是既成事实，
    私密保护的对象是**对方**，那一侧由 allowed_scopes 硬保证。
    只有「转达 / 提示」这类**用户点了头**的通道才会带上它。
    为空 = 没有任何私密内容被授权离开本机。
    """

    mode: str                       # chat | private | mediation
    user: str                       # A | B
    allowed_scopes: frozenset[str]  # 当前形态允许读取的层集合
    extra_material: tuple[str, ...] = ()   # 调解时双方本次提交的陈述
    injection: InjectionLog = field(default_factory=InjectionLog)
    release: frozenset[str] = frozenset()   # 产品开关：AI 能不能用你私下说过的话
    # 这一轮用户**发来的图片**（OpenAI 兼容的多模态 parts）。
    #
    # 为什么放在上下文里：
    #     图是她这一轮说的一部分（她发了一张图，什么都没说）。
    #     只在文件系统里放着，模型是看不到的——
    #     要看见，就得把它放进这一轮的消息里。
    # 空 = 这一轮没有图（绝大多数时候）。
    image_parts: tuple[dict[str, Any], ...] = ()
    # 这一轮用户说的话。
    #
    # 为什么上下文里要带这句话：
    #     工具层要靠它判断「这一轮有没有指向行程/位置」。
    #     情绪场景里模型会顺手把行程拉出来接情绪——那是监视感，
    #     所以那道闸必须由代码来关，模型说了不算。
    last_user_text: str = ""

    @property
    def injected_scopes(self) -> frozenset[str]:
        """本次实际注入了哪些层（供闸门与审计读）。"""
        return frozenset(self.injection.scopes)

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
