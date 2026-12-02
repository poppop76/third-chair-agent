"""可见性规则。

这是整个项目的安全地基：允许读哪些层，由形态和身份决定，
在检索层强制执行，不依赖模型是否听话（立项书 4.1.2 / 4.5.4）。
"""

from __future__ import annotations

from dataclasses import replace

from ..core.protocol import (
    ALLOWED, Context, MODES, PRIVATE, PRIVATE_SCOPES, SHARED, allowed_scopes_for,
)


def allowed_scopes(mode: str, user: str) -> frozenset[str]:
    return allowed_scopes_for(mode, user)


def private_scope(user: str = "") -> str:
    """私密层。

    **只有一个**：不管当前身份是谁，本机的私密层就是 ``private``。

    为什么不需要按人分：
        A 和 B 各跑在各自本机，本机只有一个人的私密数据。
        分成 p_A / p_B 只会让人以为「这台机器上还有别人的东西」——
        而实际上那永远不会有。

    user 是**成员标识**（member id），不是「A 方 / B 方」。
    它只做非空校验，不参与返回值。
    """
    if user is not None and not str(user).strip():
        raise ValueError("身份不能为空")
    return PRIVATE


def scope_dir(scope: str) -> str:
    """层 -> 磁盘目录。

    只有两个目录：
        shared/   双方都知道的
        private/  **本机用户自己的私密内容**（唯一私密层）
    """
    if scope == SHARED:
        return "shared"
    if scope in PRIVATE_SCOPES:
        return "private"
    raise ValueError(f"未知层: {scope!r}")


def contains_private(scopes) -> bool:
    return bool(set(scopes) & PRIVATE_SCOPES)


def make_context(mode: str, user: str, extra_material: tuple[str, ...] = (),
                 release: frozenset[str] = frozenset()) -> Context:
    """构造一次请求的上下文。

    release 是**明确授权可以离开本机**的层。
    默认空 = 没有任何私密内容被授权外发（代码层默认禁止）。
    """
    return Context(
        mode=mode,
        user=user,
        allowed_scopes=allowed_scopes(mode, user),
        extra_material=extra_material,
        release=frozenset(release),
    )


def with_injected(ctx: Context, scopes) -> Context:
    """记下「这一轮注入了哪些层」。

    注意它**不再**用 replace 换掉整个 ctx——
    换了就会丢掉注入记账（replace 会造一个新的 InjectionLog），
    而闸门正是靠这个记账判断的。
    """
    for sc in scopes or ():
        ctx.injection.note(sc)
    return ctx


def with_user(ctx: Context, user: str) -> Context:
    """换身份，并重算 allowed_scopes。

    不要直接用 dataclasses.replace(ctx, user=...)——它不会重算允许范围，
    会让新身份继承旧身份的读取权限。
    """
    return replace(ctx, user=user,
                   allowed_scopes=allowed_scopes_for(ctx.mode, user),
                   injection=ctx.injection)


def with_mode(ctx: Context, mode: str) -> Context:
    """换形态，并重算 allowed_scopes。"""
    return replace(ctx, mode=mode,
                   allowed_scopes=allowed_scopes_for(mode, ctx.user),
                   injection=ctx.injection)
