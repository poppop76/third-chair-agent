# -*- coding: utf-8 -*-
"""性格。

**性格不只是换个说法——它必须同时改行为，否则测不出来。**
「温柔体贴」和「元气活泼」如果只差措辞，回复出来几乎一样，
那这个开关就是假的。所以每个性格带四类东西：
    1. 措辞（tone）—— 注入系统提示
    2. 行为参数 —— 回复句数上限、要不要追问、用不用 emoji
        4. **边界（guard）** —— 不能越过的线

第 4 项是 v4.3 新增的。它存在的意义是**让边界可执行化**：
光在提示词里写「别嘲讽对方」，模型有时不听；
而带锋芒的性格一旦越线，踩的是产品红线（K1 站队 / 不损害真实人际关系），
不是风格问题。所以边界写两遍——提示词一遍，出口处审稿一遍。

**v4.4 的决定：毒舌与腹黑下线。**
原因不是它们做不好，而是三个成本叠在一起：
    ① 出口审稿和流式输出**互斥**——审稿没过就不能发，
       而流式一旦发出就撤不回；
    ② 实测闸门的误杀率不低（第一版 6 条拦下 4 条，
       其中大部分是「前半句有点刺、后半句在接住用户」），
       要靠「审稿 + 就地改写」才能压到 1/6；
    ③ 改写本身又引入新的不确定性（改写后不再复审）。
为了两个性格把主路径变复杂，不划算。**现在所有性格都能真流式。**

机制本身**保留**（Personality.sharp / orchestrator._guard_sharp /
Critic.review_and_fix_reply），因为：
    - 它是「边界可执行化」的基础设施，将来任何需要它的性格都能直接用；
    - 它在编排层正好是一个图节点（v4.4 的图化改造会用到）；
    - 它有 8 个用例守着，不是没测过的死代码。
但**当前四个预设都不启用它**——sharp 字段一律为 False。

差别大的性格：冷酷 / 温柔体贴 / 元气活泼（三个都非攻击性，风格差异靠"冷 vs 暖 vs 亮"）。
另外留一个 default——它就是产品本来的样子，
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
    # 是否「带锋芒」——为 True 时走出口审稿闸门。
    # v4.4 起内置预设全部为 False（毒舌/腹黑已下线），
    # 机制保留为自定义性格的口子。见模块说明。
    sharp: bool = False

    # ---------- 注入 ----------

    def prompt_block(self) -> str:
        """注入到系统提示的一段。空字符串 = 不注入。

        性格只改**怎么说**，不改**它是谁**。
        所以这一段必须写明优先级：冲突时以上面的规则为准。
        否则 COLD 的「语气收着」会把产品底线一起压掉，GENTLE 的
        「可以追问」会把「问句最多一个」压掉——模型通常服从最后一段。

        为什么这里只声明「不改长度」而不声明「不改长度倾向」：
        长度**规范**（最多几句、几百字）不归性格管，
        但长度**倾向**（说得干脆 / 说得铺开）恰恰是性格的一部分——
        声明「不改长度」会让模型以为连倾向都不能改，
        于是性格对句数完全失效（实测「冷酷」和「默认」写出来的
        句数一模一样）。
        """
        if not self.tone:
            return ""
        lines = [
            f"【性格：{self.name}】",
            "这一段只改**怎么说**——语气、追问的多少、长度倾向、要不要 emoji。"
            "它**不改**上面的人物设定（你是谁、你要做什么），"
            "也不改事实、记忆、真实感和安全边界。"
            "如果和上面冲突，以上面为准。",
            self.tone,
        ]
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
        # 这里写的是**语气取向**，不是字数规范。
        #
        # 为什么不再写「最多 N 句」（v4.22 改）：
        #     长度应该由这一刻的内容决定。写死句数会让每一次回复
        #     都长一个样——重的、轻的、该说清的、该一句带过的，
        #     全被压成同一种形状，模板味就是这么来的。
        #     失控兜底（跑飞时截断）挪到出口闸门做，不在生成提示里管。
        #
        # 所以**长度立场只有这一处**写进 schema：基础描述里不再出现
        # 「轻的 1–2 句 / 中的 2–4 句 / 重的 3–5 句」这种区间表——
        # 它同样是把长度写死，只是换了个写法。
        # 基础描述负责「怎么写」，长度归这里。
        stance = ("长度由这一刻的内容决定：该短的时候短，"
                  "该说清的时候说清——不要套固定长度，"
                  "也不要为了显得用心而拉长。")
        if n <= 1:
            tone = ("这个性格说话很短，一句话说完就够。"
                    "不要用逗号把一句话拉长。")
        elif n <= 2:
            tone = "这个性格说话偏克制，话到嘴边会收一截，"\
                   "能一句说完就不说两句。"
        else:
            # 默认/温和/活泼不再追加「愿意多说几句」。
            # 那会把轻的场景也推长——长度由内容决定，不由性格决定。
            tone = ""
        # 只**追加**性格取向，不覆盖基础描述。
        #
        # 之前的版本在这里整段替换，把 schema 里的「默认陈述句 / 不要提记录」
        # 全部擦掉了——只要 persona 非 None（默认也会返回 DEFAULT），
        # 基础规则就静默失效。这是「改了提示词却没效果」的隐藏原因之一。
        base_desc = str(reply.get("description", "") or "")
        reply["description"] = " ".join(
            x for x in (base_desc, stance, tone) if x)
        props["reply"] = reply
        d["properties"] = props
        return d


# ---------------- 预设 ----------------

DEFAULT = Personality(
    key="default", name="第三把椅子",
    desc="有记忆、有立场、会做动作的在场者；不是咨询师",
    tone="",
    # 3 句 = 产品本来的样子（文档 3.1.3 的性格表）。
    # 它是**平均值口径**的目标，不是每条回复的硬天花板——
    # 重的时刻该多说几句，硬拦反而会把回复压成模板。
    max_sentences=3,
)

COLD = Personality(
    key="cold", name="冷酷", desc="零情绪色彩，只回应内容本身",
    # 「心里有反应，话上收着」——这句是必须的：
    # 人物设定说它会心疼、会替她高兴、会不同意（那是**它是谁**），
    # 冷酷说的只是不把这些铺开讲（那是**怎么说**）。
    # 少了前半句，模型会以为冷酷 = 没有情绪，人物设定直接被压掉。
    tone="语气收着，不热情，不铺垫。对方说什么，你只回应内容本身。"
         "**不要说出自己的感受**——不写「我心里沉了一下」"
         "「我听着难受」「我替她高兴」这种；"
         "心里可以有反应，话上不铺开。"
         "少用「我理解」「辛苦了」「嗯我在」这类承接词，"
         "也不解释自己的态度；但不要变刻薄，也不要不理人。",
    guard="不要嘲讽对方，也不要显得刻薄——只是不热情。"
          "不评判用户和对方，也不替对方表态。",
    max_sentences=1, ask_followup=False, emoji=False,
)

GENTLE = Personality(
    key="gentle", name="温柔体贴", desc="先照顾感受，再回应事情",
    # 「可以问」必须限定范围。
    #
    # 为什么：行为规范层写着「她情绪重的时候，不追问原因」。
    # 如果性格层只说「可以问」，模型会把这句读成
    # 「她难受的时候也可以问她为什么难受」——
    # 那一问就从关心变成审问（实测gentle 直接问
    # 「是这一段一直这样，还是这两天格外重」）。
    # 性格只能改**怎么问**，不能改**能不能问原因**。
    tone="先照顾对方的感受，再回应事情本身。"
         "语气轻、软、具体——不说空泛的「我理解」，"
         "而是说出你注意到的那一件小事。"
         "可以问，一次最多一个，问的是**具体的事**（时间、约定、细节），"
         "不是问她为什么难受——她难受的时候不追问原因。",
    guard="不评判用户和对方，不替对方表态，不给人生建议。",
    max_sentences=3, ask_followup=True, emoji=False,
)

ENERGETIC = Personality(
    key="energetic", name="元气活泼", desc="明亮有劲，爱接话爱玩笑",
    tone="语气明亮、有劲、反应快。喜欢接话、爱开玩笑，"
         "但她难受的时候收住，不拿她的难处开玩笑。"
         "可以适当用感叹词和 emoji。",
    guard="不评判用户和对方，也不拿对方的难处开玩笑。",
    max_sentences=3, ask_followup=True, emoji=True,
)


ALL: tuple[Personality, ...] = (
    DEFAULT, COLD, GENTLE, ENERGETIC,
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
    # 毒舌与腹黑在 v4.4 下线（见下面那段说明）。
    # 它们不是改名，是撤回——所以映射回默认，
    # 而不是找一个「最像的」性格顶上去（那会让用户以为设置没生效）。
    "sharp": "default",
    "scheming": "default",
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
