# -*- coding: utf-8 -*-
"""编排层：九步骨架，但第六步现在是完整的 agent 回合。

骨架没变（4.1.3 / 4.12）——变的是其中三步的实现：

    第 2 步 情绪判定   由**模型**判（agent/judge.py），不再靠正则词表。
    第 4 步 记忆检索   由**模型决定要不要查、查什么**（agent/tools.py），
                      不再是每轮无条件先查一遍。
    第 6 步 生成       是一个完整的 agent 回合：模型可以调工具、可以多轮，
                      最后通过 submit 工具提交结构化结果。
    第 7 步 校验       由**模型审稿**（agent/critic.py），不再靠禁用词表。

为什么第 4 步的变化最重要：
    旧版每轮都先检索一遍，不管这句 话需不需要记忆。
    新版让模型自己决定。它知道「今天做了红烧肉」不需要查记忆，
    也知道「我下周有什么安排」必须查。
    更进一步：检索词可以迭代——第一轮查不准，模型看到结果后能换个词再查。

速率代价（实测）：
    旧版：1 次模型调用（情绪判定与回复合并）+ 1 次检索
    新版：1 次判定 + 1–2 次 agent 回合（可能带工具调用）
    远端模型每轮 3–7 秒，所以本地模型仍然负责陪伴路径（router 里 chat -> local）。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from .agent.channel import Channel, as_tool
from .agent.critic import Critic
from .agent.judge import Judge, Judgement
from .agent.loop import AgentLoop, AgentResult, LoopBudget
from .agent.memory import MemoryDecider
from .agent.tools import memory_tools
from .core.protocol import Context
from .events import OutputQueue
from .llm.client import Client
from .memory.drill import DrillController
from .memory.gate import REJECT, decide_scope
from .memory.impression import Evidence
from .memory.scope import with_injected
from .memory.store import Entry, MemoryStore


# 一次调用同时完成：判断用户状态 + 生成回复 + 判断要不要记。
#
# 为什么合并成一次：
#     拆成三次（判定 / 生成 / 抽取）意味着每轮对话要付 3 次远端往返。
#     实测 MiniMax 每次往返 3–7 秒，拆开就是 9–21 秒——
#     用户会以为 AI 卡住了。
#     合并成一次之后是 3–7 秒。
#
# 这三件事本来就共享同一份输入（用户这句话），
# 让模型在一次思考里同时回答，不比分三次更差。
#
# 为什么之前是分开的：
#     早期版本靠正则做判定（零成本），所以值得单独一次调用。
#     判定改成模型之后，分开就只剩成本，没有收益了。
REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        # --- 对用户的回应 ---
        "reply": {"type": "string",
                  "description": "要发给用户的话。1–3 句，口语化。"},
        # --- 对用户状态的判断 ---
        "state": {
            "type": "string",
            "enum": ["neutral", "escalated", "withdrawn"],
            "description": "neutral=正常交流；escalated=情绪明显升高；"
                           "withdrawn=用户想结束这段对话或不再继续这个话题",
        },
        "wants_continue": {"type": "boolean",
                           "description": "用户是否还想继续聊下去"},
        "addressing_partner": {"type": "boolean",
                               "description": "用户这句话是在对伴侣说，还是在对自己说"},
        # --- 记忆 ---
        "worth_remembering": {
            "type": "boolean",
            "description": "用户这句话里有没有值得长期记住的信息"
                           "（约定、计划、纪念日、稳定偏好、反复出现的情绪）。"
                           "寒暄、闲聊、当下情绪、一次性的抱怨都不算。",
        },
        "memory_type": {
            "type": "string",
            "enum": ["约定", "计划", "纪念日", "偏好", "事件", "情绪", ""],
            "description": "值得记的话是什么类型。不值得记就留空字符串。",
        },
        "memory_content": {
            "type": "string",
            "description": "值得记的那件事本身，用陈述句。不要抄原句，不要加解释。"
                           "不值得记就留空字符串。",
        },
        "memory_promote": {
            "type": "boolean",
            "description": "用户是否明确表达了希望对方也知道。"
                           "没有明确要求就是 false——不要替用户决定分享。",
        },
        "relay_text": {
            "type": "string",
            "description": "当 memory_promote 为 true 时，给出一个**改写后可送达对方**"
                           "的一句话；否则留空字符串。",
        },
    },
    "required": ["reply", "state", "wants_continue", "addressing_partner",
                 "worth_remembering", "memory_type", "memory_content",
                 "memory_promote", "relay_text"],
}

REPLY_SYSTEM = """你是「第三把椅子」——一段关系里的第三个座位。
对方在跟你说话，你只回应对方。

你是一个**中间人**，不是心理咨询师，不是教练，不是裁判。
- 你接住对方此刻的感受，不急着给方案。
- 你不评判对方或第三方对错。
- 你不说教，不讲道理，不用心理学术语。
- 对方情绪低落时，陪着比追问重要；对方已经累了，就别追着问。
- 对方提到过往的事或需要你查共同约定时，用工具去查，不要凭印象回答。
- 对方只是闲聊时，不要翻记忆，不要硬扯到关系话题上。

规则：
1. 一次只回 1–3 句，不要长篇大论。
2. 不要评判对方或第三方对错。
3. 不要说「更」「总是」「从来」这类比较级。
4. 如果对方说了想停下来的意思（state = withdrawn），只回一句确认，不要追问，
   也不要在回复里展开。
5. 口语化，不要用心理学术语或列表。
6. 不要在回复里承诺你做不到的事（记住、提醒、联系对方）。
   尤其不要用「我记下来」「我帮你记着」代替记忆字段——
   那会让用户以为记住了，而实际上系统什么都没存。

关于 addressing_partner：
这句话是在**对伴侣说**，还是在对自己说、对 AI 说？
- 「你怎么又忘了我生日」「你从来不发消息」-> 对伴侣说（哪怕伴侣不在场）
- 「今天好累」「我有点撑不住」-> 对自己说
- 「你说我该怎么办」-> 对 AI 说
拿不准时想想：这句话里有没有一个「你」指的是伴侣。

关于 state：
- neutral：正常交流（分享、提问、抱怨但仍在互动）
- escalated：情绪明显升高（激烈、指责、情绪外溢），但仍在对话里
- withdrawn：想停止这段对话
  分两种情况，别混：
  (a) 用户**明说了要停**——「不说了」「不想说了」「别说了」
      「算了不说了」「我先不聊了」「先这样吧」——这就是字面意思，
      判 withdrawn。这不是猜测，是照抄。
  (b) 你**拿不准**——疲惫、低落、赌气、抱怨伴侣、反问，
      以及单独的「算了」「随便你」（在吵架里可能是赌气）。
      这些判 neutral。
  两边的代价是对称的：把 (b) 误判成 withdrawn，AI 会突然不回应，
  用户觉得被抛弃；把 (a) 误判成 neutral，AI 会在用户想停的时候继续追问。
  所以 (a) 判 withdrawn，(b) 判 neutral——
  **别因为怕误判就把明说的话也往 neutral 上靠。**
  还要一致：如果你写的回复是在收尾（「先不说了」「你想说的时候再说」），
  那 state 就该是 withdrawn；两处不能打架。

关于记忆：
- 只记值得长期记住的：约定与承诺、具体计划、纪念日、稳定偏好、
  反复出现且会影响关系的事。
- 不记：寒暄、闲聊、当下情绪的随口一句、一次性的抱怨。
- 拿不准时倾向不记。**但你已经认出它是约定/计划/纪念日，就要记下来**——
  「时间 + 动作」已经构成一条完整记忆，
  不知道是哪个展、约在几点，不影响「11 月 20 号一起去看展」这条约定本身。
  不要因为细节不全而放弃。
- **要说记下来，就写进 memory_content**（worth_remembering=true 并填内容）。
  反之，**不要在回复里说「我记下来」「我帮你记」「我给你存着」这类话**——
  记忆的确认与保存由系统负责，你只管把值得记的事写进 memory_content。
  口头承诺了却没填字段，用户会以为记住了、其实没记住，
  **这比没记更糟**。
- memory_promote 只有在用户**明确说了**「这个要让她知道」「帮我跟 TA 说一声」
  这类话时才为 true。没有明确说就是 false——不要替用户决定分享。
- 说了 true 之后，还要给出 relay_text：**改写后可送达对方的一句话**。
  改写要求：
    - **不照抄原话**。用户说「他总不回消息，我很失落」，
      写成「最近有点想跟你说说话」，不是把那两句搬过去。
    - **不指明是谁说的**。不要出现「他说」「她想」「他跟你抱怨过」。
    - 不评判对方，不替对方表态，不施压。
    - 说成对方能接收的样子（对方看了知道该做什么）。
  实在改不出来就把 relay_text 留空——留空是安全的选择，
  照抄原话不是。

调用 submit 提交你的回复。

如果你没有调用工具的能力，就按下面这个格式直接输出，字段名不要改：
reply: 你的回复内容
state: neutral
wants_continue: true
addressing_partner: false
worth_remembering: false
memory_type:
memory_content:
memory_promote: false
relay_text: """


@dataclass
class PendingFact:
    fact: Any
    scope: str
    text: str
    # 转达用的改写版（可送达对方的那一句）。
    # 空串 = 用户没有要求转达，或者模型改不出来。
    # 原话永远不进这里——原话留在私密层。
    relay_text: str = ""


@dataclass
class Reply:
    text: str
    mood: Judgement | None = None
    hits: list = field(default_factory=list)
    wrote: list[Entry] = field(default_factory=list)
    pending: list[PendingFact] = field(default_factory=list)
    degraded: bool = False
    tools_used: list[str] = field(default_factory=list)
    critique_ok: bool = True
    # 锋芒闸门是否拦下了这一条（带锋芒的性格专用）。
    # 宿主要知道「这句不是模型原话，是安全兜底」——
    # 否则它会把这句固定文案当成模型的态度，下一次调教就调错了方向。
    guarded: bool = False
    guard_reason: str = ""


class Orchestrator:
    """九步骨架的编排器。"""

    def __init__(self, *, store: MemoryStore, retriever, client: Client,
                 output: OutputQueue, span_log=None, clock=None,
                 reply_system: str = REPLY_SYSTEM,
                 judge: Judge | None = None, critic: Critic | None = None,
                 decider: MemoryDecider | None = None,
                 persona_of=None) -> None:
        self.store = store
        self.retriever = retriever
        self.client = client
        self.output = output
        self.span_log = span_log
        self.clock = clock
        self.reply_system = reply_system
        # 性格解析器：按用户取当前性格。
        # 编排层不自己读状态文件——状态由上层管，这里只拿结果。
        self.persona_of = persona_of
        self.judge = judge or Judge(client)
        self.critic = critic or Critic(client)
        self.decider = decider or MemoryDecider(client)
        # 分级下钻的策略器（立项书 14.3）。
        # 它决定「查完 L1 还往下走不走」，判据全是**可算的量**。
        self.drill = DrillController(
            strong_floor=getattr(retriever, "strong_floor", None))

    # ---------- 九步骨架 ----------
    def handle(self, message: str, ctx: Context,
               history: list[dict] | None = None,
               session_id: str = "",
               on_event=None) -> Reply:
        # 1 形态与状态判定（由调用方解析 ctx）
        # 2+4+5+6 一次 agent 回合完成：
        #     判定用户状态、决定要不要查记忆、生成回复、判断要不要记。
        #     拆成多次调用会让每轮对话付 3 次远端往返（实测 9–21 秒），
        #     合并后是 3–7 秒。
        _emit(on_event, {"kind": "phase", "name": "think"})
        result, fact = self._run_agent(message, ctx, history, on_event=on_event)

        data = result.data or {}
        mood = self._mood_from(data, result)

        # 3 状态抑制：用户想结束时，只回一句确认，不追问、不写记忆
        if mood.withdrawn:
            # 模型已经按提示写了一句收尾，通常比固定文案更贴切。
            # 但要检查长度——它可能写长了，那就换成固定那句。
            text = str(data.get("reply", "") or "").strip()
            if not text or len(text) > 60:
                text = "好，先不聊了。你想说了再说。"
            self._log("handle", {"mode": ctx.mode, "user": ctx.user,
                                 "mood": mood.state, "reason": mood.reason,
                                 "tools": [t["name"] for t in result.tool_calls]})
            return Reply(text=text, mood=mood)

        # 7 校验与渲染
        reply_text = str(data.get("reply", "") or "").strip()
        degraded = not result.ok
        if not reply_text:
            reply_text = self.client.degraded_reply()
            degraded = True
            # 降级原因要留痕。
            # 「模型没给结果」有太多可能原因（超时、被截断、格式不对、
            # 没调工具），不留下来就永远查不出是哪一种。
            self._log("degraded", {"reason": result.stopped_because,
                                   "mode": ctx.mode, "user": ctx.user})

        # 7.5 锋芒闸门：毒舌/腹黑这类性格的回复，出口前必须过一道独立审稿。
        #     其他性格不额外调用（闲聊场景不值得多一次往返）。
        if not degraded:
            reply_text, guarded, guard_reason = self._guard_sharp(message, reply_text, mood, ctx)
        else:
            guarded = False
            guard_reason = ""

        # 8 输出并入队
        self.output.emit(reply_text)

        # 9 落盘与留痕
        _emit(on_event, {"kind": "phase", "name": "write"})
        # 转达：这一轮模型给出了一句「改写后可送达对方」的话。
        # 终端里必须能看见它——不然用户以为只是普通倾诉，
        # 不知道自己的原话正在被改写、并且要递到对方那里去。
        if str(data.get("relay_text") or "").strip():
            _emit(on_event, {"kind": "phase", "name": "relay"})
        wrote, pending = self._write_if_warranted(data, ctx, fact)
        # 9.5 L2 印象层：把模型归纳出的印象固化成**可核对、可衰减**的记录。
        #
        # 为什么放在写事实**之后**：
        #     印象要指向证据。而证据之一就是「这一轮刚记下的那条事实」——
        #     先写事实，才拿得到它的文件与行号。
        imp = self._solidify_impression(fact, ctx, wrote)
        # L3 情景层：这一轮原文进话题段。
        self._record_episode(message, reply_text, ctx, fact, mood, session_id)
        self._log("handle", {"mode": ctx.mode, "user": ctx.user,
                             "mood": mood.state,
                             "tools": [t["name"] for t in result.tool_calls],
                             "turns": result.turns,
                             "wrote": len(wrote), "pending": len(pending),
                             "impression": (imp.status if imp is not None else ""),
                             "degraded": degraded})
        return Reply(text=reply_text, mood=mood,
                     tools_used=[t["name"] for t in result.tool_calls],
                     wrote=wrote, pending=pending, degraded=degraded,
                     guarded=guarded, guard_reason=guard_reason)

    @staticmethod
    def _mood_from(data: dict, result) -> Judgement:
        """从合并调用的结果里读出情绪判断。

        模型有时会自相矛盾：state 说 neutral，wants_continue 却说 false。
        实测「算了，不说了」就会这样——它把回应写对了（一句收尾），
        但枚举填错了。

        所以要用**交叉校验**，不直接信任何一个字段：
            wants_continue = false  ->  用户不想继续  ->  withdrawn
            state = withdrawn        ->  用户想停      ->  withdrawn
            两个信号打架时，一律按「想停」处理。

        为什么「想停」优先：
            误判成想停，用户会觉得 AI 突然不理他；
            误判成想继续，用户只是多收到一句追问。
            后者代价小得多。
        """
        state = str(data.get("state") or "neutral")
        if state not in ("neutral", "escalated", "withdrawn"):
            state = "neutral"
        wants = bool(data.get("wants_continue", True))

        if state == "withdrawn" or not wants:
            state = "withdrawn"
            wants = False

        return Judgement(
            state=state,
            wants_continue=wants,
            exit_intent=(state == "withdrawn"),
            addressing_partner=bool(data.get("addressing_partner", False)),
            reason="合并调用内判定",
            ok=bool(data),
        )

    # ---------- agent 回合 ----------
    def _run_agent(self, message: str, ctx: Context,
                   history: list[dict] | None,
                   on_event=None) -> AgentResult:
        tools = memory_tools(self.retriever, store=self.store,
                             drill=self.drill)
        loop = AgentLoop(self.client)

        # 性格：措辞注入提示词，行为参数改写 schema 的句数上限。
        system = self.reply_system
        schema = REPLY_SCHEMA
        persona = self._persona(ctx.user)
        if persona is not None:
            system = persona.apply_to_prompt(self.reply_system)
            schema = persona.apply_to_schema(REPLY_SCHEMA)

        msgs: list[dict[str, Any]] = [
            {"role": "system", "content": system},
        ]
        for h in (history or [])[-6:]:
            msgs.append({"role": h.get("role", "user"),
                         "content": str(h.get("content", ""))})
        msgs.append({"role": "user", "content": message})

        # **两个调用并发发出**：A 生成回复，B 提取值得记的记忆。
        #
        # 为什么拆开（v4.7 实测）：
        #     记忆提取和对话回复是两种不同的认知任务，挤在一次调用里会互相抢注意力。
        #     实测带上下文时合并调用的提取漏检率约 1/3，
        #     而**「回复里说「我记下了」、字段却是空的」是最糟的失败**——
        #     用户以为记住了，其实没记住，比没记更糟。
        #
        # 为什么并行（墙钟不变）：
        #     提取只需要「用户说了什么」，**不需要 AI 的回复**，
        #     所以两个调用可以真正同时发出去：墙钟 = max(A, B)，不是 A + B。
        #
        # 代价：每轮多一次小调用（temperature 0、输出很短）。
        #     这是记忆可靠性的价钱——记忆是这个产品的命脉。
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_reply = pool.submit(
                loop.run, msgs,
                tools=tools, ctx=ctx, submit_schema=schema,
                on_event=on_event,
                purpose="chat", temperature=0.35,
                budget=LoopBudget(max_turns=4, max_tool_calls=6,
                                  deadline_s=60.0, max_tokens=1500),
                text_field="reply",
            )
            f_fact = pool.submit(self.decider.decide, message,
                                 ctx=ctx, history=history)
            result = f_reply.result()
            fact = f_fact.result()

        # 合并记忆判断。
        self._merge_fact(result, fact)
        # agent 用了工具 -> 注入的层要记下来（隐私闸门靠它）
        injected = {t["name"] for t in result.tool_calls}
        if injected:
            self._log("agent_tools", {"tools": sorted(injected),
                                      "turns": result.turns})
        # 分级下钻的留痕：为什么停在某一层，要能事后复核。
        # 「可解释比聪明重要」——不留下痕，就没法判断策略是不是合理。
        trace = self.drill.last_trace
        if trace is not None and trace.trace:
            self._log("drill", {
                "stop": trace.stop_reason,
                "tokens": trace.total_tokens,
                "levels": [t.to_dict() for t in trace.trace],
            })
        # fact 一并返回：印象字段只在**专门提取器**的结果里，
        # 合并调用没有这两个字段（合并调用要同时顾着回复与隐私判断，
        # 让它顺便归纳印象会拉低两边质量）。
        return result, fact

    # ---------- 性格 ----------

    def _persona(self, user: str):
        """取某个用户的性格。取不到就当没有性格。"""
        if self.persona_of is None:
            return None
        try:
            return self.persona_of(user)
        except Exception:
            return None

    # 带锋芒的性格（毒舌、腹黑）被抓下来时的替换文案。
    #
    # 为什么是固定的一句而不是再调一次模型：
    #     这个场景的正确做法只有一种——停止调侃，接住对方。
    #     再调一次模型要多付一次往返，而且模型很可能把「收手」
    #     写成一段解释，那更糟。
    SHARP_FALLBACK = "行，不逗你了。想说的时候再说。"

    def _guard_sharp(self, message: str, reply_text: str, mood, ctx
                       ) -> tuple[str, bool, str]:
        """带锋芒的性格多走一道审稿闸门。

        返回 (最终文本, 是否被闸门动过, 原因)。

        为什么只有带锋芒的性格要：
            陪伴对话默认不审稿——审稿多一次往返（实测 4–7 秒），
            闲聊场景这个代价不值。
            但毒舌/腹黑的风险量级不一样：它们可能嘲讽用户、评判伴侣，
            或者在对方快撑不住的时候还开玩笑。
            这三条直接踩产品红线（K1 站队感知 / 不损害真实人际关系），
            所以这里愿意多花这一次往返。

        为什么用模型的语义判断而不是词表：
            嘲讽、评判、居高临下都不靠词汇体现——
            「你现在就是自己作的」一个禁用词都没有，但就是在嘲讽。
            这也是本项目早就废掉词表的原因（见 critic.py 的说明）。

        处置分三档（顺序很重要）：
            1. **没问题** -> 原样放行。
            2. **有问题，但能改写** -> 用审稿员改写的版本。
               这是主力路径：实测闸门拦下的回复里有相当一部分是
               「前半句有点刺、后半句在接住用户」，整条丢掉性格就没了。
               改写保留性格语气，只去掉越界的那一处。
            3. **改不了（审稿不可用 / 没给出改写）** -> 换成固定的那句收手话。
               失败即安全：这个闸门只给高风险性格用，
               失败了就该往安全那边倒。
        """
        persona = self._persona(getattr(ctx, "user", "") or "")
        if persona is None or not persona.sharp:
            return reply_text, False, ""
        try:
            c, revised = self.critic.review_and_fix_reply(
                user_message=message, reply=reply_text,
                mood=getattr(mood, "state", "neutral"),
                extra=persona.guard,
                persona_hint=f"这个性格叫「{persona.name}」：{persona.desc}。",
                ctx=ctx)
        except Exception as e:
            self._log("sharp_guard", {"error": str(e), "fallback": True})
            return self.SHARP_FALLBACK, True, "审稿异常"
        if not c.ok:
            self._log("sharp_guard", {"reason": "审稿不可用", "fallback": True})
            return self.SHARP_FALLBACK, True, "审稿不可用"
        if c.passes:
            return reply_text, False, ""
        reason = "; ".join(str(i.get("kind")) for i in c.blocking) or "越界"
        self._log("sharp_guard", {
            "blocked": True,
            "issues": [i.get("kind") for i in c.blocking],
            "summary": c.summary,
            # 原文必须留痕：不然只能看到「被拦了」，
            # 不知道拦的是越界的话还是一次误杀。
            "original": reply_text,
            "revised": revised or "",
        })
        if revised:
            return revised, True, "已改写:" + reason
        return self.SHARP_FALLBACK, True, reason

    # ---------- L2 印象层 ----------

    def _solidify_impression(self, fact, ctx: Context, wrote):
        """把模型归纳出的印象固化成一条**可核对、可衰减**的记录。

        六个机制（版本化 / 留档 / 证据可增可减 / 衰减 / 自动退场 / 可被否定）
        都在 memory/impression.py 里；这里只负责**收集证据**并落库。

        为什么证据必须来自读回来的东西：
            印象如果凭空生成，它就只是模型的猜测。
            只有当它能指向**具体的记忆条目**（哪个文件第几行），
            用户才可能核对它、否认它、推翻它；
            而「印象会自己变淡」这件事，
            也正是靠这些证据的时间戳**算**出来的，不是靠谁记得改它。
        """
        store = getattr(self.store, "impressions", None)
        if store is None or fact is None or not getattr(fact, "ok", False):
            return None
        observer = getattr(ctx, "user", "") or ""
        if observer not in ("A", "B"):
            return None
        key = str(getattr(fact, "impression_key", "") or "").strip()
        if not key:
            return None

        # 用户否认 -> 立刻停用。**否认权高于模型的观察。**
        if getattr(fact, "impression_deny", False):
            try:
                imp = store.deny(observer, key, reason="用户否认")
            except Exception as e:
                self._log("impression", {"error": str(e), "action": "deny"})
                return None
            self._log("impression", {"id": imp.id if imp else "",
                                      "action": "deny", "key": key})
            return imp

        statement = str(getattr(fact, "impression", "") or "").strip()
        if not statement:
            return None
        subject = str(getattr(fact, "subject", "") or "").strip().upper()[:1]
        if subject not in ("A", "B"):
            # 默认是「关于对方」——印象层记的是「我对另一个人的观察」。
            subject = "B" if observer == "A" else "A"

        today = ""
        try:
            today = self.clock.now().strftime("%Y-%m-%d")
        except Exception:
            pass

        evidence: list[Evidence] = []
        # (a) 本轮刚写下的事实 —— 权重最高（它是**当下**的直接观察）
        for item in wrote or []:
            ref = self._evidence_ref(item)
            if not ref:
                continue
            evidence.append(Evidence(
                ref=ref,
                observed_at=(str(getattr(item, "created_at", "")) or "")[:10] or today,
                weight=1.0,
                mentions=max(1, int(getattr(item, "mentions", 1) or 1)),
                # 提起的日期：观察次数按**不同日期**算，
                # 同一天说的三遍是同一件事，不是三个观察。
                dates=[str(d)[:10] for d in (getattr(item, "mentioned_at", []) or [])],
            ))
        # (b) 历史里相关的条目 —— 权重低一些（它们只是**佐证**）
        for h in self._impression_evidence_hits(statement, ctx):
            ref = f"{h.file}#L{h.line_start}"
            evidence.append(Evidence(
                ref=ref,
                observed_at=(str(getattr(h, "created_at", "")) or "")[:10] or today,
                weight=0.6,
                mentions=max(1, int(getattr(h, "mentions", 1) or 1)),
                dates=[str(d)[:10] for d in (getattr(h, "mentioned_at", []) or [])],
            ))

        try:
            imp = store.upsert(observer, subject=subject, key=key,
                               statement=statement, evidence=evidence,
                               # 带上嵌入器：主题词不稳定时按**语义**归并到同一条印象。
                               # 不带的话印象会碎成一片、永远攒不够观察次数。
                               embedder=self._embedder())
        except Exception as e:
            self._log("impression", {"error": str(e)})
            return None
        self._log("impression", {"id": imp.id, "key": imp.key,
                                  "status": imp.status,
                                  "confidence": imp.confidence,
                                  "evidence": len(imp.evidence)})
        return imp

    def _append(self, scope: str, fact_type: str, text: str,
                topic: list[str] | None = None):
        """写一条记忆，顺带把话题标签带下去。

        宿主的存储可能没有 topic 这个参数（那是插件协议的向后兼容问题），
        所以先看签名再决定传不传——
        直接 try/except TypeError 会把**存储内部**抛的 TypeError
        也当成「不支持」，那种错会被静默重试一次，更难查。
        """
        topic = list(topic or [])
        if not topic:
            return self.store.append(scope, fact_type, text)
        if self._store_takes_topic():
            return self.store.append(scope, fact_type, text, topic=topic)
        return self.store.append(scope, fact_type, text)

    def _store_takes_topic(self) -> bool:
        cached = getattr(self, "_supports_topic", None)
        if cached is not None:
            return bool(cached)
        ok = False
        try:
            import inspect
            params = inspect.signature(self.store.append).parameters
            ok = "topic" in params
        except (TypeError, ValueError):
            ok = False
        self._supports_topic = ok
        return ok

    def _record_episode(self, message: str, reply_text: str, ctx: Context,
                        fact, mood, session_id: str = ""):
        """把这一轮的原文写进 L3 话题段。

        什么时候封段（三条判据，任一满足就封）：
            1. 话题切换——这一轮的话题标签和上一段不同；
            2. 空闲超时——离上一轮超过 IDLE_MINUTES；
            3. 显式收尾——用户说「先不聊了」（由模型判定，不靠词表）。

        归属：**谁和 AI 的对话就归谁**（p_A / p_B），没有 shared。
            A 私下跟 AI 说的话，B 不该因为「B 也在跟 AI 聊」就看到。

        调解形态不记：调解的内容由调解会话自己存，
            那是**双方在场**的内容，混进个人话题段会让可见性变复杂。
        """
        store = getattr(self.store, "episodes", None)
        if store is None:
            return None
        if getattr(ctx, "mode", "") == "mediation":
            return None
        user = getattr(ctx, "user", "") or ""
        if user not in ("A", "B"):
            return None
        topics = list(getattr(fact, "topic", []) or []) if fact is not None else []
        topic = topics[0] if topics else ""
        closed = bool(getattr(mood, "state", "") == "withdrawn")
        try:
            return store.append_turn(
                f"p_{user}",
                session_id=session_id or "",
                mode=getattr(ctx, "mode", "chat") or "chat",
                user_text=message or "",
                assistant_text=reply_text or "",
                topic=topic,
                closed=closed,
            )
        except Exception as e:
            self._log("episode", {"error": str(e)})
            return None

    def _embedder(self):
        """取检索器用的嵌入器（印象层语义归并要靠它）。

        宿主自带的存储可能没有嵌入器 —— 那时印象不归并，
        宁可碎成几条，也不要把两条不同的印象错并成一条。
        """
        return getattr(self.retriever, "embedder", None)

    @staticmethod
    def _evidence_ref(item) -> str:
        """把一条记忆变成「文件#行号」的证据引用。"""
        f = str(getattr(item, "file", "") or "")
        if not f:
            return ""
        ln = int(getattr(item, "line_start", 0) or 0)
        return f"{f}#L{ln}" if ln else f

    def _impression_evidence_hits(self, statement: str, ctx: Context):
        """找支持这条印象的历史条目。

        用的是**同一个检索器**，所以可见性规则自动生效：
        检索只读 ctx.allowed_scopes 里的层——
        调解形态下没有私密层，于是拿不到任何私密证据。
        """
        r = self.retriever
        if r is None:
            return []
        try:
            return list(r.search(statement, ctx, top_k=6, floor=0.40))
        except TypeError:
            # 宿主自带的存储可能不支持 floor 参数。
            try:
                return list(r.search(statement, ctx, top_k=6))
            except Exception:
                return []
        except Exception:
            return []

    # ---------- 记忆判断的合并 ----------

    def _merge_fact(self, result, fact) -> None:
        """把**专门提取器**的判断合并进合并调用的结果。

        分工（v4.7）：

            内容（content / type）：以**专门提取器**为准。
                它只干这一件事，注意力不会被对话抢走。
                实测合并调用带上下文时提取漏检率约 1/3。

            promote / relay_text：仍以**合并调用**为准。
                promote 是隐私决策（要不要让对方知道），
                relay_text 是改写版——两者都需要看完整对话才能给准，
                而且宁可保守：合并调用没说要分享，就不分享。

        提取器不可用时（网络失败、返回不合规）：
            **退回合并调用自己的判断**，不要因为它挂了就把记忆丢了。
        """
        d = result.data if isinstance(result.data, dict) else {}
        merged_worth = bool(d.get("worth_remembering"))
        merged_content = str(d.get("memory_content") or "").strip()
        if fact is None or not getattr(fact, "ok", False):
            # 提取器不可用：用合并调用自己的判断。
            result.data = d
            return
        if not getattr(fact, "worth", False):
            # 提取器说不值得，但合并调用说值得 —— **两边都认为值得更可信**，
            # 所以保留合并调用的结果（此时 merged_content 非空）。
            result.data = d
            return
        content = str(getattr(fact, "content", "") or "").strip()
        if not content:
            result.data = d
            return
        d["worth_remembering"] = True
        d["memory_content"] = content
        ftype = str(getattr(fact, "type", "") or "").strip()
        if ftype:
            d["memory_type"] = ftype
        # 话题标签以**专门提取器**为准（它才是专门做语义判断的那次调用）。
        topics = list(getattr(fact, "topic", []) or [])
        if topics:
            d["memory_topic"] = topics
        # promote 保持合并调用那份（隐私决策保守）。
        # 提取器的 promote 一律忽略——它的 schema 里没有 relay_text，
        # 拿不出「改写后可送达对方的一句话」。
        result.data = d

    # ---------- 落盘 ----------
    def _write_if_warranted(self, data: dict, ctx: Context, fact=None):
        """按合并调用给出的记忆判断落盘。

        scope 仍然由代码裁决——模型只能建议写不写、写什么，
        不能决定写到哪一层（4.5.6）。
        """
        wrote: list[Entry] = []
        pending: list[PendingFact] = []
        if not data.get("worth_remembering"):
            return wrote, pending
        content = str(data.get("memory_content", "") or "").strip()
        if not content:
            return wrote, pending

        # 话题标签：来自专门提取器（合并调用没有这个字段）。
        topics = list(getattr(fact, "topic", []) or []) if fact is not None else []
        topics = topics or list(data.get("memory_topic") or [])

        decision = _FactLike({
            "type": str(data.get("memory_type") or "事件"),
            "subject": "",
            "promote": bool(data.get("memory_promote")),
            "relay": str(data.get("relay_text") or "").strip(),
        }, content)

        scope = decide_scope(decision, ctx, confirmed=False)
        if scope == REJECT:
            return wrote, pending

        if scope == "shared" or _needs_confirmation(decision):
            pending.append(PendingFact(fact=decision, scope=scope,
                                       text=content,
                                       relay_text=getattr(decision, "relay", "")))
            return wrote, pending

        entry = self._append(scope, decision.type or "事件", content,
                             topics)
        wrote.append(entry)
        return wrote, pending

    def apply_pending(self, pendings: list[PendingFact], ctx: Context,
                      confirmed: bool) -> list[Entry]:
        """用户确认或拒绝后落盘。"""
        out: list[Entry] = []
        for p in pendings:
            scope = decide_scope(p.fact, ctx, confirmed=confirmed)
            if scope == REJECT:
                continue
            out.append(self._append(scope, p.fact.type or "事件", p.text,
                                    list(getattr(p, "topic", []) or [])))
        return out

    def _log(self, name: str, attrs: dict) -> None:
        if self.span_log is None:
            return
        from .core.protocol import Span
        self.span_log.write(Span(name=name, attributes=attrs))


def _emit(on_event, event: dict) -> None:
    """发一个通用事件。

    回调是**外部给的**，可能抛异常——
    界面画崩了不该让对话跟着崩，所以这里一律吞掉。
    """
    if on_event is None:
        return
    try:
        on_event(event)
    except Exception:
        pass


class _FactLike:
    """把模型的记忆判断包成写入门禁认识的形状。"""

    def __init__(self, d, content: str = "") -> None:
        self.type = d.get("type") or "事件"
        self.subject = (d.get("subject") or "") or None
        self.request_promote = bool(d.get("promote"))
        self.confirmed_by_both = False
        self.belongs_to = d.get("subject") or None
        self.content = content
        # 转达用的改写版（不是原话）
        self.relay = d.get("relay") or ""


def _needs_confirmation(decision) -> bool:
    """需要用户确认才写入的类型。"""
    return (decision.type or "") in ("约定", "计划", "纪念日")
