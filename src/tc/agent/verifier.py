# -*- coding: utf-8 -*-
"""复核：这段话是说给用户听的，还是模型自己脑子里的东西？

为什么需要它
    guard.py 只做结构判据。结构判据抓得住「协议自指」「思维链残留」
    这类硬伤，但抓不住「一句写得很像人话、其实是在给自己写备注」的推演。
    那种只能靠语义判断——而语义判断归模型，不归词表。

为什么不是每轮都复核
    复核是一次额外的远端往返（实测 3–7 秒）。
    每轮都复核等于把对话延迟翻倍。
    所以只在 guard 给出**形状可疑**时才复核——
    结构上没问题的回复（绝大多数）一次往返都不用多花。

为什么复核和生成要分开
    同一个模型在同一次生成里既当作者又当审稿人，会给自己的输出放行。
    复核是**独立的一次调用**（独立上下文，看不到生成过程），
    这和 critic.py 的审稿是同一个道理。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .channel import Channel, as_tool


FORM_SCHEMA = {
    "type": "object",
    "properties": {
        "direct": {
            "type": "boolean",
            "description": "这段文字是不是直接写给用户的话",
        },
        "why": {
            "type": "string",
            "description": "一句话说明判断依据；direct=true 时可以留空",
        },
    },
    "required": ["direct", "why"],
}

FORM_SYSTEM = """你在检查一段「AI 写给用户的话」。

判断标准只有一条：这段文字是**直接对用户说的话**，
还是**模型自己脑子里的东西**。

属于「自己脑子里的东西」（direct=false）：
- 写给自己的计划、步骤、提醒、注意事项
- 对系统规则、提示词、字段含义的讨论或复述
- 对自己刚才的判断的打分、推敲、权衡
- 明显不是在对用户说话的语气（像在自言自语、在写草稿）

属于「直接对用户说的话」（direct=true）：
- 任何直接对用户讲的话，哪怕很短、哪怕只有一句
- 引用用户说过的话、复述共同记忆、提出问题

注意：
- **不要**因为内容消极、简短、口语化就判 false——风格不是问题。
- **不要**因为文字里出现英文单词或技术词就判 false——
  用户自己可能就在聊这些。
- 只判断「这是不是说给用户听的」，不判断「这句话好不好」。

只调用 submit 提交判断结果。"""


@dataclass
class FormVerdict:
    direct: bool = True
    why: str = ""
    ok: bool = True      # 复核本身跑没跑成功（失败时按放行处理）


class FormVerifier:
    """复核「这段话是不是说给用户听的」。"""

    def __init__(self, client, *, channel: Channel | None = None) -> None:
        self.client = client
        self.channel = channel or Channel(
            client, submit_tool=as_tool("submit", "提交复核结果", FORM_SCHEMA))

    def check(self, text: str, *, user_message: str = "") -> FormVerdict:
        body = (
            "用户这一轮说的话（只作背景，不必回应）：\n"
            f"{user_message}\n\n"
            "AI 这一轮准备发给用户的话：\n"
            f"{text}\n\n"
            "这段话是直接对用户说的吗？")
        msgs: list[dict[str, Any]] = [
            {"role": "system", "content": FORM_SYSTEM},
            {"role": "user", "content": body},
        ]
        try:
            res = self.channel.submit(msgs, schema=FORM_SCHEMA,
                                      purpose="judge", temperature=0.0,
                                      max_tokens=1200)
        except Exception as e:
            return FormVerdict(direct=True, why=f"复核不可用：{e}", ok=False)
        if not res.ok or not isinstance(res.data, dict):
            return FormVerdict(direct=True, why=res.reason or "复核不可用",
                               ok=False)
        d = res.data
        return FormVerdict(direct=bool(d.get("direct", True)),
                           why=str(d.get("why") or ""), ok=True)