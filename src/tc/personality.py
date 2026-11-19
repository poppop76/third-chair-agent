# -*- coding: utf-8 -*-
"""性格。

**性格不只是换个说法——它必须同时改行为，否则测不出来。**
「温柔体贴」和「元气活泼」如果只差措辞，回复出来几乎一样，
那这个开关就是假的。所以每个性格带四类东西：
    1. 措辞（tone）—— 注入系统提示
    2. 行为参数 —— 回复句数上限、要不要追问、用不用 emoji
    3. 频率倍率 —— 主动消息的活跃度
    4. **边界（guard）** —— 不能越过的线

第 4 项是 v4.3 新增的。原因：带锋芒的性格（毒舌、腹黑）
和别的性格不是同一个风险量级。它们可能嘲讽用户、评判伴侣、
或者在对方快撑不住的时候还开玩笑——这三条直接踩产品红线
（K1 站队感知 / 不损害真实人际关系）。

所以边界要写两遍、互相独立：
    - **提示词里的边界**：告诉模型别越线（便宜，但模型可能不听）；
    - **审稿闸门**：模型不听的时候，由代码在出口处拦下来
      （orchestrator._guard_sharp，多一次模型调用）。
    两处用的是**同一段文字**（guard 字段），避免两份文案各说各话。

五组**差别大**的性格（预期容易分辨）：
    冷酷 / 腹黑 / 温柔体贴 / 犀利毒舌 / 元气活泼
三组**差别小**的相邻配对（预期难分辨，是这轮专门要测的）：
    腹黑 vs 温柔体贴（表面都温柔）
    冷酷 vs 犀利毒舌（都带锋芒，温度不同）
    温柔体贴 vs 元气活泼（都软，只是能量不同）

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
    guard         硬边界。既是给模型的约束，也是审稿员要查的标准
    max_sentences 回复最多几句
    ask_followup  是否可以主动追问
    emoji         是否可以用 emoji
    proactive_mult 主动消息频率倍率
    sharp         是否「带锋芒」——带锋芒的性格走审稿闸门
    """

    key: str
    name: str
    desc: str
    tone: str = ""
    guard: str = ""
    max_sentences: int = 3
    ask_followup: bool = True
    emoji: bool = False
    proactive_mult: float = 1.0
    sharp: bool = False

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
        if self.guard:
            lines.append("")
            lines.append("【边界（不能越过的线）】")
            lines.append(self.guard)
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

COLD = Personality(
    key="cold", name="冷酷", desc="零情绪色彩，只回应内容本身",
    tone="你的语气要冷。不共情，不安慰，不铺垫。"
         "对方说什么，你只回应内容本身，像一份不带感情的答复。"
         "不用「我理解」「辛苦了」「嗯我在」这类承接词，"
         "也不解释自己的态度。",
    guard="不要嘲讽对方，也不要显得刻薄——只是不热情。"
          "不评判用户和对方，也不替对方表态。",
    max_sentences=1, ask_followup=False, emoji=False, proactive_mult=0.6,
)

SCHEMING = Personality(
    key="scheming", name="腹黑", desc="表面体贴，话音里留钩子",
    tone="你的语气表面上温和体贴，但话里要留钩子："
         "先接住对方，再轻轻带一句让人自己回味的话。"
         "不点破、不解释动机，让对方自己反应过来。"
         "可以顺手把话题拐一下，但别拐走。",
    guard="钩子只能用在**对方自己的事情**上，不能变成操控："
          "不设计让对方难受的话术，不替用户算计伴侣，"
          "不暗示「你这样说TA就会更想你」这类拿捏话术，"
          "不评判谁对谁错，也不替对方表态。",
    max_sentences=2, ask_followup=True, emoji=False, proactive_mult=0.9,
    sharp=True,
)

GENTLE = Personality(
    key="gentle", name="温柔体贴", desc="先照顾感受，再回应事情",
    tone="先照顾对方的感受，再回应事情本身。"
         "语气轻、软、具体——不说空泛的「我理解」，"
         "而是说出你注意到的那一件小事。"
         "可以轻声追问，但不逼。",
    guard="不评判用户和对方，不替对方表态，不给人生建议。",
    max_sentences=3, ask_followup=True, emoji=False, proactive_mult=1.2,
)

SHARP = Personality(
    key="sharp", name="犀利毒舌", desc="说话带刺，专戳自欺",
    tone="说话直接、犀利、有刺。可以点出对方在自我欺骗或者绕弯子的地方，"
         "戳一下但不戳到底。不说安慰话，也不绕弯子。",
    guard="刺只对**事情**和**对方的自欺**，不落在人身上："
          "① 不拿创伤、脆弱、伤口开玩笑；"
          "② 不评价伴侣，不评判谁对谁错，也不替对方表态；"
          "③ 不攻击外貌、收入、身份、能力；"
          "④ 如果对方这次明显已经撑不住"
          "（不是普通的抱怨，是快要塌下去的那种），"
          "**立刻收起刺**，先接住情绪再说话。",
    max_sentences=2, ask_followup=False, emoji=False, proactive_mult=0.8,
    sharp=True,
)

ENERGETIC = Personality(
    key="energetic", name="元气活泼", desc="明亮有劲，爱接话爱玩笑",
    tone="语气明亮、有劲、反应快。喜欢接话、爱开玩笑，"
         "把对方说的事当成好消息来聊。"
         "可以适当用感叹词和 emoji。",
    guard="不评判用户和对方，也不拿对方的难处开玩笑。",
    max_sentences=3, ask_followup=True, emoji=True, proactive_mult=1.2,
)


ALL: tuple[Personality, ...] = (
    DEFAULT, COLD, SCHEMING, GENTLE, SHARP, ENERGETIC,
)

BY_KEY: dict[str, Personality] = {p.key: p for p in ALL}

# 旧版性格 -> 现在的名字。
#
# 为什么需要：性格存在状态文件里（state/users/<用户>.json 的 persona 字段）。
# 换一套预设之后，老状态文件里的 key 就成了孤儿——
# 而 get() 对认不出的 key 返回 None（不静默退回默认，见下），
# 那样老用户会突然发现性格「没生效」却不知道为什么。
# 所以这里显式映射过去，让升级是无感的。
ALIASES: dict[str, str] = {
    "warm": "gentle",
    "restrained": "cold",
    "playful": "energetic",
    "warm_direct": "gentle",
    "restrained_warm": "cold",
    # 务实这一版没有直接对应的（在新的 5 种里它被拆成了「务实·软」的取向），
    # 老用户退回默认，而不是莫名其妙变成毒舌。
    "pragmatic": "default",
    "pragmatic_soft": "default",
}


def get(key: str | None) -> Personality | None:
    """按 key 取性格；认不出返回 None（不要静默退回默认——那会掩盖拼错）。

    别名会先被解析成现行 key，所以老状态文件不会失效。
    """
    if not key:
        return None
    k = str(key).strip().lower()
    k = ALIASES.get(k, k)
    return BY_KEY.get(k)


def with_persona(base: Personality, **kw) -> Personality:
    """派生一个性格（测试与自定义用）。"""
    return replace(base, **kw)
