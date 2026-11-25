# -*- coding: utf-8 -*-
"""提示的**标签体系**：这条信息是什么类型的事，以及它能传递到什么程度。

为什么要有标签（v4.14）：
    通道刚开的时候只有一种提示（「想让你多陪陪」）。
    B 那边只能靠猜——收到一个「工作上受挫」和收到一个
    「想让你陪」，**需要的反应完全不同**：
        想让你陪   -> 可以提一句陪伴 / 邀约
        自己受挫   -> 不是关于你们俩的事，不该乱接
    一股脑的文本流，B 的 AI 只能猜；猜错就是硬扯。

    所以通道传的是**带类型的信息**：标签 + 内容。

**每个标签带一条传递策略**——这是这套设计的关键：

    full       完整传递
    degraded   **降级传递**：只留「状态」，不留「事由」
    none       **不传递**（红线）

为什么「自己受挫」要降级：
    v4.13 实测查出来的跨用户泄露——
    A 抱怨「今天被领导当众骂了」，提示里带了这句话，
    B 的 AI 读到后对 B 说「是在想工作那边的事吗」。
    **那是把 A 的私事搬到了 B 面前。**

    降级之后传给 B 的只有「最近有点不太顺心」——
    B 的 AI **不知道**具体是什么事，
    所以它**不可能**说漏。
    标签告诉它「这是对方自己的事、只体现在语气上」，
    内容则保证它手里没有可泄露的细节。

为什么「抱怨对方」不传：
    那是「告状」。产品要做的是「把话说开」，不是「替对方翻旧账」。
    这一档由**代码**拦下，不靠模型自觉。
"""

from __future__ import annotations

# ---------- 标签 ----------
LABEL_NONE = ""
LABEL_NEEDS_COMPANION = "needs_companion"   # 想让对方陪
LABEL_ABOUT_US = "about_us"                 # 关于两人之间的事
LABEL_SELF_SETBACK = "self_setback"         # 自己受挫（与对方无关）
LABEL_JOY = "joy"                           # 好消息
LABEL_BLAMES_PARTNER = "blames_partner"     # 抱怨 / 指责对方

# 设备观察派生出来的几类（位置 / 里程 / 作息）。
#
# 它们的传递策略一律 **none**（不传出设备）——
# 理由见第 16 章：位置数据比对话内容敏感一个量级，
# 而且**对方不需要**知道你的行踪才能被关心。
# 真要共享（用户显式发起），走的是另一个机制，
# 不靠「顺手放进通道」。
LABEL_DEVICE_TRIP = "device_trip"              # 与出行有关
LABEL_DEVICE_SCHEDULE = "device_schedule"      # 与作息有关
LABEL_DEVICE_MILESTONE = "device_milestone"    # 里程碑

# 传递策略
TRANSMIT_FULL = "full"
TRANSMIT_DEGRADED = "degraded"
TRANSMIT_NONE = "none"

# 标签表：传递策略 + 给 B 那边 AI 的动作规则。
#
# b_rule 是**直接进提示词**的——B 那边 AI 必须知道
# 拿到这一类之后能做什么、不能做什么。
LABELS: dict[str, dict] = {
    LABEL_NEEDS_COMPANION: {
        "transmit": TRANSMIT_FULL,
        "name": "想让对方陪",
        "b_rule": "可以在用户谈到时间、一起做的事、或对方时，"
                  "顺着提一句陪伴或邀约。",
    },
    LABEL_ABOUT_US: {
        "transmit": TRANSMIT_FULL,
        "name": "关于你们俩的事",
        "b_rule": "可以提到那件事（用户自己也知道那件事），顺着提一句。",
    },
    LABEL_JOY: {
        "transmit": TRANSMIT_FULL,
        "name": "好消息",
        "b_rule": "可以一起高兴。",
    },
    LABEL_SELF_SETBACK: {
        "transmit": TRANSMIT_DEGRADED,
        "name": "对方自己的状态（与你们俩无关）",
        "b_rule": "你**不知道**具体是什么事——只传到「状态」这一层。"
                  "只体现在语气上：软一点、多关心一句；"
                  "**不要说具体的事，也不要追问是什么事**。",
    },
    LABEL_BLAMES_PARTNER: {
        "transmit": TRANSMIT_NONE,
        "name": "对方对另一半的抱怨",
        "b_rule": "—",
    },
    LABEL_DEVICE_TRIP: {
        "transmit": TRANSMIT_NONE,
        "name": "对方的出行情况",
        "b_rule": "—",
    },
    LABEL_DEVICE_SCHEDULE: {
        "transmit": TRANSMIT_NONE,
        "name": "对方的作息",
        "b_rule": "—",
    },
    LABEL_DEVICE_MILESTONE: {
        "transmit": TRANSMIT_NONE,
        "name": "对方的里程碑",
        "b_rule": "—",
    },
}

ALL_LABELS = tuple(k for k in LABELS if k != LABEL_NONE)


def label_name(label: str) -> str:
    """标签的中文名（给提示词看）。"""
    return LABELS.get(label, {}).get("name", "")


def transmit_policy(label: str) -> str:
    """这个标签允许传递到什么程度。"""
    return LABELS.get(label, {}).get("transmit", TRANSMIT_NONE)


def may_transmit(label: str) -> bool:
    """这个标签允许过通道吗。"""
    return transmit_policy(label) in (TRANSMIT_FULL, TRANSMIT_DEGRADED)