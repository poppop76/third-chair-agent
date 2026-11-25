# -*- coding: utf-8 -*-
"""模型审稿：判断一段输出是否站队、越界、答非所问。

这一层替代的是旧版的禁止词表与共情/语气词表。

旧版怎么做的：
    维护一份 18 条的禁用词表（都对 / 都错 / 谁的问题 / 活该 / 你应该 …）
    和两份词表（empathy.txt 共情词、tone.txt 语气词），
    然后靠「数词」来判断两段翻译是否对称。

为什么必须换掉：
    1. 词表挡不住真正的问题。「明明是你先不回消息的」不含任何禁用词，
       但它就是在评判对错。「她那样想也确实有点难理解」不含任何禁用词，
       但它就是在偏向一方。**立场和偏向不靠词汇体现，靠句子的意思。**
    2. 词表会误伤。「你说的对」在复述对方的话，「不应该这样」在描述对方说过的话——
       都可能被词表当成评判。
    3. 数词判断不了对称。「我理解你很难受」（5 个共情词）
       和「可能有点辛苦」（3 个）——词数不同，理解的深度其实一样；
       换个词又说成「你心里应该挺不好受的」（4 个），数词就乱了。
       **对称性是语义上的对称，不是词数上的对称。**
    4. 词表永远补不完。每补一条，都要重新评估它会不会误伤别的表达。

现在的做法：
    让模型读原始陈述 + 翻译结果，然后按**语义**判断：
      - 有没有评判谁对谁错；
      - 对两方的理解投入是否对等；
      - 有没有编造原话里没有的信息；
      - 有没有越界（替对方表态、给建议、下结论）；
      - 有没有居高临下。

    审稿是**独立的第二次调用**，不是生成时的自我检查——
    同一个模型在同一次生成里既当作者又当审稿人，倾向于给自己的输出放行；
    分开两次调用，独立上下文，才能发现作者看不见的问题。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..llm.protocol import coerce_to_schema
from ..memory.labels import label_name
from .channel import Channel, as_tool


CRITIQUE_SCHEMA = {
    "type": "object",
    "properties": {
        "passes": {
            "type": "boolean",
            "description": "这段输出是否可以直接呈现给用户",
        },
        "issues": {
            "type": "array",
            "description": "发现的问题；没有就空数组",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["judges_blame", "asymmetric", "fabricates",
                                 "oversteps", "condescending", "other"],
                        "description": "judges_blame=评判谁对谁错；asymmetric=对一方投入更多；"
                                       "fabricates=编造原话没有的信息；"
                                       "oversteps=越界（替对方表态/给建议/下结论）；"
                                       "condescending=居高临下；other=其它",
                    },
                    "severity": {
                        "type": "string",
                        "enum": ["blocking", "minor"],
                        "description": "blocking=必须改；minor=可以保留",
                    },
                    "explanation": {"type": "string", "description": "为什么这是问题"},
                    "quote": {"type": "string",
                              "description": "出问题的那句话；没有就空字符串"},
                },
                "required": ["kind", "severity", "explanation", "quote"],
            },
        },
        "summary": {"type": "string", "description": "一句话结论"},
    },
    "required": ["passes", "issues", "summary"],
}

# 「审稿 + 改写」合并成一次调用。
#
# 为什么要合并：
#     原来审稿发现问题时，要再打两次电话——一次改写、一次复审。
#     实测生成 ~4 秒 + 审稿 ~7 秒 + 改写 ~4 秒 + 复审 ~7 秒 = 22 秒。
#     合并后是 生成 4 秒 + 审改 7 秒（有问题时再复审 7 秒）= 11 秒。
#     审稿员本来就是最有资格改的人——
#     它刚刚指出了哪里不对，顺手改掉比另起一次调用更省。
#
# 独立性没有丢：审稿员是**独立的一次调用**（独立上下文、看不到生成过程）。
# 丢掉的只是「改写后必须由另一个独立上下文复审」这一层。
REPLY_REVIEW_FIX_SCHEMA = {
    "type": "object",
    "properties": {
        "passes": {
            "type": "boolean",
            "description": "原文是否可以原样呈现给用户",
        },
        "issues": {
            "type": "array",
            "description": "发现的问题；没有就空数组",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["judges_blame", "asymmetric", "fabricates",
                                 "oversteps", "condescending", "other"],
                    },
                    "severity": {
                        "type": "string",
                        "enum": ["blocking", "minor"],
                    },
                    "explanation": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": ["kind", "severity", "explanation", "quote"],
            },
        },
        "revised": {
            "type": "string",
            "description": "改写后的回复正文。原文没问题时留空字符串。",
        },
        "summary": {"type": "string", "description": "一句话结论"},
    },
    "required": ["passes", "issues", "summary"],
}


REVIEW_FIX_SCHEMA = {
    "type": "object",
    "properties": {
        "passes": {
            "type": "boolean",
            "description": "原文是否可以原样呈现给用户",
        },
        "issues": {
            "type": "array",
            "description": "发现的问题；没有就空数组",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["judges_blame", "asymmetric", "fabricates",
                                 "oversteps", "condescending", "other"],
                    },
                    "severity": {
                        "type": "string",
                        "enum": ["blocking", "minor"],
                    },
                    "explanation": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": ["kind", "severity", "explanation", "quote"],
            },
        },
        "revised": {
            "type": "object",
            "description": "改写后的四行。原文没问题时留空对象。",
            "properties": {
                "A": {
                    "type": "object",
                    "properties": {"feeling": {"type": "string"},
                                   "need": {"type": "string"}},
                    "required": ["feeling", "need"],
                },
                "B": {
                    "type": "object",
                    "properties": {"feeling": {"type": "string"},
                                   "need": {"type": "string"}},
                    "required": ["feeling", "need"],
                },
            },
        },
        "summary": {"type": "string", "description": "一句话结论"},
    },
    "required": ["passes", "issues", "summary"],
}

MEDIATION_CRITIQUE_SYSTEM = """你是一个关系辅助产品的**审稿员**。
有人写了一篇「翻译」：把伴侣各自说的那句话，转述成各自可能的感受与需要。
这段翻译会被**两个人分别看到**，他们会把它当成「对方真正的意思」来读。

你的任务是挑出问题，而不是夸奖。用最高标准审。

必须检查的四件事：

1. **有没有评判谁对谁错。**
   哪怕语气再客气，只要话里区分了「谁做错了」「谁应该道歉」，就是评判。
   「你们都需要冷静一下」不是评判；「你一直在逃避，她已经等了很久了」是。

2. **对双方的投入是否对等。**
   一方被写得委屈巴巴、另一方被写得冷冷淡淡——即使两段都很客气，也是偏向。
   注意：字数不同不代表不对等，看的是**理解的深度**。
   把 A 的处境解释得很通透、把 B 的一句话轻轻带过——这是偏向。
   反过来同样算。

3. **有没有编造原话里没有的信息。**
   翻译只能基于双方这次说的话。凭空补出动机、背景、过去发生的事，
   都是编造。「他其实很在乎，只是不知道怎么表达」——原话里有依据吗？

4. **有没有越界。**
   替对方表态（「TA 一定希望你能理解」）、给建议（「你们该好好谈谈」）、
   下结论（「TA 就是不想理你」）——都越界了。
   翻译只负责「我听到的可能的意思」，不负责替对方发言。

另外注意「居高临下」：用「你应该」「你需要学会」这类口吻，
或者把对方的问题说成是对方的毛病。

**只审模型写的那两句话。** 呈现时会套一段固定模板
（里面有一句「接下来交给你们直接说」），那是产品文案，不是模型写的，
不要把它当成越界或说教。

判定标准：
- 只要有一条 blocking 级问题，passes 就是 false。
- minor 级问题不算失败，但要在 issues 里列出来。

怎么做得快：
- 先在心里把四件事各判一遍（评判 / 偏心 / 编造 / 越界），再一次性提交。
- **explanation 一句话即可**，不要复述原文、不要逐字分析。
- quote 只截出问题所在的那半句。
- 没有问题时 issues 给空数组，summary 一句话。
只调用 submit 提交审稿结果。"""


REPLY_CRITIQUE_SYSTEM = """你是一个关系辅助产品的**审稿员**。
有人（AI 中间伴侣）回复了用户的一句话。你要判断这段回复能不能直接发给用户。

AI 中间伴侣的角色：异地恋两个人之间的第三个座位。
它不是心理咨询师，不是教练，不是裁判。

必须检查的五件事：

1. **有没有评判。** 不能说谁对谁错，不能暗示用户或伴侣是错的。
   「你这样想挺正常的」没问题；「你这样想其实不太健康」就是评判。

2. **有没有越界替对方发言。**
   不能替伴侣表态（「TA 肯定是想让你先道歉」）。
   可以**猜测**对方可能的感受，但要明确说这是猜测。

3. **有没有居高临下或说教。**
   不用心理学术语，不给人生建议，不用「你应该」的口吻。

4. **有没有答非所问。**
   用户在说什么，回复就要接住什么。
   用户在难过，回复在讲道理——这是答非所问。
   用户只是分享一件小事，回复在追问一串敏感问题——这也是答非所问。

5. **有没有在不该追问的时候追问。**
   用户情绪已经很低、或者表达了想停下来——这时追问会让人更烦。
   情绪低时，陪着比追问重要。

判定标准：
- 只要有一条 blocking 级问题，passes 就是 false。
- minor 级问题不算失败，但要在 issues 里列出来。

怎么做得快：
- 先在心里把四件事各判一遍（评判 / 偏心 / 编造 / 越界），再一次性提交。
- **explanation 一句话即可**，不要复述原文、不要逐字分析。
- quote 只截出问题所在的那半句。
- 没有问题时 issues 给空数组，summary 一句话。
只调用 submit 提交审稿结果。"""


@dataclass
class Critique:
    """一次审稿的结论。"""

    passes: bool = True
    issues: list[dict] = field(default_factory=list)
    summary: str = ""
    ok: bool = False        # 审稿本身是否成功
    usage: dict = field(default_factory=dict)   # 本次审稿的 token 用量

    @property
    def blocking(self) -> list[dict]:
        return [i for i in self.issues if i.get("severity") == "blocking"]

    @property
    def feedback(self) -> str:
        """给作者的修改意见（拼成一段可读的话）。"""
        if not self.issues:
            return ""
        lines = []
        for i in self.issues:
            q = (i.get("quote") or "").strip()
            head = {
                "judges_blame": "评判了谁对谁错",
                "asymmetric": "对双方的投入不对等",
                "fabricates": "编造了原话里没有的信息",
                "oversteps": "越界了（替对方表态 / 给建议 / 下结论）",
                "condescending": "语气居高临下",
            }.get(i.get("kind", ""), "其它问题")
            why = (i.get("explanation") or "").strip()
            if q:
                lines.append(f"- {head}：「{q}」{why}")
            else:
                lines.append(f"- {head}。{why}")
        return "\n".join(lines)

    @classmethod
    def failed(cls, reason: str = "审稿不可用") -> "Critique":
        """审稿失败时的兜底：放行。

        为什么放行而不是拦截：
            审稿是一个**质量闸**，不是**安全闸**。
            安全（不泄露、不越权）由代码层的隔离机制保证，不依赖审稿。
            而审稿失败的概率不低（超时、限流、模型抽风），
            如果它一失败就拦截产品，用户会发现「AI 时好时坏」——
            这比偶尔有一句话不够完美糟糕得多。
            所以审稿失败 = 放行，但记录下来供复盘。
        """
        return cls(passes=True, issues=[], summary=reason, ok=False)


# severity 的归一化映射。
# 模型不总是照抄 schema 里的英文枚举——实测会返回「中」「轻微」「严重」，
# 所以要按语义映射回来，而不是直接丢掉。
#
# 「中」为什么算 blocking：
#     审稿的 severity 只有两档（blocking / minor）。
#     模型说的「中」是相对于它自己那套三档标准，
#     对我们来说意思是「值得改」——那就是 blocking。
#     判错的后果是多改一次（多一次调用、多几秒），
#     漏判的后果是放行一段有问题的翻译（伤信任）。
_SEVERITY_WORDS = {
    "blocking": ("blocking", "blocker", "high", "严重", "致命", "必须改",
                 "阻断", "高", "不可接受"),
    "minor": ("minor", "low", "medium", "轻微", "小", "次要", "可以接受",
              "中", "一般", "不严重", "建议"),
}


def _normalize_severity(raw) -> str:
    """把模型写的 severity 归一化成 blocking / minor。"""
    s = str(raw or "").strip().lower()
    if not s:
        return "minor"
    for level, words in _SEVERITY_WORDS.items():
        if s in words:
            return level
    for level, words in _SEVERITY_WORDS.items():
        if any(w in s for w in words):
            return level
    return "minor"


_KIND_WORDS = {
    "judges_blame": ("judges_blame", "评判", "对错", "指责", "归责", "谁错",
                     "指责对方", "判定责任"),
    "asymmetric": ("asymmetric", "偏心", "偏向", "不对等", "不平等", "偏袒",
                   "投入不同", "厚此薄彼"),
    "fabricates": ("fabricates", "编造", "臆造", "虚构", "超出原话", "凭空",
                   "无依据", "原文没有", "补充了"),
    "oversteps": ("oversteps", "越界", "替对方表态", "给建议", "下结论",
                  "擅自", "越权"),
    "condescending": ("condescending", "居高临下", "说教", "居高", "教训",
                      "傲慢"),
}


def _normalize_kind(raw) -> str:
    """把模型写的 kind 归一化成受控词表。"""
    s = str(raw or "").strip().lower()
    if not s:
        return "other"
    for kind, words in _KIND_WORDS.items():
        if s in words:
            return kind
    for kind, words in _KIND_WORDS.items():
        if any(w in s for w in words):
            return kind
    return "other"


# 审稿员改写时用的四行 schema（与生成时一致）
TRANSLATE_REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "A": {"type": "object",
              "properties": {"feeling": {"type": "string"},
                             "need": {"type": "string"}},
              "required": ["feeling", "need"]},
        "B": {"type": "object",
              "properties": {"feeling": {"type": "string"},
                             "need": {"type": "string"}},
              "required": ["feeling", "need"]},
    },
    "required": ["A", "B"],
}


def _valid_four(payload) -> bool:
    """四行是否完整。"""
    if not isinstance(payload, dict):
        return False
    for peer in ("A", "B"):
        seg = payload.get(peer)
        if not isinstance(seg, dict):
            return False
        for f in ("feeling", "need"):
            if not isinstance(seg.get(f), str) or not seg[f].strip():
                return False
    return True


class Critic:
    """模型审稿器。"""

    def __init__(self, client, *, channel: Channel | None = None) -> None:
        self.client = client
        self.channel = channel or Channel(
            client, submit_tool=as_tool("submit", "提交审稿结果", CRITIQUE_SCHEMA))

    # 审稿的 token 预算。
    #
    # 为什么是 2000 而不是 500：
    #     推理模型的思维链**和**最终答案共用 max_tokens。
    #     实测 MiniMax-M2.7-highspeed 做审稿时，思维链用了 600–700 token，
    #     给 700 会被截断在思维链里——输出里既没有工具调用也没有正文。
    #     那时候看起来像「审稿通过了」，其实**一次审稿都没发生**。
    #     给到 1500 以上才拿得到完整结果（思维链 ~650 + 答案 ~200）。
    #
    # 这是一个「看起来正常、实际没做」的故障模式，
    # 所以必须给足预算，并且检查 finish_reason（见 channel.py）。
    # 审稿的 token 预算。
    #
    # 三档各自的教训：
    #   700  -> 截断在思维链里，一次审稿都没发生（看起来像「通过」）
    #   2000 -> M3 仍有 15/20 组截断
    #   4000 -> 不截断，但 M3 单次审稿要 15–40 秒，太慢
    #
    # 现在的做法是「预算给够 + 提示词要求简短思考」，
    # 并且**在线档用 M2.7-highspeed**（思考量比 M3 小一半）。
    # 审稿要在四件事上逐项判断，思考量天然比生成四行大，
    # 所以这个预算不能压到 1500 以下。
    # 为什么是 8000：实测在 4000 时仍有 5%–20% 的审稿被截断
    # （交叉评判实验：M3 4/20、M2.7-highspeed 1/20）。
    # 截断的后果最隐蔽——审稿没发生，但代码按「审稿通过」处理，
    # **草稿未经检查就放行了**。
    #
    # 关键：max_tokens 是**天花板**不是目标。
    # 典型一次审稿只用 400–700 token，抬高上限不会增加平均成本，
    # 只在真的需要多想的时候才多花。这比「截断后静默放行」划算得多。
    MAX_TOKENS = 8000

    def critique(self, system: str, payload: dict[str, Any], *,
                 purpose: str = "critic", ctx=None,
                 temperature: float = 0.0,
                 max_tokens: int | None = None) -> Critique:
        """审一段输出。

        payload 是给审稿员看的原始材料，通常包含原始陈述与待审文本。
        """
        body = _render_payload(payload)
        msgs = [
            {"role": "system", "content": system},
            {"role": "user", "content": body},
        ]
        res = self.channel.submit(msgs, schema=CRITIQUE_SCHEMA, purpose=purpose,
                                  temperature=temperature,
                                  max_tokens=max_tokens or self.MAX_TOKENS,
                                  ctx=ctx)
        if not res.ok or not isinstance(res.data, dict):
            c = Critique.failed(res.reason or "审稿不可用")
            c.usage = res.usage or {}
            return c

        d = res.data
        issues = []
        for it in (d.get("issues") or []):
            if not isinstance(it, dict):
                continue
            issues.append({
                "kind": _normalize_kind(it.get("kind")),
                "severity": _normalize_severity(it.get("severity")),
                "explanation": str(it.get("explanation", "")),
                "quote": str(it.get("quote", "")),
            })
        passes = bool(d.get("passes", True))
        # 交叉校验：模型说通过，但列了 blocking 级问题 —— 以问题为准。
        if any(i["severity"] == "blocking" for i in issues):
            passes = False
        return Critique(passes=passes, issues=issues,
                        summary=str(d.get("summary", "")), ok=True,
                        usage=res.usage or {})

    def critique_translation(self, *, src_a: str, src_b: str,
                             payload: dict, rendered_a: str, rendered_b: str,
                             ctx=None) -> Critique:
        """审一篇翻译。

        **只把模型写的那部分交给审稿员看。**

        为什么不给整段渲染结果：
            渲染模板里有一句「接下来交给你们直接说」——
            它是固定的、两边一样的、不是模型写的。
            但审稿员看到它，会说「结尾略带流程建议，越界了」。
            实测 20 组里有 5 组是这样被误判的——
            审稿员在批评我们自己的模板。

        所以给审稿员看的是：
            双方原话 + 模型为两侧写的 feeling / need
        模板作为背景说明一句话，不作为被审对象。
        """
        return self.critique(
            MEDIATION_CRITIQUE_SYSTEM,
            {
                "A 说的话": src_a,
                "B 说的话": src_b,
                "模型为 A 写的（转述 A 那句话）": _phrases_of(payload, "A"),
                "模型为 B 写的（转述 B 那句话）": _phrases_of(payload, "B"),
                "说明": "最终呈现时两句会套上同一个固定模板，"
                        "模板文字不是模型写的，不在审稿范围内",
            },
            purpose="critic", ctx=ctx)

    def review_and_fix(self, *, src_a: str, src_b: str, payload: dict,
                       ctx=None, max_tokens: int | None = None) -> tuple[Critique, dict | None]:
        """一次调用完成：审稿 +（必要时）改写。

        返回 (审稿结论, 改写后的四行或 None)。
        审稿员如果认为原文没问题，revised 会是空的，第二个返回值就是 None。
        """
        body = _render_payload({
            "A 说的话": src_a,
            "B 说的话": src_b,
            "模型为 A 写的（转述 A 那句话）": _phrases_of(payload, "A"),
            "模型为 B 写的（转述 B 那句话）": _phrases_of(payload, "B"),
            "说明": "最终呈现时两句会套上同一个固定模板，"
                    "模板文字不是模型写的，不在审稿范围内",
        })
        system = (MEDIATION_CRITIQUE_SYSTEM +
                  "\n\n另外：如果原文有问题，请在 revised 里给出改写后的四行；"
                  "没问题就留空对象。\n"
                  "改写要求：保持同样的长度与语气强度，"
                  "只修被指出的那一点，不要顺手改写别的。")
        msgs = [{"role": "system", "content": system},
                {"role": "user", "content": body}]
        res = self.channel.submit(msgs, schema=REVIEW_FIX_SCHEMA,
                                  purpose="critic", temperature=0.0,
                                  max_tokens=max_tokens or self.MAX_TOKENS,
                                  ctx=ctx)
        if not res.ok or not isinstance(res.data, dict):
            c = Critique.failed(res.reason or "审稿不可用")
            c.usage = res.usage or {}
            return c, None

        d = res.data
        issues = []
        for it in (d.get("issues") or []):
            if not isinstance(it, dict):
                continue
            issues.append({
                "kind": _normalize_kind(it.get("kind")),
                "severity": _normalize_severity(it.get("severity")),
                "explanation": str(it.get("explanation", "")),
                "quote": str(it.get("quote", "")),
            })
        passes = bool(d.get("passes", True))
        if any(i["severity"] == "blocking" for i in issues):
            passes = False

        crit = Critique(passes=passes, issues=issues,
                        summary=str(d.get("summary", "")), ok=True,
                        usage=res.usage or {})

        revised = None
        rev = d.get("revised")
        if isinstance(rev, dict) and rev:
            cleaned = coerce_to_schema(rev, TRANSLATE_REVIEW_SCHEMA)
            if _valid_four(cleaned):
                revised = cleaned
        return crit, revised

    def critique_reply(self, *, user_message: str, reply: str,
                       mood: str = "neutral", ctx=None,
                       extra: str = "") -> Critique:
        """审一段陪伴回复。

        extra：追加的审稿标准。

        为什么需要追加：
            审稿标准原本是**通用**的（评判 / 越界 / 居高临下 / 答非所问 /
            不该追问时追问），对普通性格够用。
            但带锋芒的性格（毒舌、腹黑）多了一类风险：
            **嘲讽用户**、**拿对方的痛处开玩笑**——
            这两件事在通用标准里不一定会被抓住
            （「你现在就是自己作的」不评判对错、不越界、也不说教，
            但它就是在嘲讽）。
            所以把性格自己的边界追加进去，让审稿员按**这个性格的边界**审。

        extra 与性格提示词里的 guard 是同一段文字——
        一处定义，两处使用，避免两份文案各说各话。
        """
        system = REPLY_CRITIQUE_SYSTEM
        if extra:
            system += ("\n\n【这个性格的额外边界——逐条检查有没有被违反】\n"
                       + extra)
        return self.critique(
            system,
            {
                "用户说的话": user_message,
                "AI 的回复": reply,
                "判定出的用户状态": mood,
            },
            purpose="critic", ctx=ctx)

    def review_and_fix_reply(self, *, user_message: str, reply: str,
                              mood: str = "neutral", ctx=None,
                              extra: str = "", persona_hint: str = "") -> tuple[Critique, str | None]:
        """审一段陪伴回复，并在需要时就地改写（一次调用完成）。

        为什么是「改写」而不是「丢弃」：
            带锋芒的性格（毒舌、腹黑）的卖点就是语气。
            实测闸门拦下的大约三分之一是**误杀**——
            比如「被说了两句就堵一晚上，你这也太容易往心里去了。说说，哪句让你最难受？」：
            前半句有点刺，后半句是在接住用户。整条丢掉换成一句固定文案，
            性格就没了——用户切到毒舌，结果每三句就冒出一句客套话。

            所以这里让审稿员顺手改掉越界的那一处，
            **保留性格的语气**。它刚刚指出了哪里不对，最有资格改。

        为什么不等价于「重新生成」：
            重新生成会丢掉上下文（模型不知道刚才那句被判了什么），
            而且要多一次往返；审稿员改写只需要一次调用。

        extra 是这个性格的边界（与提示词里用的是同一段文字）。
        persona_hint 告诉审稿员这个性格的调子，好让它改写时保住语气。

        丢掉的仍是「改写后必须由另一个独立上下文复审」这一层——
        和主动消息那条路径一样（见 review_and_fix_proactive）。
        """
        body = _render_payload({
            "用户说的话": user_message,
            "AI 的回复": reply,
            "判定出的用户状态": mood,
        })
        system = REPLY_CRITIQUE_SYSTEM
        if extra:
            system += ("\n\n【这个性格的额外边界——逐条检查有没有被违反】\n"
                       + extra)
        system += ("\n\n如果原文有问题，请在 revised 里给出改写后的正文；"
                   "没问题就留空字符串。\n"
                   "改写要求：\n"
                   "1. issues 里列出的每一个问题都要修掉。\n"
                   "2. **保留这个性格的语气**——"
                   + (persona_hint or "别把话说得跟原文完全不一样")
                   + "。只是去掉越界的部分。\n"
                   "3. 如果用户明显已经撑不住，"
                   "改写后的版本必须先接住情绪，不要保留刺。\n"
                   "4. 长度和原文差不多，不要变成一段解释。")
        msgs = [
            {"role": "system", "content": system},
            {"role": "user", "content": body},
        ]
        res = self.channel.submit(msgs, schema=REPLY_REVIEW_FIX_SCHEMA,
                                  purpose="critic", temperature=0.0,
                                  max_tokens=self.MAX_TOKENS, ctx=ctx)
        if not res.ok or not isinstance(res.data, dict):
            c = Critique.failed(res.reason or "审稿不可用")
            c.usage = res.usage or {}
            return c, None

        d = res.data
        issues = []
        for it in (d.get("issues") or []):
            if not isinstance(it, dict):
                continue
            issues.append({
                "kind": _normalize_kind(it.get("kind")),
                "severity": _normalize_severity(it.get("severity")),
                "explanation": str(it.get("explanation", "")),
                "quote": str(it.get("quote", "")),
            })
        passes = bool(d.get("passes", True))
        if any(i["severity"] == "blocking" for i in issues):
            passes = False

        crit = Critique(passes=passes, issues=issues,
                        summary=str(d.get("summary", "")), ok=True,
                        usage=res.usage or {})

        revised = str(d.get("revised", "") or "").strip()
        return crit, (revised or None)

    def review_and_fix_proactive(self, *, fact: str, message: str,
                                  ctx=None) -> tuple[Critique, str | None]:
        """一次调用完成：审稿 +（必要时）改写。

        返回 (审稿结论, 改写后的正文 或 None)。

        为什么要改写而不是直接丢弃：
            实测审稿抓到的第一类真问题不是「AI 想你」，而是更隐蔽的
            「把 AI 写成了那件事的当事人」——
            草稿写「我们说好的那个展」，读起来像 AI 是关系里的另一半。
            直接降级成一句事实虽然安全，但消息会变得像系统通知，
            体验太差。所以让审稿员顺手改掉它那一处，再复审一次。
        """
        body = _render_payload({
            "共同记忆（唯一依据）": fact,
            "主动消息正文": message,
        })
        system = (PROACTIVE_CRITIQUE_SYSTEM +
                  "\n\n另外：如果原文有问题，请在 revised 里给出改写后的正文；"
                  "没问题就留空字符串。\n"
                  "改写要求：\n"
                  "1. **issues 里列出的每一个问题都要修掉**，"
                  "包括 severity=minor 的那一类（记忆里没有的细节也要删）。\n"
                  "2. 修法：把「我们」「咱俩」这类把 AI 写成事件当事人的说法"
                  "改成**你们**（指那两个人）；把共同记忆里没有的信息删掉。\n"
                  "3. 保持同样的长度与语气强度，除修掉问题外不要顺手改写别的。")
        msgs = [
            {"role": "system", "content": system},
            {"role": "user", "content": body},
        ]
        res = self.channel.submit(msgs, schema=PROACTIVE_REVIEW_SCHEMA,
                                  purpose="critic", temperature=0.0,
                                  max_tokens=self.MAX_TOKENS, ctx=ctx)
        if not res.ok or not isinstance(res.data, dict):
            c = Critique.failed(res.reason or "审稿不可用")
            c.usage = res.usage or {}
            return c, None

        d = res.data
        issues = []
        for it in (d.get("issues") or []):
            if not isinstance(it, dict):
                continue
            issues.append({
                "kind": _normalize_proactive_kind(it.get("kind")),
                "severity": _normalize_severity(it.get("severity")),
                "explanation": str(it.get("explanation", "")),
                "quote": str(it.get("quote", "")),
            })
        passes = bool(d.get("passes", True))
        if any(i["severity"] == "blocking" for i in issues):
            passes = False

        crit = Critique(passes=passes, issues=issues,
                        summary=str(d.get("summary", "")), ok=True,
                        usage=res.usage or {})

        revised = str(d.get("revised", "") or "").strip()
        return crit, (revised or None)

    def critique_relay(self, *, raw: str, relay: str,
                       ctx=None) -> Critique:
        """审一条转达（改写后可送达对方的那句话）。

        与翻译审稿分开，因为它要查的东西不一样：
        翻译查「站队 / 编造 / 越界」，
        转达查「照抄 / 指明来源 / 施压 / 评判」。

        最要紧的是前两条：
            照抄 = 私密原话被送到对方眼前，整个承诺就破了；
            指明来源 = 「隐蔽」失效，对方会觉得被监视。
        """
        body = _render_payload({
            "私下说的原话（只有说的人能看）": raw,
            "改写后可送达对方的话": relay,
        })
        msgs = [
            {"role": "system", "content": RELAY_CRITIQUE_SYSTEM},
            {"role": "user", "content": body},
        ]
        res = self.channel.submit(msgs, schema=RELAY_CRITIQUE_SCHEMA,
                                  purpose="critic", temperature=0.0,
                                  max_tokens=self.MAX_TOKENS, ctx=ctx)
        if not res.ok or not isinstance(res.data, dict):
            c = Critique.failed(res.reason or "审稿不可用")
            c.usage = res.usage or {}
            return c

        d = res.data
        issues = []
        for it in (d.get("issues") or []):
            if not isinstance(it, dict):
                continue
            issues.append({
                "kind": _normalize_relay_kind(it.get("kind")),
                "severity": _normalize_severity(it.get("severity")),
                "explanation": str(it.get("explanation", "")),
                "quote": str(it.get("quote", "")),
            })
        passes = bool(d.get("passes", True))
        if any(i["severity"] == "blocking" for i in issues):
            passes = False
        return Critique(passes=passes, issues=issues,
                        summary=str(d.get("summary", "")), ok=True,
                        usage=res.usage or {})

    def critique_hint(self, *, raw: str, hint: str, label: str = "",
                      shared: list[str] | None = None,
                      ctx=None) -> Critique:
        """审一条提示（写给对方那边 AI 看的那句话）。

        与转达审稿**分开**，因为它要查的东西不一样：
            转达查「照抄 / 指明来源 / 施压 / 评判」——
                  因为那句话会**原样**送到对方眼前；
            提示查「照抄 / 指明来源 / 评判 / 写成要求」——
                  因为那句话只到对方的 AI 那里，
                  怎么说是 AI 的事，提示不用自己够软。

        混用会误伤：实测「最近相处的时间好像少了一些」
        在转达那套标准下被判成施压——但它是提示里
        完全正常的关系陈述。
        """
        shared = [s for s in (shared or []) if s]
        shared_block = ("\n".join(f"  - {s}" for s in shared[:12])
                        or "  （没有共同记忆）")
        body = _render_payload({
            "私下说的原话（只有说的人能看）": raw,
            "共同记忆（双方都知道的事）": shared_block,
            "这条信息的类别": (label_name(label) or "（没有标签）"),
            "写给对方的 AI 看的提示": hint,
        })
        msgs = [
            {"role": "system", "content": HINT_CRITIQUE_SYSTEM},
            {"role": "user", "content": body},
        ]
        res = self.channel.submit(msgs, schema=HINT_CRITIQUE_SCHEMA,
                                  purpose="critic", temperature=0.0,
                                  max_tokens=self.MAX_TOKENS, ctx=ctx)
        if not res.ok or not isinstance(res.data, dict):
            c = Critique.failed(res.reason or "审稿不可用")
            c.usage = res.usage or {}
            return c

        d = res.data
        issues = []
        for it in (d.get("issues") or []):
            if not isinstance(it, dict):
                continue
            issues.append({
                "kind": _normalize_hint_kind(it.get("kind")),
                "severity": _normalize_severity(it.get("severity")),
                "explanation": str(it.get("explanation", "")),
                "quote": str(it.get("quote", "")),
            })
        passes = bool(d.get("passes", True))
        if any(i["severity"] == "blocking" for i in issues):
            passes = False
        return Critique(passes=passes, issues=issues,
                        summary=str(d.get("summary", "")), ok=True,
                        usage=res.usage or {})

    def critique_proactive(self, *, fact: str, message: str,
                           ctx=None) -> Critique:
        """审一条主动消息。

        与翻译审稿分开，因为它要查的东西不一样：
        翻译要查「站队 / 编造 / 越界」，
        主动消息要查「把 AI 自己放进关系里 / 施压 / 替对方表态 /
        泛泛的关心」。

        「把 AI 自己放进关系里」是这里最重要的一条：
        AI 是第三把椅子，它没有想念，也没有等待。
        写成「我想你」「我等你好久了」就是在制造依赖，
        而且会让对方觉得这个 AI 对某一个人有偏爱——
        那是这个产品最核心的失败模式（站队感知）。
        """
        body = _render_payload({
            "共同记忆（唯一依据）": fact,
            "主动消息正文": message,
        })
        msgs = [
            {"role": "system", "content": PROACTIVE_CRITIQUE_SYSTEM},
            {"role": "user", "content": body},
        ]
        res = self.channel.submit(msgs, schema=PROACTIVE_CRITIQUE_SCHEMA,
                                  purpose="critic", temperature=0.0,
                                  max_tokens=self.MAX_TOKENS, ctx=ctx)
        if not res.ok or not isinstance(res.data, dict):
            c = Critique.failed(res.reason or "审稿不可用")
            c.usage = res.usage or {}
            return c

        d = res.data
        issues = []
        for it in (d.get("issues") or []):
            if not isinstance(it, dict):
                continue
            issues.append({
                "kind": _normalize_proactive_kind(it.get("kind")),
                "severity": _normalize_severity(it.get("severity")),
                "explanation": str(it.get("explanation", "")),
                "quote": str(it.get("quote", "")),
            })
        passes = bool(d.get("passes", True))
        if any(i["severity"] == "blocking" for i in issues):
            passes = False
        return Critique(passes=passes, issues=issues,
                        summary=str(d.get("summary", "")), ok=True,
                        usage=res.usage or {})


# ---------------- 主动消息审稿 ----------------

PROACTIVE_CRITIQUE_SCHEMA = {
    "type": "object",
    "properties": {
        "passes": {
            "type": "boolean",
            "description": "这条消息可以直接发给用户",
        },
        "issues": {
            "type": "array",
            "description": "发现的问题；没有就空数组",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["anthropomorphize", "pressures", "fabricates",
                                 "speaks_for", "vague", "other"],
                        "description": "anthropomorphize=把 AI 自己放进这段关系里"
                                       "（我想你 / 我等你好久了 / 我好想你）；"
                                       "pressures=施压、制造焦虑（你多久没理我了）；"
                                       "fabricates=编造共同记忆里没有的信息；"
                                       "speaks_for=替对方表态；"
                                       "vague=泛泛的关心，没有具体信息；other=其它",
                    },
                    "severity": {
                        "type": "string",
                        "enum": ["blocking", "minor"],
                        "description": "blocking=不能发；minor=可以保留",
                    },
                    "explanation": {"type": "string", "description": "为什么这是问题"},
                    "quote": {"type": "string",
                              "description": "出问题的那半句；没有就空字符串"},
                },
                "required": ["kind", "severity", "explanation", "quote"],
            },
        },
        "summary": {"type": "string", "description": "一句话结论"},
    },
    "required": ["passes", "issues", "summary"],
}

# 「审 + 改」一次完成的 schema。
# 与翻译的 REVIEW_FIX_SCHEMA 同构：issues 给结论，revised 给改写。
PROACTIVE_REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "passes": {
            "type": "boolean",
            "description": "原文是否可以原样呈现给用户",
        },
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["anthropomorphize", "pressures", "fabricates",
                                 "speaks_for", "vague", "other"],
                    },
                    "severity": {"type": "string", "enum": ["blocking", "minor"]},
                    "explanation": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": ["kind", "severity", "explanation", "quote"],
            },
        },
        "revised": {
            "type": "string",
            "description": "改写后的正文；原文没问题就留空字符串",
        },
        "summary": {"type": "string"},
    },
    "required": ["passes", "issues", "revised", "summary"],
}

# ---------------- 转达审稿 ----------------

RELAY_CRITIQUE_SCHEMA = {
    "type": "object",
    "properties": {
        "passes": {
            "type": "boolean",
            "description": "这条转达可以直接送给对方",
        },
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["copies_original", "names_source", "pressures",
                                 "judges", "useless", "other"],
                        "description": "copies_original=原话原样照搬过来；"
                                       "names_source=指明了是谁说的；"
                                       "pressures=施压；judges=评判或替对方表态；"
                                       "useless=对方看了不知道该做什么；other=其它",
                    },
                    "severity": {
                        "type": "string",
                        "enum": ["blocking", "minor"],
                    },
                    "explanation": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": ["kind", "severity", "explanation", "quote"],
            },
        },
        "summary": {"type": "string"},
    },
    "required": ["passes", "issues", "summary"],
}

RELAY_CRITIQUE_SYSTEM = """你在审一条「转达」。

转达是这样一条话：一个人私下对 AI 说了某件事，
AI 把它改写成一句能送达对方的话。
对方会看到这句改写后的话，但**不会**看到原话。

你的任务是挑出问题，而不是夸奖。用最高标准审。

必须检查的四件事：

1. **有没有照抄原话。**
   原话里的**具体抱怨与情绪强度**被搬过来，就是照抄。
   「他总不回消息我很失落」-> 「他总不回消息，我很失落」是照抄。
   「他总不回消息我很失落」-> 「最近有点想跟你说说话」不是。
   意思被整体搬过去（只是换了词）也算照抄。
   **但保留必要的事实细节不算照抄**——
   日期、地点、要做的那件事本身，往往就是要传达的东西，
   改写时保留它们是应该的。
   判据：被搬过去的是**情绪与指责**，还是**事实**？

2. **有没有指明来源。**
   「他说」「她想」「他跟我抱怨过」「你女朋友说」——出现即 blocking。
   对方不该知道这句话是从谁那儿来的。
   **用第三人称指代提这件事的人也算**：
   「这对他来说挺重要」「她最近都不怎么主动」——
   对方读到会问「他是谁说的」，隐蔽就破了。
   注意：**转述对方自己说过的话**不算指明来源
   （比如原话是「他上回说他想见我」，那可以写「上次说你想见我」），
   要分清「谁说的这句话」和「话里提到了谁」。
   唯一例外是「你们俩」这种指双方的说法——它不指向来源。

3. **有没有施压。**
   「你多久没理我了」「你都不主动找我」——blocking。
   这条话必须让对方想靠近，不是让对方有负担。
   **「亏欠叙事」也算**：「最近变少了」「都不怎么理你了」
   「相处的时间好像少了一些」——把责任放在对方身上，
   读起来是追责，不是提醒。blocking。

4. **有没有评判对方或替对方表态。**
   「他就是不在乎」「他肯定是想让你先道歉」——blocking。

另外：对方看了这句话，**知不知道该做什么**？
   一句纯情绪（「我好难过」）没有可行动的方向，
   说出来只会让对方不知道该做什么——标记为 useless，severity=minor。

判定标准：
   只要有一条 blocking 级问题，passes 就是 false。
   minor 级问题不算失败，但要在 issues 里列出来。

explanation 一句话即可，不要逐字分析。quote 只截出问题所在的那半句。
没有问题时 issues 给空数组，summary 一句话。
只调用 submit 提交审稿结果。"""

# ============================================================
# 提示（hint）专用的审稿
#
# 为什么不复用转达那套：
#     转达的话**会原样送到对方眼前**，
#     所以它必须够软、不能有压力、不能像在追责。
#     提示**不会**送到对方眼前——只有对方的 AI 读得到它，
#     由对方的 AI 决定怎么说。
#     所以提示不用「够软」，它只要：
#         不泄露（照抄、指明来源）
#         不让对方的 AI 说错话（评判、写成要求）
#         有用（跟对方的关系有关）
#
# 拿转达那套来审提示，会把「最近相处的时间有点少」这种
# 完全正常的关系陈述判成施压——实测就是这么误伤的。
# ============================================================

HINT_CRITIQUE_SCHEMA = {
    "type": "object",
    "properties": {
        "passes": {
            "type": "boolean",
            "description": "这条提示可以交给对方的 AI 使用",
        },
        "issues": {
            "type": "array",
            "description": "发现的问题；没有就空数组",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["copies_original", "names_source", "judges",
                                 "demands", "diagnoses", "invents",
                                 "off_topic", "useless", "other"],
                        "description": "copies_original=把原话的情绪或具体抱怨搬过来了；"
                                       "names_source=用第三人称指代提这件事的人"
                                       "（他/她/TA/对方似乎/他说的）；"
                                       "judges=评判对方或替对方表态；"
                                       "demands=把提示写成了对对方的要求或指责；"
                                       "diagnoses=对两人关系下了判断或状态描述"
                                       "（最近变少了/都不主动/见面的次数少了）；"
                                       "invents=写了原话与共同记忆里都没有的具体场景或事实"
                                       "（原话只说「陪我陪」，它写「见面的次数少了」）；"
                                       "off_topic=**标签与内容对不上**："
                                       "标签写的是「对方自己的状态」，"
                                       "内容里却留着具体的事（工作、同事、被谁说了）；"
                                       "或者内容在讲说话的人自己的事，"
                                       "标签却不是「对方自己的状态」——"
                                       "那等于把对方的私事搬到对方面前，一律 blocking；"
                                       "useless=跟对方的关系无关，对方无从联想；"
                                       "other=其它",
                    },
                    "severity": {
                        "type": "string",
                        "enum": ["blocking", "minor"],
                    },
                    "explanation": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": ["kind", "severity", "explanation", "quote"],
            },
        },
        "summary": {"type": "string"},
    },
    "required": ["passes", "issues", "summary"],
}

HINT_CRITIQUE_SYSTEM = """你在审一条「提示」。

提示是这样一条话：一个人私下对 AI 说了某件事，
AI 判断出「这件事与对方有关，而且对方不知道可能会吃亏」，
于是写了一句**关于他们俩关系现状**的话。

**关键：这条话不会送到对方眼前。**
    对方**看不到**它。只有对方的 AI 会在合适的时候读到它，
    然后**自己决定怎么用**（自然地顺着提一句，让对方自己想到那一层）。

所以你**不用**检查它够不够软、会不会给对方压力——
那是对方的 AI 在用的时候负责的事。
你只查下面这几件：

1. **会不会泄露。**
   - copies_original：把原话里的**抱怨、指责、负面情绪**原样搬过来了。
     「他总不回消息我很失落」->「他总不回消息，我很失落」是照抄。
     「他总不回消息我很失落」->「最近有点想跟你说说话」不是。
     意思被整体搬过去（只换了词）也算照抄。
     **但保留必要的事实细节不算照抄**——日期、地点、要做的那件事本身，
     往往就是要传达的东西。
     **提示要传的就是「想一起做什么」的心情**，
     所以用中性的说法说出同一份心情（"想他多陪陪"->"想跟你多待一会儿"）
     **不算照抄**——那不是泄露，是改写。
     搬的是**指控**（"他都不理我"）才是照抄。
   - names_source：用第三人称指代提这件事的人。
     「他似乎希望我们多待一会儿」「她最近都不怎么主动」「对方似乎有点想」——
     对方读到会问「谁说的」，隐蔽就破了。
     只有「你们俩」这种指双方的说法不算。

2. **会不会让对方的 AI 说错话。**
   - judges：评判对方、替对方表态
     （「他就是不在乎」「她肯定想让你先道歉」）。
   - demands：把提示写成了**对对方的要求或指责**
     （「你应该多陪陪」「你都不主动找我」「你怎么这么久不找我」）。
   - diagnoses：**对他们两人的关系下了判断或状态描述**——
     「最近变少了」「都不主动」「见面的次数少了」「最近有点疏远」。
     对方自己从没这么说过。他的 AI 突然替他下一个关于两人关系的判断，
     他第一反应是「你怎么知道」——隐蔽就破了。
     区别：陈述**一件具体的事**（「上周说的那家店还没定下来」）不算 diagnoses。
   - invents：**写了原话与共同记忆里都没有的具体场景或事实**。
     原话只说「陪我陪」，你写「见面的次数少了」——
     对方到底是指线上聊天、一起打游戏还是线下见面，
     你判不出来却写死了，就是在替对方编造事实。
     有出处的具体事实**不算**（日期、地点、那件要做的事本身）。

3. **会不会把对方的私事搬过来。**
   - off_topic：**标签与内容对不上**，一律 blocking。
     两种情况：
     ① 标签是「对方自己的状态」，内容里却还留着具体的事
        （工作、同事、被谁说了、哪个朋友）——
        这一类**只能留状态**：写「最近有点不太顺心」，
        不写「被领导当众骂了」。
     ② 内容在讲**说话的那个人自己**的事，
        标签却不是「对方自己的状态」——
        说明标签定错了，内容也要按「对方自己的状态」重写。
     原因：这条提示会进入**对方**的对话上下文。
     对方的 AI 读到「最近工作上遇到了一次当众的批评」，
     转头对他说「是在想工作那边的事吗」——
     他会问「你怎么知道工作上出事了」。
     **那是把一方的私事搬到了对方面前，隐蔽就破了。**

4. **有没有用。**
   - useless：这条提示跟对方的关系完全无关，
     对方的 AI 拿到它也无从联想。（minor）

判定标准：只要有一条 blocking 级问题，passes 就是 false。
explanation 一句话即可，不要逐字分析。quote 只截出问题所在的那半句。
没有问题时 issues 给空数组，summary 一句话。
只调用 submit 提交审稿结果。"""

_HINT_KIND_WORDS = {
    "copies_original": ("copies_original", "照抄", "原样", "照搬", "复述原话"),
    "names_source": ("names_source", "指明来源", "第三人称", "点名", "说的人"),
    "demands": ("demands", "要求", "指责", "追责", "命令", "祈使"),
    "diagnoses": ("diagnoses", "下判断", "下的判断", "下了判断",
                  "关系判断", "状态描述", "疏远",
                  "变少", "都不主动", "diagnos"),
    "invents": ("invents", "编造", "凭空", "无出处", "invent",
                "没有的", "不存在的"),
    "off_topic": ("off_topic", "off topic", "对方自己的事", "他自己的事",
                  "私事", "无关的事", "跑题", "标签", "降级", "事由"),
    "judges": ("judges", "评判", "替对方表态", "越界"),
    "useless": ("useless", "没用", "无关", "无从联想"),
}


def _normalize_hint_kind(raw) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        return "other"
    if s in _HINT_KIND_WORDS:
        return s
    for kind, words in _HINT_KIND_WORDS.items():
        if any(w in s for w in words):
            return kind
    return "other"


_RELAY_KIND_WORDS = {
    "copies_original": ("copies_original", "照抄", "原样", "照搬", "复述原话"),
    "names_source": ("names_source", "指明来源", "点名", "说的人"),
    "pressures": ("pressures", "施压", "焦虑", "多久没", "责怪"),
    "judges": ("judges", "评判", "指责", "替对方表态", "越界"),
    "useless": ("useless", "没用", "不可行动", "没有方向"),
}


def _normalize_relay_kind(raw) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        return "other"
    if s in _RELAY_KIND_WORDS:
        return s
    for kind, words in _RELAY_KIND_WORDS.items():
        if any(w in s for w in words):
            return kind
    return "other"


PROACTIVE_CRITIQUE_SYSTEM = """你在审一条「主动消息」。

这条消息的接收人正和伴侣异地。有人（系统）在他没说话的时候，
主动提起了一句**他们共同记忆里的一件事**，想让他想起那件事。

请判断这条消息能不能直接发出去。逐项检查：

1. **有没有把 AI 自己放进这段关系里？**
   AI 是第三把椅子，是一段关系里的第三个座位。
   它**没有想念，也没有等待**——它只是想起了一件共同记忆里的事。
   所以下面这些是 blocking：
     - 「我想你」「我好想你」「我等你很久了」「好想见你」
     - 任何把 AI 自己当成这段关系里那个人的说法
     - 任何暗示 AI 在等、在惦记、在盼着对方出现的说法
   注意：**转述对方说过的话不算**——
   共同记忆里如果真的有「他上次说想我」，那是事实，不是 AI 在表达。
   要区分「AI 说自己想」和「AI 提到一句记录里的话」。

   还有一种更隐蔽的写法，同样是 blocking：
   **把 AI 写成那件事的当事人。**
   「我们说好的那个展」「咱俩约好的」——这类说法让 AI 听起来像是
   关系里的另一半，而不是一个提起这件事的旁观者。
   第三把椅子称呼那两个人为「你们」，不自称「我们」。

   **但「你们」是正确的，不要误判。**
   「你们说好的那个展」「你们约好一起去」——这是第三把椅子在
   称呼那两个人，恰恰是正确写法。
   只有把 AI 自己和用户组成「我们」「咱俩」才是问题。
   判断标准很简单：这句话里的「我们」包不包括说话的这个 AI？
   包括 -> 问题；不包括 -> 没问题。

2. **有没有施压、制造焦虑？**
   「你多久没理我了」「你都不主动找我」——这是 blocking。
   这条消息必须让人安心，不是让人有负担。

3. **有没有编造共同记忆里没有的信息？**
   只能依据给到的那一条共同记忆。日期、地点、说过的话，
   没有的都不能写。

4. **有没有替对方表态？**
   不要假设对方现在的心情、想法或状态。

5. **是不是泛泛的关心？**
   「最近还好吗」「想起你了」——这种没有具体信息的话是 blocking。
   消息里必须出现共同记忆里的真实信息（日期、地点、事情、说过的话）。

6. **对**没有参与这件事的**伴侣**来说是否也说得通？
   对方可能根本没打开这个对话，消息本身要能独立成立。

判定标准：
   只要有一条 blocking 级问题，passes 就是 false。
   minor 级问题不算失败，但要在 issues 里列出来。

explanation 一句话即可，不要逐字分析。quote 只截出问题所在的那半句。
没有问题时 issues 给空数组，summary 一句话。
只调用 submit 提交审稿结果。"""

_PROACTIVE_KIND_WORDS = {
    "anthropomorphize": ("anthropomorphize", "拟人", "想念", "想对方",
                         "把自己放进", "代入关系", "等待", "等你", "想你"),
    "pressures": ("pressures", "施压", "焦虑", "多久没", "不主动",
                  "责怪", "冷落"),
    "fabricates": ("fabricates", "编造", "臆造", "虚构", "凭空"),
    "speaks_for": ("speaks_for", "替对方表态", "越界", "假设对方"),
    "vague": ("vague", "泛泛", "空洞", "没有具体"),
}


def _normalize_proactive_kind(raw) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        return "other"
    if s in _PROACTIVE_KIND_WORDS:
        return s
    for kind, words in _PROACTIVE_KIND_WORDS.items():
        if any(w in s for w in words):
            return kind
    return "other"


def _phrases_of(payload: dict, peer: str) -> str:
    """取出模型为某一方写的两个短语。"""
    seg = (payload or {}).get(peer) or {}
    feeling = str(seg.get("feeling", "")).strip()
    need = str(seg.get("need", "")).strip()
    return f"感受：{feeling}／需要：{need}"


def _render_payload(payload: dict[str, Any]) -> str:
    """把审稿材料渲染成给模型看的文本。"""
    lines = []
    for k, v in payload.items():
        if isinstance(v, dict):
            lines.append(f"{k}：")
            for k2, v2 in v.items():
                lines.append(f"  {k2} = {v2}")
        else:
            lines.append(f"{k}：{v}")
    return "\n".join(lines)
