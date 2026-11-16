# -*- coding: utf-8 -*-
"""Agent 运行时：工具调用循环 + 结构化输出通道。

这一层是整个项目的「大脑与手脚的分离点」。

为什么要有这一层（而不是继续堆正则）：
    词表与正则只能覆盖写下来的人想到的表达。
    「不想说了」「算了」「随便你」「没意思了」只是同一种意思的几种说法，
    换个人、换个语气、换个场景就失效了。
    更要命的是：漏判和误判都不会报错，只是悄悄地做错事——
    漏判「我累了」会让 AI 继续追问，用户觉得不被听见；
    误判「算了」会让 AI 突然闭嘴，用户觉得被抛弃。
    这类问题只能交给能理解语义的模型来判。

三层结构：
    Channel  结构化输出通道。模型通过「调用一个工具」提交结构化结果，
             而不是输出 JSON 文本。后者要靠正则去猜边界，前者由供应商保证类型。
    Judge    模型判定。情绪、意图、事实是否值得记——都由模型判，不靠词表。
    Critic   模型审稿。生成结果是否站队、是否越界、是否答非所问，
             由一个独立的评审调用来查，而不是靠关键词黑名单。

刻意不做的事：
    - 不做自主多 agent 群聊。每多一轮 agent 通信就多一次往返，
      速率是这类产品最硬的约束（4.4.10）。
    - 不让模型决定隔离边界。哪些层能读、哪些内容能出网，永远由代码决定
      （4.5.4）。模型可以自由地表达，但不能自由地越权。
"""

from __future__ import annotations

from .channel import Channel, ChannelResult, ToolSchema, as_tool
from .loop import AgentLoop, AgentResult, LoopBudget, ToolSpec
from .judge import Judge, Judgement
from .critic import Critic, Critique

__all__ = [
    "AgentLoop", "AgentResult", "LoopBudget", "ToolSpec",
    "Channel", "ChannelResult", "ToolSchema", "as_tool",
    "Judge", "Judgement", "Critic", "Critique",
]
