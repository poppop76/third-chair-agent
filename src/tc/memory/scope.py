"""可见性规则。

这是整个项目的安全地基：允许读哪些层，由形态和身份决定，
在检索层强制执行，不依赖模型是否听话（立项书 4.1.2 / 4.5.4）。
"""

from __future__ import annotations

from dataclasses import replace

from dataclasses import replace

from ..core.protocol import (
    ALLOWED, Context, MODES, PRIVATE_SCOPES, SHARED, allowed_scopes_for,
)


def allowed_scopes(mode: str, user: str) -> frozenset[str]:
    return allowed_scopes_for(mode, user)


def private_scope(user: str) -> str:
    if user not in ("A", "B"):
        raise ValueError(f"未知身份: {user!r}")
    return f"p_{user}"


def scope_dir(scope: str) -> str:
    if scope == SHARED:
        return "shared"
    if scope in PRIVATE_SCOPES:
        return scope
    raise ValueError(f"未知层: {scope!r}")


def contains_private(scopes) -> bool:
    return bool(set(scopes) & PRIVATE_SCOPES)


def make_context(mode: str, user: str, extra_material: tuple[str, ...] = ()) -> Context:
    return Context(
        mode=mode,
        user=user,
        allowed_scopes=allowed_scopes(mode, user),
        extra_material=extra_material,
    )


def with_injected(ctx: Context, scopes) -> Context:
    return replace(ctx, injected_scopes=frozenset(scopes))


def with_user(ctx: Context, user: str) -> Context:
    """换身份，并重算 allowed_scopes。

    不要直接用 dataclasses.replace(ctx, user=...)——它不会重算允许范围，
    会让新身份继承旧身份的读取权限。
    """
    return replace(ctx, user=user,
                   allowed_scopes=allowed_scopes_for(ctx.mode, user))


def with_mode(ctx: Context, mode: str) -> Context:
    """换形态，并重算 allowed_scopes。"""
    return replace(ctx, mode=mode,
                   allowed_scopes=allowed_scopes_for(mode, ctx.user))
