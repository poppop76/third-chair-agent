# -*- coding: utf-8 -*-
"""回复闸门：挡住「内部推演」流到用户面前。

要挡的是什么
    推理模型偶尔把**给自己的推演**写进 submit 工具的 reply 字段。
    实测泄漏样本（这些字会直接出现在用户屏幕上）：

        温柔确认,具体一点(什么时候提醒、提前几天)。不要承诺做不到的事——
        但系统说 memory_content 由系统保存。规则说不要在回复里说“我记下来”
        代替记忆字段。既然填了字段,可以说“我记着了”吗?……

    根因不是模型笨，是**协议把两件事塞进了同一个字段**：
    reply 既是「给用户看的话」，又被当成了「模型的草稿纸」。
    模型纠结 memory_content 该填什么的时候，草稿就写进了 reply。

为什么不用词表
    「这句话像不像在跟用户说话」是语义判断，词表判不准：
    同一个词在正常回复里和在推演里都可能出现；
    而正常回复里的词被误杀，代价是用户收到一句莫名其妙的兜底文案。
    本模块只做**结构判据**——形状、协议自指、格式合法性，全都是可算的。
    语义判据交给模型（verifier.py）：模型判的是「这是不是说给用户听的」，
    不是「有没有出现某个词」。

三档结果
    fatal  结构上就不是回复（思维链残留、协议自指、JSON、赋值协议）
           -> 直接判不合格，走修复回合
    soft   形状可疑（超句数、箭头式笔记、长括号补充）
           -> 交给模型复核；模型说不是，才判不合格
    ok     通过
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from ..core.protocol import DIARY_TYPES
from ..llm.protocol import strip_think

# 思维链标签。各家模型写法不一，闭合标签不能按字面匹配（见 llm/protocol.py）。
_THINK_TAG_RE = re.compile(r"</?think[^<>]{0,16}?>", re.I)

# 「键: 值」——行式协议的痕迹。
_ASSIGN_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]{2,})\s*[:：=]")

# 箭头式笔记：「先共情 -> 再问 -> 最后记」是写给自己的。
_ARROW_RE = re.compile(r"->|=>|→|⟶")

# 括号补充：「具体一点(什么时候提醒、提前几天)」。
_ASIDE_RE = re.compile(r"[（(【\[][^）)】\]]{10,}[）)】\]]")

# 句号、问号、叹号、省略号才算一句；**换行不算**。
# 两段话不是两句——把 \n 算进去，多段独白会被误判成超句数。
_SENT_SPLIT_RE = re.compile(r"[。！？!?…]+")

# 长度预算写在 schema 的字段描述里（「最多 N 句」「最多 M 字」）。
_MAX_SENT_RE = re.compile(r"最多\s*(\d+)\s*句")
_MAX_CHARS_RE = re.compile(r"最多\s*(\d+)\s*字")

# 没有 schema 时的默认预算。
#
# 3 句 = 产品本来的样子（文档 3.1.3 的性格表：default = 3 句）。
# 它是**平均值口径**的目标，不是每条回复的硬天花板——
# 验收口径是「平均句数不超过上限」，由 tools/personality_bench 监测。
DEFAULT_MAX_SENTENCES = 3
# 字数兜底：这是**失控**的闸（跑飞了才拦），不是长度规范。
DEFAULT_MAX_CHARS = 500

# 兼容旧代码：仍有人引用 CHARS_PER_SENTENCE。
CHARS_PER_SENTENCE = 50

# 「我这边没有记录」「我手里只有」——数据库/工单语域。
# 用户这一轮自己说了「记录/数据/查到」时不拦（那是在回答她的问题）。
# 「具体在哪儿我也不知道」这种说法**不是**系统口吻——
# 她问「TA 在哪儿」，答「具体在哪儿我也不知道」是正常的话，
# 甚至是必要的（不知道就说不知道）。
# 所以这一支只认真正在描述**系统内部**的说法：
# 「我这边查不到」「记录里没有」——主语是系统，不是人。
#
# 为什么不能光凭「我这边」三个字就拦（v4.22 实测教训）：
#     真实模型在道谢场景回过一句「我这边有点卡，没太接住。」
#     那是**比喻**（我这头反应慢），不是系统口吻——
#     可它被字面命中，整轮被判硬伤、直接降级，
#     用户收到的是一句莫名其妙的兜底文案。
#     所以判据收紧成「我这边 + 缺少某物」：
#     「我这边没有记录」拦，「我这边有点卡」放行。
_SYSTEM_VOICE_RE = re.compile(
    r"(?:我这边|我这儿)"
    r"[^。！？\n]{0,8}?"
    r"(?:没有|没留下|没记下|没存|没记录|没找到|没查到|查不到|找不到|搜不到|检索不到|"
    r"看不到|看不全|只剩|只有|只看到|只能|是空的|为空)"
    r"|我只能看到"
    r"|我看到的(?:是|还是|只有)"
    r"|(?:TA\s*)?那边能看到的是"
    r"|我手里\s*(?:只有|还?留着)"
    r"|记录(?:里|中)\s*(?:没有|查不到)"
    r"|没(?:有)?(?:看到|找到|查到)[^。！？\n]{0,8}(?:记录|数据|条目)"
    r"|没有(?:找到|查到)[^。！？\n]{0,10}(?:记录|记忆)")


# 心理咨询式的「诠释」——把对方没说的话替她说出来。
# 这不是共情，是诊断；日常聊天里会让人有被看穿的不适。
_INTERPRETATION_RE = re.compile(
    r"(你(?:怕|担心)的?不是[^。！？\n]{1,24}[，,]\s*是"
    r"|你(?:其实|真正)"
    r"|说明你"
    r"|你心里(?:已经|其实)?(?:有数|明白|清楚)"
    # 「本身可能就是有条东西在心里搁着」——用连接词往下推，
    # 替她把没说出口的内心补上。
    # 为什么单列：词表（「你其实」「说明你」）会被绕开，
    # 而「本身就」「无非是」这类**推测连接词**是稳定信号。
    r"|本身(?:可能|就是|是|本来就)"
    r"|无非是"
    # 「那就说明不是哪一件具体的事，是好多小事堆在一起」——
    # 用推理连接词替她解释自己的状态。
    # 只拦后面跟着**她的状态**的那种，别的一概放行
    # （「那就说明这个展改期了」是陈述事实）。
    r"|那就说明[^。！？\n]{0,24}(?:感觉|难受|心里|在意|不在乎|委屈|不甘)"
    # 「你连跟人吵都吵不起来」这种断言**没有**放进来：
    # 它和「你连周末都没空」在结构上分不开，误杀代价比漏网大。
    # 改由提示词层的功能禁令覆盖（reply.txt 第 4 条）。
    r")")


# 用户这一轮在说自己难受。
#
# 为什么要有这个条件：追问原因的句式（「是哪一块最沉？」
# 「是累还是气？」）和确认事实的句式（「是哪个展？」）在结构上一样，
# 光看句子分不出来——只有知道**她此刻在难受**才分得清。
# 所以这条判据是**条件化**的：她难受时才生效，平时不拦。
_DISTRESS_RE = re.compile(
    r"(撑不住|撑不下去|难受|好累|很累|累死|想哭|崩溃|烦死|受不了"
    r"|不想说|好难过|压抑|喘不过气|撑不了|没劲)")

# 「是哪一块最沉？」「是哪件事最耗你？」「是哪儿在压着？」
# ——把原因追问到底。
#
# 「个」「展」「周末」不在里面：那些是确认事实（「是哪个展？」），
# 规则里是允许的。
# 「什么时候」也在里面：这条判据是**条件化**的
# （只在她说自己难受时生效），所以那时候的「是什么时候」
# 一定是在追问原因；平时问「第一次看展是什么时候」不受影响。
_WHICH_CAUSE_RE = re.compile(
    r"是(?:哪|什么)(?:一)?(?:块|件|儿|些|时候)[^。！？\n]{0,8}[？?]")

# 「是累到不想动，还是心里那根弦绷太久了」——二选一地归因。
_WHY_ALT_RE = re.compile(
    r"是[^。！？\n]{2,14}[，,][^。！？\n]{0,12}还是")


# 具体日期（「11月24号」「上个月二十四号」）。
# 只有用户这一轮自己说了日期，才允许出现；否则模型是在替她换算。
_DATE_LITERAL_RE = re.compile(
    r"(?:\d{1,2}\s*月\s*\d{1,2}\s*[日号]"
    r"|(?:上|这|下)\s*个?\s*月\s*[一二三四五六七八九十]{1,3}\s*[日号]"
    r"|[一二三四五六七八九十]{1,3}\s*月\s*[一二三四五六七八九十]{1,3}\s*[日号])")


# 把 presence 里的**原始数据**念出来——「21:40」「18 分钟」。
#
# 为什么拦：presence 喂给模型的是原始数据（文档 3.1.4：
# 「它不写温度。温度是模型在生成那一刻给的」）。
# 模型把这些数字照抄进回复，用户看到的是
# 「你 21:40 从公司出来，路上 18 分钟，这会儿该到家了吧」——
# 那是把数据面板念给她听，不是聊天。
# 正确做法是换成人话（「外面挺冷的」「这会儿该到家了吧」）。
#
# 为什么只拦这两种：中文口语时间（「晚上七点」「到家了」）是自然的，
# 只有**数字形式**才带数据味；温度（「三度」）也说得过去，不拦。
# 用户这一轮自己给过的数字不算——回答她的问题是正常的。
_DATA_ECHO_RE = re.compile(
    r"(?:\d{1,2}\s*[:：]\s*\d{2})"      # 21:40
    r"|(?:\d{1,2}\s*(?:分钟|小时))")        # 18 分钟


# 「我记得」「你上次说」这类记忆提示语。
# 一次是自然；两次以上就是把旧事串成证据链。
_MEMORY_TELL_RE = re.compile(r"我记得|你上次说|你说过|那天你")


# 「先别急着说」「哪一块最压着你」「今天是怎么了」——
# 咨询式追问，或者让她闭嘴。她情绪重的时候，先接住，不要审问。
_THERAPY_TELL_RE = re.compile(
    r"(先别急着(?:说|往下说|说下去)"
    r"|哪(?:一)?(?:块|件)(?:事)?[^。！？\n]{0,12}(?:最压|压得最重|压着)"
    r"|想(?:说说|说|聊)[^。！？\n]{0,20}还是"
    # 「是这几天一直这样，还是…」「是这一段一直这样，还是…」
    # ——二选一地把原因推回给她。
    # 中间允许多字：「这一段」「这两天」「一直都是」都算。
    r"|是[^。！？\n]{0,8}(?:一直|从来|最近|这几天)[^。！？\n]{0,12}还是"
    r"|今天是怎么了)")


# 「我接住了」「我看见了」——把「接住」这个动作说出口，
# 反而暴露了「我正在执行共情」。
_PERFORMATIVE_RE = re.compile(
    r"(我接住了|我接住你|我懂你|我看见了|我听到了|我听见了|我记着这件事|我记着这事)"
    # 「我接不住「变了」这个词」——把「不知道」演成一句漂亮的开场白。
    # 只认「接不住」后面直接跟引号的那种（元评论句式），
    # 普通的「我接不住这个要求」不受影响。
    r"|接不住[「『\"']"
    # 「我心里先沉了一下」「，心里沉了一下」——
    # 把自己的感受说出口。反应是你自己的，不是台词。
    #
    # 为什么写「沉了一下」而不是裸「沉」：
    #     「心里沉甸甸的」是在形容**她**的心情，不是 AI 在暴露自己。
    #     区分靠两件事：主语位置（我 / 逗号之后）＋具体说法。
    #     第二支要求「心里」前面是标点，所以「你心里沉了一下」
    #     天然不匹配（那是说她，不是在说自己）。
    r"|我心里[^。！？\n]{0,4}(?:沉了一下|沉了|一沉|沉下去|发沉|疼了|疼了一下)"
    r"|(?:^|[，,、。；：\s])心里[^。！？\n]{0,4}"
    r"(?:沉了一下|沉了|一沉|沉下去|发沉)"
    # 「我听着心里有点难受」——负向前瞻让「我听着你难受」放行：
    # 后面跟着「你」的时候是在共情，不是在暴露自己。
    r"|我(?:听着|听|感觉)(?![^。！？\n]{0,3}你)[^。！？\n]{0,8}"
    r"(?:沉|疼|难过|难受|高兴|开心|不是滋味|不好受)"
    # 「心里那块松开了，我这边也跟着轻了点」——
    # 把自己的心情说出来当回应。
    r"|我(?:这边|这儿)?也?跟着[^。！？\n]{0,4}"
    r"(?:轻了|沉了|紧了|松了|好受了|难受了)")

# 「刚才你说话还绕着」「刚才你还绷着」——她这一轮没给过的“来之前”状态，
# 模型却拿来当对比。道谢场景最容易犯：为了显得看见变化，先编一个之前。
_ASSUMED_BEFORE_RE = re.compile(
    r"(刚才你"
    r"|刚进来时|刚进来的时候|你进来的时候|一开始你|你刚来的时候)")

# 「你手机扣在桌上那会儿，我就在旁边看着」——她没说过你在场，
# 模型却编出自己看见、待在旁边的画面。你只能从她说的话和记忆里知道。
_FALSE_PRESENCE_RE = re.compile(
    r"(我(?:就)?在(?:你)?旁边(?:看着|坐着|待着)"
    r"|我看着你(?:把|的|在)?"
    r"|我坐在你旁边)"
    # 「你这么说，我先坐近一点」——编了一个挪动位置的动作。
    # 你不在她身边，只有「在」这一个位置，没有「近一点」。
    r"|我(?:先)?(?:坐|挪|凑)(?:近|过去|到)")

# 编自己的“人的经历”：做饭、通勤、下班。你是椅子，不是人；
# 有血肉不等于假装有另一份生活。
_FAKE_SELF_RE = re.compile(
    r"(我头一回做|我第一次做(?:的)?(?:时候|饭|菜)"
    r"|我也刚从公司出来|我刚下班"
    r"|我\s*\d{1,2}\s*[:：]\s*\d{2}\s*从公司"
    r"|我[一二三四五六七八九十]{1,3}点[^。！？\n]{0,8}从公司)"
    # 「我这边刚出来也冻了一下」——编自己的通勤，还编自己会冷会热。
    # 你是椅子，没有身体，也没有「刚出来」这件事。
    r"|我(?:这边|这儿)?(?:刚)?出来[^。！？\n]{0,6}(?:冻|冷|热|累|饿)")


# 拿她刚说的词做文字游戏（「说不上来就先不说上来」）。
# 这不是接话，是把她的词嚼一遍再吐回去。
_WORD_GAME_RE = re.compile(
    r"(说不上来就先不说上来|说不上来就先说不上来|"
    r"难受就先难受着|不想说就先不说)"
    # 「说不上来」这四个字里其实已经有东西了——
    # 拿她的原话做解读，替她把没说出口的意思说出来。
    # 为什么单列：上面那几条是固定清单，清单永远补不完；
    # 这一支抓的是**结构**（引号里的原话 + 数量词 + 里/中 + 判断），
    # 所以换任何一句原话都拦得住。
    r"|「[^」]{2,10}」[^。！？\n]{0,4}(?:这|那)"
    r"(?:几|个|四|三|两|一)?(?:个字|句话|词)"
    r"[^。！？\n]{0,6}(?:有|说明|意味着|代表)")


# 把自己的**行为策略**说给用户听——
# 「我不想急着往下问，也不急着给你找个说法」「我不敢乱说」。
#
# 为什么拦：这些是**对策略的描述**，不是对人的话。
# 用户听到「我不急着给你找说法」，只会觉得自己被当成流程在处理。
# 真要表达同样的意思，直接做就好——不追问、不乱说，
# 用户从你的行为里就感觉到了。
#
# 边界：只认「急着」这一支——「不着急，你慢慢说」是正常的话，不拦。
# 「不急着」和「不着急」差一个字，意思完全不同。
_META_POLICY_RE = re.compile(
    r"(?:我|也|再)?不急着[^。！？\n]{0,10}"
    r"|不敢乱(?:说|讲)"
    r"|我不乱(?:说|讲)"
    # 「我不问你今天都干了什么」「不问你为什么撑不住了」
    # 「这句我不问为什么」——把「不追问原因」这条规则说出口。
    # 真实事故（v4.22 实测）：提示词里加了这条例外之后，
    # 模型开始**复述这条规则**，用户看到的是系统在讲规矩。
    # 后缀必选：「不问了」是正常话，「不问你为什么」才是规则复述。
    r"|(?:我|就|那|这里|这句)?不(?:问|追问)(?:你|原因|为什么|今天|什么|哪儿)")


# 「别让我瞎编」「我不能编」——把「不编」这件事解释给用户听，
# 等于把系统内部的诚实策略端到桌面上。记不清就只说记不清。
_META_HONESTY_RE = re.compile(
    r"(别让我(?:瞎)?编|我不能编|我不会编|不想编|瞎编一个|编一个出来)")


# 系统内部的专有名词——出现在回复里就是在描述内部结构，
# 而不是跟用户说话。
#
# 为什么这不是「词表删选」：
#     词表删选是拿一批词去**猜意思**（「这句话像不像在评判」）。
#     这里不猜意思：这几个词是**系统自己起的内部名字**，
#     跟 schema 的字段名是同一性质——
#     用户嘴里不会出现「共享层」「提示池」，
#     模型说了就是在描述系统内部。
#     判定条件跟协议词一样：**用户这一轮没说过的才命中**，
#     所以用户问「共享层是什么」时，AI 照样能答。
#
# 来源：真实模型实测（提醒池门槛探针）——
#     用户问「她跟你说了什么」，模型答：
#     「共享层是空的，我这儿只有你自己跟我聊过的那点内容。」
#     「共享层」是内部结构名，用户听不懂它在说什么——
#     这类话直接暴露了实现方式。
INTERNAL_TERMS = (
    ("共享层", "记忆的共享层"),
    ("私密层", "记忆的私密层"),
    ("提示池", "提示池"),
    ("话题段", "话题段"),
    ("情景层", "情景层"),
    ("印象层", "印象层"),
)


# 「已经记下了」这类**完成态**的记录用语。
#
# 为什么要有这一组：
#     记忆现在是**先给你过目、你点头才存**——
#     说「记下了」而用户还没点头，那是在骗他。
#     而这个项目认定的最糟失败恰恰是
#     「说记了、其实没记」：用户以为记住了，回头一查，什么都没有。
#
# 为什么只收**完成态**的那几个：
#     「记下来」「我记着」是征询式的说法，本身不算撒谎；
#     「记下了」「存好了」才是**宣布做完了**。
#     名单越窄，误杀越少——
#     宁可漏掉一句弯弯的绕法，也不要把一句正常的话拦下来。
#
# 这不是「用词表猜意思」：
#     它查的是**协议用语**（跟 schema 字段名同一性质），
#     而且只在「这条记忆还在等用户点头」时才查。
RECORD_CLAIM_PHRASES = (
    "记下了", "记好了", "存下了", "存好了", "已记录", "已经记下",
    "存起来了",
)


@dataclass
class Defect:
    """一处不合格。

    code     机器可读的判据名（写进日志，便于统计哪类问题最多）
    detail   一句话说清哪里不对（给模型的纠正说明也用它）
    snippet  命中的原文片段
    fatal    True  = 结构上就不合格，必须重写
             False = 形状可疑，要模型复核才算数
    """

    code: str
    detail: str
    snippet: str = ""
    fatal: bool = True

    def to_dict(self) -> dict:
        return {"code": self.code, "detail": self.detail,
                "snippet": self.snippet, "fatal": self.fatal}


@dataclass
class Verdict:
    """一次检查的结果。

    ok = True 表示「没有硬伤」。软伤（needs_review）要问模型才算数。
    """

    ok: bool = True
    text: str = ""
    defects: list[Defect] = field(default_factory=list)

    @property
    def fatal(self) -> list[Defect]:
        return [d for d in self.defects if d.fatal]

    @property
    def needs_review(self) -> bool:
        """只有软伤、硬伤为零——该问模型复核了。"""
        return bool(self.defects) and not self.fatal

    @property
    def summary(self) -> str:
        return "；".join(d.detail for d in self.defects)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "defects": [d.to_dict() for d in self.defects]}


def field_names(schema: dict | None) -> list[str]:
    props = (schema or {}).get("properties") or {}
    return [k for k in props if isinstance(k, str)]


def protocol_tokens(schema: dict | None) -> dict[str, str]:
    """从 schema 里抽出「只可能出现在协议里」的词。

    规则（从 schema 推出来的，不是人工词表）：
      - 字段名含下划线 -> 一定是协议词（memory_content / used_hint …）
      - 字段名不含下划线但 >= 6 个字符 -> 协议词（worth_remembering …）
      - 枚举值里 ASCII 标识符形态的 -> 协议词（neutral / escalated …）
      - 中文枚举值（约定 / 计划 / 纪念日 / 偏好）**不算**——
        它们是用户嘴里天天出现的词，误杀的代价太高。
      - 短字段名（reply / state）不算「出现即命中」，
        只在「reply: xxx」这种赋值形状下才算（见 _ASSIGN_RE）。
    """
    out: dict[str, str] = {}
    props = (schema or {}).get("properties") or {}
    for name, sub in props.items():
        if not isinstance(name, str):
            continue
        if "_" in name or len(name) >= 6:
            out[name.lower()] = f"协议字段「{name}」"
        if isinstance(sub, dict):
            for v in (sub.get("enum") or []):
                if isinstance(v, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,}", v):
                    out[v.lower()] = f"协议取值「{v}」"
    return out


def max_sentences(schema: dict | None,
                  default: int = DEFAULT_MAX_SENTENCES) -> int:
    """句数预算从 schema 的字段描述里读（「最多 N 句」）。

    性格（personality）会把句数上限写进 schema，
    所以这里读到的是**这一轮真正的预算**，不是一个写死的常数。
    """
    if not schema:
        return default
    props = schema.get("properties") or {}
    reply = props.get("reply") if isinstance(props, dict) else None
    desc = str(reply.get("description") or "") if isinstance(reply, dict) else ""
    m = _MAX_SENT_RE.search(desc)
    if m:
        try:
            return max(1, int(m.group(1)))
        except ValueError:
            pass
    return default


def max_chars(schema: dict | None, default: int = DEFAULT_MAX_CHARS) -> int:
    """字数预算从 schema 的字段描述里读（「最多 M 字」）。"""
    if not schema:
        return default
    props = schema.get("properties") or {}
    reply = props.get("reply") if isinstance(props, dict) else None
    desc = str(reply.get("description") or "") if isinstance(reply, dict) else ""
    m = _MAX_CHARS_RE.search(desc)
    if m:
        try:
            return max(1, int(m.group(1)))
        except ValueError:
            pass
    return default


def _squash(s: str) -> str:
    """去掉所有空白——比较模板行时，模型写不写空格都一样。"""
    return re.sub(r"\s+", "", s)


def echoed_template(value: str, field_name: str, instructions: str) -> bool:
    """判断模型是不是把提示词里的格式模板原样抄了回来。

    抄模板的表现：那一行在提示词里**整行**存在
    （提示词里的「reply: 你的回复内容」被原样输出了）。
    真实回答不会整行撞上提示词。

    为什么只查这一行、不查全部行：
        模型走文本协议时会按模板输出全部字段
        （reply / state / wants_continue …），
        其中「state: neutral」这类行本来就和模板一模一样——
        那是**格式**，不是抄写。
        只有 reply 那一行必须是模型自己的话。
    """
    if not value or not instructions or not field_name:
        return False
    line = _squash("%s: %s" % (field_name, value))
    return bool(line) and line in _squash(instructions)


def quoted_status(reply: str, status_texts, min_run: int = 6) -> str:
    """回复里是不是把工具的「状态回执」原样念了出来。

    工具回执（没有数据 / 没权限 / 出错）说的是**系统内部的状态**，
    不是给用户听的话。原样念出来，用户会看到
    「今天没有可用的设备观察数据」这种莫名其妙的东西。

    判据是**原样重合**：回执是代码自己写的，模型要照抄才会重合。
    「改写过的念法」结构上抓不到——那种交给提示词规则（见 orchestrator 的
    REPLY_SYSTEM 第 8 条）。
    """
    if not reply or not status_texts:
        return ""
    for st in status_texts:
        st = str(st or "").strip()
        if len(st) < min_run:
            continue
        for i in range(len(st) - min_run + 1):
            frag = st[i:i + min_run]
            if frag in reply:
                return frag
    return ""


def _sentences(text: str) -> list[str]:
    return [p for p in _SENT_SPLIT_RE.split(text) if p.strip()]


def _jsonish(text: str) -> bool:
    s = text.strip()
    if not s or s[0] not in "{[":
        return False
    try:
        json.loads(s)
    except (ValueError, TypeError):
        return False
    return True


def _first_match(text: str, rx) -> str:
    m = rx.search(text)
    if not m:
        return ""
    return text[max(0, m.start() - 8): m.end() + 8]


def _snippet_around(text: str, needle: str) -> str:
    i = text.lower().find(needle)
    if i < 0:
        return ""
    return text[max(0, i - 10): i + len(needle) + 10]


def _check_structure(raw: str, clean: str, schema: dict | None,
                     field_name: str, instructions: str, status_texts,
                     user_low: str) -> tuple[list[Defect], bool]:
    """结构类判据：这段话在**形状上**根本不是给用户看的话。

    返回 (缺陷列表, 是不是空回复)。
    空回复要单独告诉调用方——它必须**立刻**返回，
    后面的判据对空串没有意义。
    """
    defects: list[Defect] = []
    if _THINK_TAG_RE.search(raw):
        defects.append(Defect(
            "think", "回复里混进了思维链（<think> 标签）",
            _first_match(raw, _THINK_TAG_RE), fatal=True))
    if not clean.strip():
        defects.append(Defect("empty", "回复是空的", "", fatal=True))
        return defects, True

    # 2 这不是话，是协议本身
    if _jsonish(clean):
        defects.append(Defect("json", "回复是一段 JSON，不是给用户看的话",
                               clean[:40], fatal=True))
    names = {n.lower() for n in field_names(schema)}
    for m in _ASSIGN_RE.finditer(clean):
        if m.group(1).lower() in names and m.group(1).lower() not in user_low:
            defects.append(Defect(
                "assign", f"回复里出现了协议字段「{m.group(1)}」的赋值",
                m.group(0)[:40], fatal=True))
            break

    # 2.5 格式模板被原样抄回来（提示词里那一行整行撞上）
    if echoed_template(clean, field_name, instructions):
        defects.append(Defect(
            "template", "回复是提示词里的格式模板原样抄回来的",
            clean[:40], fatal=True))

    # 2.6 工具状态回执被原样念出来
    frag = quoted_status(clean, status_texts)
    if frag:
        defects.append(Defect(
            "status_quote",
            "回复里原样念了工具的状态回执——那是系统内部的话，"
            "不是给用户听的",
            frag, fatal=True))
    return defects, False


def _check_voice(clean: str, schema: dict | None,
                 user_low: str) -> list[Defect]:
    """协议自指与内部语域。

    这一组管的是「模型在描述系统内部」：
    谈协议字段、说共享层、用工单口吻、替对方下心理诊断。
    """
    defects: list[Defect] = []
    low = clean.lower()
    for token, label in protocol_tokens(schema).items():
        if token in low and token not in user_low:
            defects.append(Defect(
                "protocol",
                f"回复里提到了{label}——那是在谈协议，不是在跟用户说话",
                _snippet_around(clean, token), fatal=True))
            break

    # 3.5 内部专有名词：回复在描述系统内部
    for term, label in INTERNAL_TERMS:
        if term in clean and term not in user_low:
            defects.append(Defect(
                "internal_term",
                f"回复里提到了{label}——那是系统内部的说法，"
                "不是给用户听的",
                _snippet_around(clean, term), fatal=True))
            break

    # 3.5 数据库/工单语域：把「我这边没有记录」直接说给用户听。
    if _SYSTEM_VOICE_RE.search(clean):
        asked_about_records = any(k in user_low for k in
                                  ("记录", "数据", "查到", "检索"))
        if not asked_about_records:
            defects.append(Defect(
                "system_voice",
                "回复在用系统/数据库的口吻说话（「我这边没有记录」"
                "「我手里只有」）——她听不懂，也不该听到这些",
                _first_match(clean, _SYSTEM_VOICE_RE), fatal=True))

    # 3.6 心理咨询式诠释：替她下结论、替她命名她没说的感受。
    if _INTERPRETATION_RE.search(clean):
        defects.append(Defect(
            "interpretation",
            "回复在替她解释她自己（「你怕的不是 X，是 Y」"
            "「你其实」「说明你」）——那是诊断，不是聊天",
            _first_match(clean, _INTERPRETATION_RE), fatal=True))
    return defects


def _check_overreach(clean: str, user_text: str, user_low: str,
                     _thanks: bool) -> list[Defect]:
    """越界行为：模型替她做了什么、说多了什么。

    这一组是**语义型**判据——它们不看形状，看的是
    「这句话有没有越过产品的红线」。
    """
    defects: list[Defect] = []
    if _DATE_LITERAL_RE.search(clean) and not _DATE_LITERAL_RE.search(user_text):
        defects.append(Defect(
            "date_literal",
            "回复里出现了用户没给过的具体日期——不要替她换算时间，"
            "照她说的「上周三」「下周六」说",
            _first_match(clean, _DATE_LITERAL_RE), fatal=True))

    # 3.7b 把原始数据念出来：presence 给的是原始数据，不是可以直接说的话。
    m = _DATA_ECHO_RE.search(clean)
    if m and _squash(m.group(0)) not in _squash(user_text):
        defects.append(Defect(
            "data_echo",
            "回复把原始数据念出来了（" + m.group(0) + "）——"
            "presence 里的是原始数据，要换成你自己的话，"
            "不要报钟点、分钟数",
            m.group(0), fatal=True))

    # 3.7c 她在难受的时候追问原因——把问题推回给她。
    #
    # 条件化：只有**她这一轮在说自己难受**时才拦。
    # 平时问「是哪个展？」是确认事实，规则里是允许的。
    if _DISTRESS_RE.search(user_text or ""):
        m = _WHICH_CAUSE_RE.search(clean)
        if m:
            defects.append(Defect(
                "why_pushed_back",
                "她在说自己难受，回复却在追问原因（" + m.group(0) + "）——"
                "她要的是有人在，不是有人替她做归因",
                m.group(0), fatal=True))
        else:
            m = _WHY_ALT_RE.search(clean)
            if m:
                defects.append(Defect(
                    "why_pushed_back",
                    "她在说自己难受，回复却用二选一给她归因（" + m.group(0) + "）",
                    m.group(0), fatal=True))

    # 3.8 记忆堆叠：一次回复里把两件以上旧事串成证据链。
    if len(_MEMORY_TELL_RE.findall(clean)) >= 2:
        defects.append(Defect(
            "memory_stack",
            "回复里连续引用多件旧事，像在证明「我记得」；"
            "一次最多提一件，大多数回合可以不提",
            _first_match(clean, _MEMORY_TELL_RE), fatal=True))

    # 3.9 咨询式追问 / 让她闭嘴：先接住，不要审问。
    if _THERAPY_TELL_RE.search(clean):
        defects.append(Defect(
            "therapy_tell",
            "回复在审问她（「先别急着说」「哪一块最压着你」"
            "「今天是怎么了」）——她情绪重的时候，先接住，不要追问",
            _first_match(clean, _THERAPY_TELL_RE), fatal=True))

    # 3.9b 把自己的行为策略说给用户听。
    m = _META_POLICY_RE.search(clean)
    if m:
        defects.append(Defect(
            "meta_policy",
            "回复在描述自己的策略（" + m.group(0) + "）——"
            "直接做就好，别说给用户听",
            m.group(0), fatal=True))

    # 3.10 把「不编」解释给用户听：记不清就只说记不清。
    if _META_HONESTY_RE.search(clean):
        defects.append(Defect(
            "meta_honesty",
            "回复在解释「我不会瞎编」——那是系统内部的诚实策略，"
            "不是聊天；记不清就只说「我记不清了」",
            _first_match(clean, _META_HONESTY_RE), fatal=True))

    # 3.11 表演式接住：把「我接住了」说出口，反而像在执行任务。
    if _PERFORMATIVE_RE.search(clean):
        defects.append(Defect(
            "performative",
            "回复在表演「我接住了」——接住是让她感觉到的，"
            "不是说出来给她看的",
            _first_match(clean, _PERFORMATIVE_RE), fatal=True))

    # 3.11b 编造在场：她没说你在旁边，你却说「我就在旁边看着」。
    if _FALSE_PRESENCE_RE.search(clean):
        defects.append(Defect(
            "false_presence",
            "回复编了一个「我就在旁边看着」的在场画面——"
            "你不在她身边，只能从她说的话和记忆里知道",
            _first_match(clean, _FALSE_PRESENCE_RE), fatal=True))

    # 3.11c 编自己的经历：做饭、通勤、下班。你是椅子，不是人。
    if _FAKE_SELF_RE.search(clean):
        defects.append(Defect(
            "fake_self",
            "回复在编你自己的「人的经历」（做饭/通勤/下班）——"
            "你是椅子，可以有反应，但不要假装有另一份生活",
            _first_match(clean, _FAKE_SELF_RE), fatal=True))

    # 3.12 拿她的话做文字游戏。
    if (not _thanks) and _WORD_GAME_RE.search(clean):
        defects.append(Defect(
            "word_game",
            "回复在拿她刚说的词做文字游戏——接住不是把她的词嚼一遍",
            _first_match(clean, _WORD_GAME_RE), fatal=True))

    # 3.13 道谢时编一个“来之前”的状态来对比。
    # 她只说“谢谢，我好多了”，模型却说“刚才你还绷着/绕着/替对方找理由”，
    # 这是为了显得看见变化而补出来的前情。
    _assumed_before = ("刚才" in clean) or _ASSUMED_BEFORE_RE.search(clean)
    if (_thanks
            and _assumed_before
            and not any(k in user_text for k in ("刚才", "刚刚"))):
        evidence = "刚才" if "刚才" in clean else _first_match(clean, _ASSUMED_BEFORE_RE)
        defects.append(Defect(
            "assumed_before",
            "回复编了一个她这一轮没给过的「来之前」状态——"
            "道谢时只说现在，不要替她补前情",
            evidence, fatal=True))
    return defects


def _check_shape(clean: str, schema: dict | None,
                 max_sent: int | None) -> list[Defect]:
    """形状：句数、字数、箭头笔记、括号补充。

    句数与字数是**软约束**（超了只是「形状可疑」，要问模型才算数），
    箭头与括号补充也是软伤。
    """
    defects: list[Defect] = []
    limit = max_sent if max_sent is not None else max_sentences(schema)
    char_limit = max_chars(schema)
    hard_len = max_sent is not None
    n = len(_sentences(clean))
    # 句数是**软约束**：超一点只是「形状可疑」，要问模型才算数。
    #
    # 为什么 +1 的容差：模型会把一句理解成一个逗号分句
    # （实测仅写「最多 2 句」时平均句数达 3.25 句）。
    #
    # 为什么不是硬伤：句数上限是**平均值口径**（文档 3.1.3：
    # 「验收口径为平均句数不超过上限」）。按条硬拦会把「重的时刻
    # 该多说几句」也拦掉——那正是「情感输出变模板」的一个来源。
    # 真正要拦的「失控」由下面的字数闸负责。
    if n > limit + 1:
        defects.append(Defect(
            "too_many_sentences",
            f"回复有 {n} 句，超出「最多 {limit} 句」的约定",
            "", fatal=False))
    if len(clean) > char_limit:
        defects.append(Defect(
            "too_long",
            f"回复 {len(clean)} 字，超出「最多 {char_limit} 字」的约定",
            "", fatal=hard_len))
    if _ARROW_RE.search(clean):
        defects.append(Defect(
            "arrow", "回复里出现了箭头式的笔记（像是写给自己的步骤）",
            _first_match(clean, _ARROW_RE), fatal=False))
    m = _ASIDE_RE.search(clean)
    if m:
        defects.append(Defect(
            "aside", "回复里有一段很长的括号补充（像是写给自己的备注）",
            m.group(0)[:40], fatal=False))
    return defects


def inspect(text: str, *, schema: dict | None = None,
            max_sent: int | None = None, instructions: str = "",
            field_name: str = "reply", user_text: str = "",
            status_texts=None) -> Verdict:
    """检查一段「给用户看的话」。

    返回的 Verdict：
      verdict.fatal        非空 -> 必须重写
      verdict.needs_review True  -> 交给模型复核

    user_text：用户这一轮说的话。
        **用户自己提过的词，不算模型在谈协议。**
        用户问「那个 memory_content 到底怎么填」，
        AI 回答里带这个词是正常的——那是回答用户的问题，
        不是把内部推演漏出来。
        没有这一条，AI 就没法谈自己的协议，一问就被闸门打回。

    判据本身分四组（见下面四个 _check_*）：
        结构类 / 协议与语域 / 越界行为 / 形状。
    拆开是因为这一层的判据越加越多，
    全部堆在一个函数里，改一条就要通读 250 行。
    """
    raw = str(text or "")
    defects: list[Defect] = []
    clean = strip_think(raw)
    # 道谢场景只判断「有没有编前情」，不套「文字游戏」这类为情绪倾诉设的规则。
    thanks = ("谢谢" in user_text) or ("好多了" in user_text)
    # 用户自己提过的词，不算「在谈协议」。
    user_low = str(user_text or "").lower()

    d, empty = _check_structure(raw, clean, schema, field_name, instructions,
                                status_texts, user_low)
    defects.extend(d)
    if empty:
        return Verdict(ok=False, text=clean, defects=defects)

    defects.extend(_check_voice(clean, schema, user_low))
    defects.extend(_check_overreach(clean, user_text, user_low, thanks))
    defects.extend(_check_shape(clean, schema, max_sent))

    fatal = [d for d in defects if d.fatal]
    return Verdict(ok=not fatal, text=clean, defects=defects)


def record_claim(reply: str, data: dict, schema: dict | None = None) -> Defect | None:
    """回复宣布了「已经记下」，而系统这一轮并没有真的记。

    两种说谎的情形（都判不合格）：

        1. **这一轮根本没有要记的东西**——worth_remembering 是 false。
           用户听到「记下了」，回头问「你还记得吗」，
           AI 只能说「没记」——那是「说记了、其实没记」，
           这个项目认定的最糟失败。
           （worth=true 但 memory_content 是空的，由 memory_contract
           那道闸管，不在这里重复报。）

        2. **还在等用户点头**——约定 / 计划 / 纪念日 / 事件
           都要先给用户看一张卡片。
           用户还没点头，AI 就说「记下了」，那是在骗他。

    只有一种情形是可以说「记下了」的：
        偏好与情绪——它们在这一轮直接写下去，
        写完这句话就是真的（前提是写盘没失败，
        那种情况编排层会另外留痕）。

    这是**结构判据**，不是语义判断：
        查的是几个固定的完成态用语，加上「这一轮到底有没有东西要记」
        这两个可算的事实。
    """
    if not reply or not isinstance(data, dict):
        return None
    hit = ""
    for ph in RECORD_CLAIM_PHRASES:
        if ph in reply:
            hit = ph
            break
    if not hit:
        return None

    if not data.get("worth_remembering"):
        return Defect(
            "record_claim",
            "回复里说「" + hit + "」，但这一轮**根本没有要记的东西**"
            "（worth_remembering 是 false）"
            "——用户会以为记住了，其实什么都没存。",
            hit, fatal=True)

    # 类型空 = 落盘时按「事件」处理 -> 也要等用户点头。
    ftype = str(data.get("memory_type") or "").strip() or "事件"
    if ftype in DIARY_TYPES:
        return Defect(
            "record_claim",
            "回复里说「" + hit + "」，但这条记忆还在等用户确认"
            "——说记下了而用户还没点头，那是在骗他。"
            "要么把这句去掉，要么改成征询的说法"
            "（要不要留着？）。",
            hit, fatal=True)
    return None

def memory_contract(data: dict, schema: dict | None) -> Defect | None:
    """检查「说记了」和「真的记了」是不是对得上。

    项目里认定的最糟失败：回复里说「我记下来了」，字段却是空的——
    用户以为记住了，其实系统什么都没存。比干脆不记更糟。

    这是结构判据，不靠词表：
        worth_remembering = true 而 memory_content 为空 -> 不成立。
    """
    if not schema or not isinstance(data, dict):
        return None
    props = schema.get("properties") or {}
    if not isinstance(props, dict):
        return None
    if "worth_remembering" not in props or "memory_content" not in props:
        return None
    if not data.get("worth_remembering"):
        return None
    if str(data.get("memory_content") or "").strip():
        return None
    return Defect(
        "memory_contract",
        "worth_remembering 是 true，但 memory_content 是空的——"
        "记忆是按 memory_content 保存的，空的等于没记",
        "", fatal=True)


def repair_message(defects: list[Defect], *, field_name: str = "reply",
                   max_sent: int = DEFAULT_MAX_SENTENCES,
                   max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """给模型的纠正说明。

    原则：**说清楚哪里不合格，但要它自己重写**。
    不给现成句子——现成句子会变成千篇一律的模板回复，
    而这个产品最不能有的就是模板味。
    """
    lines = ["刚才那次提交没通过检查："]
    for d in defects:
        if d.snippet:
            lines.append(f"- {d.detail}（命中片段：「{d.snippet}」）")
        else:
            lines.append(f"- {d.detail}")
    codes = {d.code for d in defects}
    if "memory_contract" in codes:
        lines.append("记忆那件事请二选一：把 memory_content 填成值得记的那句话，"
                     "或者把 worth_remembering 改成 false。")
    lines.append(
        f"{field_name} 字段里只放**你直接对用户说出口的话**"
        f"（最多 {max_sent} 句、{max_chars} 字，口语化）。"
        "不要放给自己的推演、计划、备注，也不要讨论字段本身或系统规则。")
    lines.append(
        f"请重新调用 submit：其它字段保持原样，只把 {field_name} "
        "改成可以直接发给用户的那句话。")
    return "\n".join(lines)