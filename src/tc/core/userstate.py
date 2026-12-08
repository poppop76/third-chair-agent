# -*- coding: utf-8 -*-
"""用户状态：现在只存「当前性格」。

原来这里还存主动消息的分量、门槛、发送记录、反馈统计
（见已下线的门控主动消息模块）。那个模块在 2026-11-28 整个取消：
产品方向从「两个人共用一个 AI」改成了「用户自己的 AI」，
「AI 主动开口找对方」这条线不做了。

状态文件**路径不变**（state/users/<user>.json），
老文件读进来时那些字段直接忽略——不删用户机器上的文件，
免得用户的性格设置被顺手抹掉。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from ..infra.atomicio import atomic_write_json


@dataclass
class UserState:
    """一个用户的状态。

    现在只有一件事：**当前性格**（personality.py 的 key）。
    default = 产品本来的样子。
    """

    user: str
    persona: str = "default"
    # **自定义**性格提示词（措辞与口吻）。
    #
    # 空 = 用预设自带的。
    # 用户可以改这一段——这是「性格提示词可编辑」那个功能的落点。
    persona_tone: str = ""
    # 「形象」——用户改过的「它是谁」。
    #
    # 为什么单独一个字段：
    #     persona_tone 是**它怎么说话**（性格层），
    #     image 是**它是谁**（形象层）。
    #     两层优先级不同：行为规范 > 形象 > 性格。
    #     混在一起就分不清哪句压哪句了。
    image: str = ""
    # 「用户性格」——AI 自主归纳出来的对用户的印象。
    #
    # 为什么单独一个字段，不塞进 persona_tone：
    #     persona_tone 是**它怎么说话**，profile 是**它怎么理解用户**。
    #     两者优先级不同（用户画像不能改语气，语气也不能改画像），
    #     混在一段文字里就分不清了。
    #     用户可以在设置里改它——「归纳」是 AI 的活，「改」是用户的活。
    profile: str = ""

    def to_json(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_json(d: dict) -> "UserState":
        return UserState(
            user=d.get("user", ""),
            persona=str(d.get("persona") or "default"),
            persona_tone=str(d.get("persona_tone") or ""),
        image=str(d.get("image") or ""),
        profile=str(d.get("profile") or ""),
        )


class StateStore:
    """状态文件：state/users/<user>.json。"""

    def __init__(self, root: Path) -> None:
        self.dir = Path(root) / "users"
        self.dir.mkdir(parents=True, exist_ok=True)

    def path(self, user: str) -> Path:
        return self.dir / f"{user}.json"

    def load(self, user: str) -> UserState:
        p = self.path(user)
        if p.exists():
            try:
                return UserState.from_json(json.loads(p.read_text(encoding="utf-8")))
            except Exception:
                pass
        return UserState(user=user)

    def save(self, st: UserState) -> None:
        atomic_write_json(self.path(st.user), st.to_json())