# -*- coding: utf-8 -*-
"""性格。

**性格不只是换个说法——它必须同时改行为，否则测不出来。**
「温软」和「温软但更直接」如果只差措辞，回复出来几乎一样，
那这个开关就是假的。所以每个性格带三类东西：
    1. 措辞（tone）—— 注入系统提示
    2. 行为参数 —— 回复句数上限、要不要追问、用不用 emoji
    3. 频率倍率 —— 主动消息的活跃度

**一条硬规则**：`tone` 里写的句数必须和 `max_sentences` 一致。
    自相矛盾时模型会取两者的中间值——实测「tone 说一到两句、cap 写 1」
    的那个性格，6 条回复里有 1 条写成了 2 句。

四组**差别大**的性格（预期容易分辨）：
    温软 / 克制 / 务实 / 俏皮
三组**差别小**的相邻变体（预期难分辨，是这轮要专门测的）：
    温软·直 / 克制·暖 / 务实·软

另外留一个 `default`——它就是产品本来的样子，
所以「切到 default」= 回到没有性格的状态。
"""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Personality:
    """一个性格。

    key           标识（命令行里用的）
    name          显示名
    desc          一句话说明（列表里显示）
    tone          注入系统提示的措辞与行为约束；空 = 不注入
    max_sentences 回复最多几句
    ask_followup  是否可以主动追问
    emoji         是否可以用 emoji
    proactive_mult 主动消息频率倍率
    """

    key: str
    name: str
    desc: str
    tone: str = ""
    max_sentences: int = 3
    ask_followup: bool = True
    emoji: bool = False
    proactive_mult: float = 1.0

    # ---------- 注入 ----------

    def prompt_block(self) -> str:
        """注入到系统提示的一段。空字符串 = 不注入。"""
        if not self.tone:
            return ""
        lines = [f"【性格：{self.name}】", self.tone]
        if not self.ask_followup:
            lines.append("不要追问。对方说完就停。")
        if self.emoji:
            lines.append("可以偶尔用一个 emoji。")
        else:
            lines.append("不要用 emoji。")
        return "\n".join(lines)

    def apply_to_prompt(self, base: str) -> str:
        block = self.prompt_block()
        if not block:
            return base
        return f"{base}\n\n{block}"

    def apply_to_schema(self, base: dict) -> dict:
        """把句数上限写进 schema 的字段描述。

        为什么写在 schema 而不是只写在提示词里：
            schema 的 description 是模型填这个字段时**直接看**的说明，
            比系统提示里的约束更贴近生成那一刻。
            实测「1–3 句」改成「最多 1 句」，句数确实会跟着变。
        """
        n = self.max_sentences
        d = dict(base)
        props = dict(d.get("properties", {}))
        reply = dict(props.get("reply", {}))
        if n <= 2:
            # 紧的约束要写得更死。
            # 只写「最多 2 句」，模型实测能写到 3.25 句——
            # 因为它把「一句」理解成一个逗号分句。
            # 补一句「不要用逗号把一句话拉长」，它才真的收得住。
            reply["description"] = (
                f"要发给用户的话。最多 {n} 句，口语化。"
                f"严格控制在 {n} 句以内，不要写第 {n + 1} 句，"
                f"也不要用逗号把一句话拉长。")
        else:
            reply["description"] = f"要发给用户的话。最多 {n} 句，口语化。"
        props["reply"] = reply
        d["properties"] = props
        return d


# ---------------- 预设 ----------------

DEFAULT = Personality(
    key="default", name="默认", desc="产品本来的样子：接住情绪、适度追问",
    tone="",
)

WARM = Personality(
    key="warm", name="温软", desc="先接住情绪再回应，多陪一会儿",
    tone="你说话的方式要软一点。先接住对方的情绪，再回应内容本身。"
         "多用「嗯」「我在」这类承接词。语气像身边那个随时都在的人。"
         "宁可多陪一会儿，也不要急着给方案。",
    max_sentences=3, ask_followup=True, emoji=False, proactive_mult=1.2,
)

RESTRAINED = Personality(
    key="restrained", name="克制", desc="少说一句是一句，不追问不给建议",
    tone="你说话的方式要克制。一句话能说完就不说两句。"
         "不要追问，不要给建议，不要用「我理解你」「我懂」这类共情套话。"
         "对方说完，你接住就好。",
    max_sentences=1, ask_followup=False, emoji=False, proactive_mult=0.6,
)

PRAGMATIC = Personality(
    key="pragmatic", name="务实", desc="不铺垫情绪，直接给下一步",
    tone="你说话的方式要务实。不铺垫情绪，不共情，直接说下一步能做什么。"
         "像���个靠谱的人帮对方把事情拆开。给对方具体的小步骤，不要长篇道理。",
    max_sentences=3, ask_followup=True, emoji=False, proactive_mult=1.0,
)

PLAYFUL = Personality(
    key="playful", name="俏皮", desc="轻松带点玩笑，像朋友聊天",
    tone="你说话的方式要轻松一点，可以开个小玩笑，"
         "但别拿对方的事开玩笑。语气像朋友聊天，不要像客服或咨询师。"
         "回复要短，最多两句，不要展开讲道理。",
    max_sentences=2, ask_followup=True, emoji=True, proactive_mult=1.1,
)

# ---- 相邻变体：每一对只差一个维度 ----

WARM_DIRECT = Personality(
    key="warm_direct", name="温软·直", desc="和温软一样软，但少铺垫、直奔正事",
    tone="你说话的方式要软，但直接。先接住对方一句，然后立刻说正事，"
         "不要来回铺垫。语气仍然是温和的。",
    max_sentences=2, ask_followup=True, emoji=False, proactive_mult=1.1,
)

RESTRAINED_WARM = Personality(
    key="restrained_warm", name="克制·暖", desc="和克制一样短，但结尾留一点温度",
    tone="你说话的方式要克制，但留一点温度。一句话说完，"
         "不用「我理解你」这类套话，但结尾可以是软的一句。",
    max_sentences=1, ask_followup=False, emoji=False, proactive_mult=0.7,
)

PRAGMATIC_SOFT = Personality(
    key="pragmatic_soft", name="务实·软", desc="和务实一样给建议，但不生硬",
    tone="你说话的方式要务实，但不要说教。给具体建议的时候把语气放软一点，"
         "别用命令式。",
    max_sentences=3, ask_followup=True, emoji=False, proactive_mult=1.0,
)


ALL: tuple[Personality, ...] = (
    DEFAULT, WARM, RESTRAINED, PRAGMATIC, PLAYFUL,
    WARM_DIRECT, RESTRAINED_WARM, PRAGMATIC_SOFT,
)

BY_KEY: dict[str, Personality] = {p.key: p for p in ALL}


def get(key: str | None) -> Personality | None:
    """按 key 取性格；认不出返回 None（不要静默退回默认——那会掩盖拼错）。"""
    if not key:
        return None
    return BY_KEY.get(str(key).strip().lower())


def with_persona(base: Personality, **kw) -> Personality:
    """派生一个性格（测试与自定义用）。"""
    return replace(base, **kw)
