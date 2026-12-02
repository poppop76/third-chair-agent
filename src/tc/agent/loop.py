# -*- coding: utf-8 -*-
"""Agent 循环：模型自己决定要调什么工具，代码执行并回填结果。

参考的是当前主流 agent harness 的共同骨架（DeepSeek harness、Codex、
豆包工作台一类）：

    模型回合 → 决定调用工具 → 代码执行工具 → 结果回填上下文 → 再回合
    ……直到模型不再要工具，产出最终结果。

三条约束来自这个产品的实际情况，不是通用模板：

1. **工具边界由代码划死。**
   模型可以自由决定「查什么」，但不能决定「能查什么」——
   检索工具的实现只读 ctx.allowed_scopes 里的层。
   模型就算被诱导去查私密层，它也没有对应的工具入口可调。

2. **回合数有硬上限。**
   自主循环的失败模式是打转（同样的工具反复调、参数越来越离谱）。
   预算写在代码里，不靠模型自觉。

3. **速率是硬指标。**
   每一轮工具调用都是一次额外往返。默认上限刻意压得低，
   因为实测 MiniMax 一次往返 3–7 秒，多一轮就是多几秒的等待。

不做的事：
    - 不做多 agent 互相对话（4.4.10）：每多一轮 agent 通信就 +1 次往返。
    - 不让 agent 在对话里自由写文件、执行命令：那是 Codex 的场景，
      这里需要的只是「读自己的记忆」。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..core.protocol import Context
from ..llm.protocol import strip_think
from ..progress import describe_tool, emit_progress
from .channel import Channel, ToolSchema, as_tool
from .guard import (
    Defect,
    Verdict,
    inspect,
    max_chars,
    max_sentences,
    memory_contract,
    record_claim,
    repair_message,
)


# 工具的「状态回执」前缀。
#
# 状态回执 = 「没有数据」「没权限」「出错了」这类**系统内部状态**的话。
# 模型看到的是去掉前缀的正文；代码留一份，用来检查
# 「模型是不是把系统内部的话原样念给了用户」。
STATUS_PREFIX = "@@status@@"


@dataclass
class ToolSpec:
    """一个工具的完整声明：给模型的形状 + 给代码的执行体。"""

    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any], Context], Any]

    def to_openai(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters or {"type": "object", "properties": {}},
            },
        }


@dataclass
class LoopBudget:
    """循环的硬预算。"""

    max_turns: int = 4           # 模型回合数上限
    max_tool_calls: int = 6      # 工具调用总数上限
    # 工具回合上限：前 N 个回合可以调工具，之后只能 submit。
    #
    # 为什么要有：模型有时会反复调工具。实测「你还记得那个展吗」那轮，
    # 模型走了 search → recall_episodes → recall_episodes → submit，
    # **四次往返 12 秒**——它在反刍，不是在查新东西。
    # 工具回合封顶之后，剩下的回合只能交卷：
    # 拿不到就拿不到，但**一定会回话**。
    # 最坏往返数因此从 4 降到 3。
    max_tool_turns: int = 2
    # 一次调用失败后，原样再试几次。
    # 只对「可重试」的失败有意义（网络抖 / 5xx / 限流）。
    max_call_retries: int = 1
    deadline_s: float = 45.0     # 总时限
    max_tokens: int = 1500       # 每次生成的 token 上限（含推理模型的思维链）
    # 截断后重试时的预算天花板。推理模型的思维链和最终结果共用 max_tokens，
    # 给小了会被截断在思维链里（E33）。重试也不能无限加——
    # 单轮 6000 足够覆盖实测最长的思维链（约 2500 token）。
    max_tokens_hard: int = 6000


@dataclass
class AgentResult:
    """一次 agent 运行的结果。"""

    content: str = ""
    data: dict[str, Any] | None = None
    tool_calls: list[dict] = field(default_factory=list)
    # 被拦下的重复调用（没跑的）——单列，不占工具调用预算，
    # 但要留痕：它说明模型在原地打转。
    skipped_tool_calls: list[dict] = field(default_factory=list)
    turns: int = 0
    elapsed_ms: float = 0.0
    stopped_because: str = ""
    ok: bool = True
    # 是不是被截断过、然后用更大的预算重来了一次
    retried_after_truncation: bool = False
    # 是不是被用户取消了（跟「失败」不是一回事）
    cancelled: bool = False




def _partial_reply(args: str) -> str:
    """从**半截 JSON** 里抠出 reply 字段的当前值（尽力而为）。

    流式下工具参数是分片到达的，不能等 JSON 完整了再解析——
    那就等于没有流式。所以这里扫一遍，把已经能确定的部分取出来。

    遇到未闭合的转义就停在最后一个完整字符，等下一片到了再继续。
    """
    i = args.find('"reply"')
    if i < 0:
        return ""
    j = args.find(":", i)
    if j < 0:
        return ""
    k = j + 1
    while k < len(args) and args[k] in " \t\r\n":
        k += 1
    if k >= len(args) or args[k] != '"':
        return ""
    out: list[str] = []
    m = k + 1
    while m < len(args):
        c = args[m]
        if c == "\\":
            if m + 1 >= len(args):
                break
            nxt = args[m + 1]
            simple = {"n": "\n", "t": "\t", "r": "\r", '"': '"',
                      "\\": "\\", "b": "\b", "f": "\f"}
            if nxt in simple:
                out.append(simple[nxt]); m += 2; continue
            if nxt == "u" and m + 6 <= len(args):
                try:
                    out.append(chr(int(args[m + 2:m + 6], 16))); m += 6; continue
                except ValueError:
                    break
            break
        if c == '"':
            break
        out.append(c)
        m += 1
    return "".join(out)


class Cancelled(RuntimeError):
    """这一轮被用户取消了。

    和「失败」是两回事：失败是系统没做到，取消是**用户不要这一轮了**。
    所以它不许走兜底文案——用户自己按的停止，不该收到一句
    「我这边有点卡」。
    """

    abort_stream = True

    def __init__(self, reason: str = "已取消") -> None:
        super().__init__(reason)
        self.reason = reason


class StreamAbort(RuntimeError):
    """流式过程中发现这一轮的输出不能用。

    带 abort_stream 标记：provider 层要把它原样抛出来，
    不要包装成「网络失败」——那会让上层以为是一次可以重试的网络故障。
    """

    abort_stream = True

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _DeltaAdapter:
    """把 provider 的增量翻译成「回复正文」的增量事件。

    只认 submit 工具的 reply 字段——
    其他工具的中间产物不该出现在用户眼前。

    check：可选的「这段话能不能给用户看」检查（只看已经流出来的那部分）。
    一旦判定不行就中断这一轮：已经打到屏幕上的半截由宿主擦掉，
    总比让用户把一段推演看完强。
    """

    def __init__(self, on_event, *, check=None, cancel_check=None) -> None:
        self.on_event = on_event
        self.check = check
        self.cancel_check = cancel_check
        self.args: dict[int, str] = {}
        self.sent = 0
        self.content = ""      # 模型这一轮的正文（走工具调用时通常是空）

    def __call__(self, kind, payload) -> None:
        if kind == "content":
            self.content += payload or ""
            return
        if kind != "tool":
            return
        idx = int(payload.get("index", 0) or 0)
        if payload.get("name") != "submit":
            return
        self.args[idx] = self.args.get(idx, "") + (payload.get("args") or "")
        text = _partial_reply(self.args[idx])
        if len(text) <= self.sent:
            return
        # 用户中途又发话了 -> 立刻停。
        # 停下来之前先看看已经吐了多少字：宿主要把那半截擦掉。
        if self.cancel_check is not None and self.cancel_check():
            raise Cancelled("用户中止了这一轮")
        if self.check is not None:
            v = self.check(text)
            if v.fatal:
                raise StreamAbort(v.summary)
        self.on_event({"kind": "delta", "text": text[self.sent:]})
        self.sent = len(text)

class AgentLoop:
    """带工具调用的模型循环。"""

    def __init__(self, client, *, channel: Channel | None = None) -> None:
        self.client = client
        self.channel = channel or Channel(
            client, submit_tool=as_tool("submit", "提交结果", {}))

    def run(self, messages: list[dict], *, tools: list[ToolSpec] | None = None,
            ctx: Context | None = None, submit_schema: dict | None = None,
            budget: LoopBudget | None = None, purpose: str = "chat",
            temperature: float = 0.35, target=None,
            final_instructions: str = "",
            text_field: str | None = None,
            on_event=None,
            verifier=None,
            max_repairs: int = 1,
            max_sent: int | None = None,
            should_stop=None) -> AgentResult:
        """跑一个 agent 回合。

        两种结束方式：
          1. 模型调用 submit 工具提交结构化结果（submit_schema 给了的时候）；
          2. 模型直接产出文本（没有 submit 工具时）。

        on_event：可选的**通用事件回调**。
            收到 {"kind": "tool", "name": <工具名>} 这类事件。
            引擎不知道谁在听、听了要干什么——
            终端拿它画动效，别的宿主拿它记日志，都互不相干。
            不传就一次都不会调用（零开销）。

        verifier：可选的「形态复核」回调。
            签名 (reply_text) -> (direct: bool, why: str)，
            用来判断这段话是不是说给用户听的。
            **只有形状可疑时才会被调用**（guard.needs_review），
            所以正常轮次不会多花一次往返。

        max_repairs：回复没通过形态检查时，最多让模型重写几次。
            默认 1 次——再多也只是在同一个毛病上打转。

        should_stop：可选的「该不该停下来」检查。
            返回 True 就中止这一轮（用户又发话了 / Ctrl-C）。
            每个回合开始前、以及流式吐字的每个增量上都会查——
            所以中止是**即时**的，不会等这一轮跑完。

        这个函数长，是因为**它必须同时处理的事本来就多**：
        流式增量 / 工具调用 / 提交与修复回合 / 超时熔断 /
        用户中止 / 出口闸门 / 截断重试。
        每一件都要在**同一个回合状态**里做决定
        （提交了吗？还能修几次？还剩几轮？工具额度还剩多少？），
        所以它是一条流程，不是一堆可以并列的分支。

        为什么不再往下拆：
        把它切成「回合准备 / 调用 / 提交 / 工具」四段，
        每段都要带走并交回同一批跨回合状态
        （repairs、pending_defect、calls_made、got_material…）。
        拆完之后代码行数没少，只是把状态从局部变量
        换成了参数和返回值——**更难读**，也更容易出错。

        真正该拆的地方已经拆了：
        出口判据在 agent/guard.py（inspect 与四个 _check_*），
        工具实现在 agent/tools.py（四个工厂），
        供应商调用在 llm/providers/base.py。
        这一层只留「怎么把一轮跑完」。
        """
        budget = budget or LoopBudget()
        t0 = time.perf_counter()
        target = target or self.client.target_for(purpose, ctx)
        schema = submit_schema or {}
        # 性格的句数上限是**这一轮的参数**，不再靠 schema 文本猜。
        # 默认性格 3 句；COLD 1 句；GENTLE/ENERGETIC 3 句。
        # 不传则仍从 schema 的「最多 N 句」读，保持旧调用兼容。
        sent_cap = (max_sent if max_sent is not None
                    else max_sentences(schema))
        # 流式：只有远端且目标支持时才走。
        # 本地 Ollama 的流式语义不一样，这里不接。
        _streaming = (on_event is not None
                      and not getattr(target, "is_local", False)
                      and hasattr(target, "chat_streaming"))

        submit_tool = (as_tool("submit", "提交本次任务的最终结果", submit_schema)
                       if submit_schema is not None else None)
        all_tools = [t.to_openai() for t in (tools or [])]
        if submit_tool is not None:
            all_tools.append(submit_tool.to_openai())

        msgs = list(messages)
        # 提示词原文：只用来识别「模型把格式模板原样抄回来」。
        instructions = _system_text(msgs)
        # 用户这一轮说的话：用户自己提过的词，不算模型在谈协议。
        user_text = _user_text(msgs)
        calls_made = 0
        text_retries = 0
        repairs = 0
        # 这一轮里工具回过的「状态回执」。回复闸门要拿它做检查。
        status_texts: list[str] = []
        result = AgentResult()

        # 回合上限是**硬预算**（模块说明里那条）：修复回合也从里面扣。
        # 修复只可能发生在「本来就会暴露 submit」的那一轮，
        # 所以它不会把工具调用的面扩大——
        # 变的是「这一轮准不准再调一次工具」，不是「能不能一直调」。
        turn = 0
        max_turns = budget.max_turns
        pending_defect = ""
        # 这一轮的工具有没有返回「真东西」。
        got_material = False
        # 每个工具已经查过什么（用来识别「又查了同一件事」）。
        searched: dict[str, list] = {}
        while turn < max_turns:
            turn += 1
            if should_stop is not None and should_stop():
                result.cancelled = True
                result.stopped_because = "已取消"
                break
            if (time.perf_counter() - t0) > budget.deadline_s:
                result.stopped_because = "超出总时限"
                break

            # 最后一轮只给 submit。
            #
            # 为什么不能靠 tool_choice 指定：实测 MiniMax **忽略** tool_choice——
            # 明确指定 submit 时它仍然去调 search_memory。
            # 所以可靠的做法是**收窄工具集**：只剩 submit 可调，模型就只能调它。
            # 这一轮是「必须收口」的一轮，把选择权从模型手里拿走。
            is_last = (turn >= max_turns)
            # 工具回合封顶（见 LoopBudget.max_tool_turns 的说明）：
            # 过了这个回合就只剩 submit——模型必须交卷。
            tool_turns_left = (turn <= budget.max_tool_turns)
            # 这一轮拿到材料了就别再给了——
            # 实测模型会拿着已有的结果再查两轮（4 次工具调用、3 次往返）。
            if got_material:
                tool_turns_left = False
            if (submit_tool is not None
                    and (is_last or not tool_turns_left)):
                openai_tools = [submit_tool.to_openai()]
            else:
                openai_tools = all_tools

            # 截断重试（E33）。
            #
            # 推理模型的思维链和最终结果共用 max_tokens。给小了会出现
            # finish_reason=length：既没有工具调用，也没有正文——
            # 而且**看起来像正常返回**（HTTP 200、没有异常，只是内容是空的）。
            # 实测 chat 这一轮 1500 不够用：模型内部在「要不要追问」上纠结时
            # 思维链能吃掉一千多 token，结果就是空回复 -> 降级成
            # 「我这边暂时有点卡」。
            #
            # 所以这里不用「截断就放弃」，而是**加倍预算把这一轮重来一次**。
            # 正常轮次不受影响（max_tokens 是天花板，不是目标），
            # 只有真的被截断的那一轮多花。
            turn_tokens = budget.max_tokens
            truncated_retries = 0
            call_retries = 0
            call_failed = False
            aborted = None
            cancelled = None
            streamer = None
            if _streaming:
                # 每个回合一份适配器：上一回合流到一半的半个 JSON
                # 不能带到下一回合去（否则增量会接在旧内容后面）。
                streamer = _DeltaAdapter(
                    on_event,
                    check=lambda t: inspect(
                        t, schema=schema, instructions=instructions,
                        field_name=text_field or "reply",
                        user_text=user_text),
                    cancel_check=should_stop,
                )
            while True:
                try:
                    if streamer is not None:
                        res = self._call_stream(
                            target, msgs, openai_tools, turn_tokens,
                            temperature, purpose, ctx, streamer)
                    else:
                        res = self._call(target, msgs, openai_tools,
                                         turn_tokens, temperature, purpose,
                                         ctx)
                except Cancelled as e:
                    cancelled = e
                    break
                except StreamAbort as e:
                    aborted = e
                    break
                except Exception as e:
                    # 可重试的失败（网络抖了 / 5xx / 限流）：原样再试一次。
                    #
                    # 为什么不消耗回合预算：这次调用**根本没拿到结果**，
                    # 它不是模型的一个决定，不该占掉一个回合。
                    #
                    # 为什么先把半截擦掉：用户不该先看一遍断掉的，
                    # 再看一遍重试的——那是两段话，不是一段。
                    if (call_retries < budget.max_call_retries
                            and _retryable(e)):
                        call_retries += 1
                        _emit_event(on_event, {"kind": "reset"})
                        continue
                    result.stopped_because = f"调用失败: {e}"
                    result.ok = False
                    call_failed = True
                    break
                if (res.get("finish_reason") == "length"
                        and truncated_retries < 1
                        and turn_tokens < budget.max_tokens_hard):
                    truncated_retries += 1
                    turn_tokens = min(turn_tokens * 2, budget.max_tokens_hard)
                    result.retried_after_truncation = True
                    continue
                break

            if call_failed:
                break

            if cancelled is not None:
                # 用户中止了：把已经吐出来的半截擦掉，
                # 然后安静地结束这一轮（**不走兜底文案**——
                # 用户自己停的，不该收到「我这边有点卡」）。
                _emit_event(on_event, {"kind": "reset"})
                result.cancelled = True
                result.stopped_because = "已取消"
                break

            if aborted is not None:
                # 流式到一半发现这一轮的回复不能用：整轮作废。
                # 已经打到屏幕上的半截让宿主擦掉——
                # 宁可让用户多等一次重写，也不要让他看完一段推演。
                _emit_event(on_event, {"kind": "reset"})
                if repairs < max_repairs:
                    repairs += 1
                    emit_progress(on_event, "repair")
                    pending_defect = aborted.reason
                    msgs.append({"role": "assistant",
                                 "content": streamer.content if streamer else ""})
                    msgs.append({
                        "role": "user",
                        "content": (
                            "刚才那版回复不能给用户看：" + aborted.reason + "。"
                            "请重新调用 submit：reply 字段里只放你直接对用户说出口的话"
                            "（最多 " + str(sent_cap) + " 句、"
                            + str(max_chars(schema)) + " 字，口语化），"
                            "不要放给自己的推演、计划，也不要讨论字段本身。"),
                    })
                    continue
                result.stopped_because = f"回复未通过形态检查（{aborted.reason}）"
                result.ok = False
                break

            # 重试过还是被截断：思维链吃光了预算，模型根本没走到提交那一步。
            if res.get("finish_reason") == "length":
                result.stopped_because = "输出被截断（max_tokens 不足）"
                result.ok = False
                break

            result.turns = turn
            content = res.get("content", "") or ""
            tool_calls = res.get("tool_calls") or []

            # submit：结构化提交。提交之前先过形态闸门——
            # 推理模型偶尔把**给自己的推演**写进 reply 字段，
            # 那一段字会直接出现在用户屏幕上（见 guard.py）。
            submit_call = None
            submit_data = None
            for tc in tool_calls:
                if tc.get("name") == "submit":
                    submit_call = tc
                    submit_data = _parse_args(tc.get("arguments"))
                    break

            if submit_data is not None:
                verdict = self._gate(submit_data, schema, text_field,
                                      verifier, instructions, user_text,
                                      status_texts, max_sent=sent_cap,
                                      on_event=on_event)
                if verdict.ok:
                    result.data = submit_data
                    result.content = content
                    result.stopped_because = "已提交"
                    result.elapsed_ms = (time.perf_counter() - t0) * 1000
                    return result
                if repairs < max_repairs:
                    # 让模型自己重写一次。给理由，不给现成句子——
                    # 现成句子会变成千篇一律的模板回复。
                    #
                    # 已经流式打出去的那半截要擦掉：
                    # 用户不能先看一遍不合格的，再看一遍合格的。
                    _emit_event(on_event, {"kind": "reset"})
                    repairs += 1
                    emit_progress(on_event, "repair")
                    pending_defect = verdict.summary
                    msgs.append({
                        "role": "assistant",
                        "content": content or "",
                        "tool_calls": [_openai_tool_call(submit_call)],
                    })
                    msgs.append({
                        "role": "tool",
                        "tool_call_id": submit_call.get("id", ""),
                        "name": "submit",
                        "content": "提交未通过检查：" + verdict.summary,
                    })
                    msgs.append({
                        "role": "user",
                        "content": repair_message(
                            verdict.defects,
                            field_name=text_field or "reply",
                            max_sent=sent_cap,
                            max_chars=max_chars(schema)),
                    })
                    continue
                # 重写过了还是不合格：宁可给兜底文案，也不给推演。
                result.data = submit_data
                result.ok = False
                result.stopped_because = f"回复未通过形态检查（{verdict.summary}）"
                result.elapsed_ms = (time.perf_counter() - t0) * 1000
                return result

            if not tool_calls:
                # 模型直接给散文，没调 submit。
                #
                # 为什么会这样：实测 MiniMax **忽略** tool_choice——
                # 就算只暴露 submit 一个工具、也明确指定了它，
                # 它仍然可能直接回一段散文。实测约 7% 的轮次如此。
                #
                # 三条退路，按代价从低到高：
                #   1. 散文里带字段名（「reply: 哇…」）-> 直接解析出来
                #   2. 拿散文当答案本身（陪伴场景就是这样：回复本来就是散文）
                #   3. 都不行 -> 再问一次，语气更硬
                #
                # 为什么要有第 3 条：第 2 条只保住了「回复」，
                # 保不住「状态判断」和「记忆判断」——
                # 那两个字段缺失会导致退出意图识别不了、或者误判成该记。
                # 所以宁可多问一次，也不要拿一个残缺的结果继续。
                data = _extract_fields(content, submit_schema) if submit_schema else None
                if data:
                    result.data = data
                    result.content = content
                    result.stopped_because = "模型以文本形式提交"
                    result.elapsed_ms = (time.perf_counter() - t0) * 1000
                    return result

                if text_field and content.strip():
                    # 散文就是答案本身。
                    #
                    # **先剥思维链**：模型走散文路径时（实测约 7% 的轮次），
                    # content 里带着 <think>...</think>。
                    # 那是模型的内心独白，不是给用户看的内容——
                    # 直接当回复发出去，用户会看到「<think>用户分享成就…」
                    # 这种东西。实测元气活泼那一档 6 条回复里有 2 条中招。
                    prose = strip_think(content)
                    if not prose:
                        # 整段都是思维链，等于没回答。
                        # 再问一次，但要明确说「别写思考过程」。
                        if submit_schema is not None and text_retries < 1:
                            text_retries += 1
                            msgs.append({"role": "assistant", "content": content})
                            msgs.append({
                                "role": "user",
                                "content": "你刚才只写了思考过程，没有给出回答。"
                                           "请直接给出回复正文，不要写思考过程。"
                            })
                            continue
                        result.content = content
                        result.stopped_because = "模型只给了思维链，没有正文"
                        result.elapsed_ms = (time.perf_counter() - t0) * 1000
                        return result
                    data = {text_field: prose}
                    verdict = self._gate(data, schema, text_field,
                                          verifier, instructions, user_text,
                                          status_texts, on_event=on_event)
                    if not verdict.ok:
                        if repairs < max_repairs:
                            repairs += 1
                            pending_defect = verdict.summary
                            msgs.append({"role": "assistant", "content": content})
                            msgs.append({
                                "role": "user",
                                "content": repair_message(
                                    verdict.defects,
                                    field_name=text_field,
                                    max_sent=sent_cap,
                                    max_chars=max_chars(schema)),
                            })
                            continue
                        result.data = data
                        result.ok = False
                        result.stopped_because = (
                            f"回复未通过形态检查（{verdict.summary}）")
                        result.elapsed_ms = (time.perf_counter() - t0) * 1000
                        return result
                    result.data = data
                    result.content = content
                    result.stopped_because = "模型以散文作答（按正文采用）"
                    result.ok = True
                    result.elapsed_ms = (time.perf_counter() - t0) * 1000
                    return result

                if submit_schema is not None and text_retries < 1:
                    # 再问一次，语气更硬。
                    text_retries += 1
                    msgs.append({"role": "assistant", "content": content})
                    msgs.append({
                        "role": "user",
                        "content": "你刚才直接回了文字，没有调用工具。"
                                   "请调用 submit 工具，把结果作为参数提交。"
                                   "不要用普通文字回答。",
                    })
                    continue

                result.content = content
                result.stopped_because = "模型直接给出结果"
                result.elapsed_ms = (time.perf_counter() - t0) * 1000
                return result

            # 其它工具：执行并回填
            #
            # assistant 消息必须原样带回 tool_calls（连同 id），
            # 否则供应商会拒绝下一轮：「tool result's tool id not found」。
            # 很多实现在这里只回一句 content，就踩了这个坑。
            msgs.append({
                "role": "assistant",
                "content": content or "",
                "tool_calls": [_openai_tool_call(tc) for tc in tool_calls],
            })
            for tc in tool_calls:
                if calls_made >= budget.max_tool_calls:
                    msgs.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "name": tc.get("name", ""),
                        "content": "已达工具调用上限，不要再调用工具。",
                    })
                    continue
                calls_made += 1
                tool_name = tc.get("name", "")
                result.tool_calls.append({
                    "name": tool_name,
                    "arguments": tc.get("arguments", ""),
                })
                if on_event is not None:
                    # 事件里**不放任何内容**——只有动作。
                    # 内容属于用户，日志与界面都不该拿它当素材。
                    try:
                        on_event({"kind": "tool", "name": tool_name})
                    except Exception:
                        pass
                # 进度给人话版本：宿主显示的是「查看 TA 的位置…」，
                # 不是「read_partner_sharing」。
                emit_progress(on_event, f"tool:{tool_name}",
                              describe_tool(tool_name))
                tool_name = tc.get("name", "")
                args = _parse_args(tc.get("arguments")) or {}
                if _same_search(searched.get(tool_name, []), args):
                    # 同一件事已经查过了：不跑工具，也不占工具调用预算。
                    # 把话说清楚，让模型去回答用户，而不是继续换词重查。
                    # 注意话术：这里**不能**教模型说「我这边没有记录」。
                    # 那是系统口吻，guard 的 system_voice 判据会把它当硬伤拦下，
                    # 于是变成「查空 -> 让它这么说 -> 被拦 -> 重写 -> 还是这么说
                    # -> 降级」的连环失败。指引要和提示词一致：
                    # 说「我记不清了」，或者只接她现在说的事。
                    output = ("（刚才已经用同样的查法查过了，没有新结果。"
                              "别再换个说法重查了——"
                              "就说「我记不清了」，或者只接她现在说的这件事；"
                              "**不要**说「我这边没有记录」这类系统口吻。）")
                    result.skipped_tool_calls.append({
                        "name": tool_name,
                        "arguments": tc.get("arguments", ""),
                    })
                else:
                    searched.setdefault(tool_name, []).append(args)
                    output = self._run_tool(tc, tools, ctx, budget)
                # 状态回执单独收起来：它是系统内部的话，
                # 不该被模型原样转述给用户（见 guard 的 status_quote 判据）。
                emit_progress(on_event, f"tool:{tool_name}",
                              describe_tool(tool_name), done=True)
                output, status = _split_status(output)
                if status:
                    status_texts.append(status)
                elif output.strip():
                    # 拿到**真东西** -> 模型有材料了，可以收口交卷。
                    # 空串不算材料：那是「这一趟白跑」，
                    # 还得让模型换个词再查一次。
                    got_material = True
                msgs.append({
                    "role": "tool",
                    "tool_call_id": tc.get("id", ""),
                    "name": tc.get("name", ""),
                    "content": output,
                })
                msgs[-1] = {k: v for k, v in msgs[-1].items() if v is not None}

            if final_instructions:
                msgs.append({"role": "user", "content": final_instructions})

        result.elapsed_ms = (time.perf_counter() - t0) * 1000
        if pending_defect and not result.stopped_because:
            # 修复没来得及做（预算用完了）——照样不能把那版回复发出去。
            result.ok = False
            result.stopped_because = f"回复未通过形态检查（{pending_defect}）"
        elif not result.stopped_because:
            result.stopped_because = "达到回合上限"
        return result

    # ---------- 调用（走 client，让闸门生效） ----------
    def _call(self, target, msgs, tools, max_tokens, temperature, purpose,
              ctx):
        """发一次模型调用。

        **优先走 client 而不是裸 target**：
        预算熔断和隐私闸门都写在 client 里，
        直接调 target 会把这两道闸门绕过去
        （实测：绕过去之后，配置里的「每天 N 次」根本没人执行）。
        测试用的假 client 只有 target_for —— 那时退回裸调用。
        """
        fn = getattr(self.client, "chat", None)
        if fn is None:
            return target.chat(msgs, tools=tools or None, tool_choice=None,
                               temperature=temperature, max_tokens=max_tokens,
                               purpose=purpose)
        return fn(msgs, tools=tools or None, tool_choice=None,
                  temperature=temperature, max_tokens=max_tokens,
                  purpose=purpose, ctx=ctx)

    def _call_stream(self, target, msgs, tools, max_tokens, temperature,
                     purpose, ctx, on_delta):
        """流式调用。同样优先走 client（闸门要生效）。"""
        fn = getattr(self.client, "chat_streaming", None)
        if fn is None:
            return target.chat_streaming(
                msgs, tools=tools or None, tool_choice=None,
                temperature=temperature, max_tokens=max_tokens,
                purpose=purpose, on_delta=on_delta)
        return fn(msgs, tools=tools or None, tool_choice=None,
                  temperature=temperature, max_tokens=max_tokens,
                  purpose=purpose, ctx=ctx, on_delta=on_delta)

    # ---------- 形态闸门 ----------
    def _gate(self, data: dict, schema: dict, text_field: str | None,
              verifier, instructions: str = "", user_text: str = "",
              status_texts: list[str] | None = None,
              max_sent: int | None = None, on_event=None) -> Verdict:
        """给一次提交把关。

        三道：
            1 形态（guard.inspect）——结构判据，硬伤直接不合格；
            2 记忆契约（guard.memory_contract）——说记了就得真记；
            3 模型复核（verifier）——只有形状可疑时才问，一次额外往返。

        复核只在「没有硬伤、但形状可疑」时发生：
        结构上没问题的回复（绝大多数）一次往返都不用多花。
        """
        defects: list[Defect] = []
        reply = ""
        if text_field:
            reply = str(data.get(text_field) or "")
            defects.extend(inspect(
                reply, schema=schema, max_sent=max_sent,
                instructions=instructions,
                field_name=text_field, user_text=user_text,
                status_texts=status_texts).defects)
        d = memory_contract(data, schema)
        if d is not None:
            defects.append(d)
        # 「宣布记下了」而这一轮根本没有要记的东西（或还在等确认）
        # -> 说记了、其实没记。这个项目认定的最糟失败。
        # 注意：这一道以前写了函数、也 import 了，**但调用点没接上**——
        # 等于死代码，闸门从来没生效过。
        rc = record_claim(reply, data, schema)
        if rc is not None:
            defects.append(rc)
        fatal = [x for x in defects if x.fatal]
        verdict = Verdict(ok=not fatal, text=reply, defects=defects)
        if verdict.needs_review and verifier is not None:
            # 形态可疑才复核——这一下是**多出来的一次往返**，
            # 值得让用户知道「它正在检查一下这段话」。
            emit_progress(on_event, "review")
            try:
                fv = verifier(reply, user_message=user_text)
            except TypeError:
                # 自定义的复核器可能只收一个参数。
                try:
                    fv = verifier(reply)
                except Exception:
                    fv = None
            except Exception:
                fv = None
            if fv is not None and getattr(fv, "ok", False) \
                    and not getattr(fv, "direct", True):
                verdict.defects.append(Defect(
                    "not_direct",
                    "模型复核认为这不是给用户说的话：" + str(fv.why),
                    "", fatal=True))
                verdict.ok = False
        return verdict

    # ---------- 工具执行 ----------
    def _run_tool(self, tc: dict, tools: list[ToolSpec] | None,
                  ctx: Context | None, budget: LoopBudget) -> str:
        name = tc.get("name", "")
        spec = next((t for t in (tools or []) if t.name == name), None)
        if spec is None:
            return f"没有名为 {name} 的工具。"
        args = _parse_args(tc.get("arguments")) or {}
        try:
            out = spec.handler(args, ctx) if ctx is not None else spec.handler(args, None)
        except Exception as e:
            return f"工具执行失败：{type(e).__name__}: {e}"
        return _as_text(out)


def _user_text(msgs: list[dict]) -> str:
    """取用户这一轮说的话。

    只取**最开始**那一条：修复回合也会往对话里塞 role=user 的消息，
    那些是给模型看的纠正说明，不能当成「用户说的话」。
    """
    for m in reversed(msgs):
        if m.get("role") == "user":
            return str(m.get("content") or "")
    return ""


def _system_text(msgs: list[dict]) -> str:
    """把系统提示拼起来。

    用途只有一个：识别「模型把格式模板原样抄回来」。
    只取系统提示，不取用户的原话——复述用户的话是正常的。
    """
    return "\n".join(str(m.get("content") or "") for m in msgs
                     if m.get("role") == "system")


def _same_search(prev_args: list, args: dict) -> bool:
    """这两次调用是不是在查同一件事？

    不用语义判断，两条结构规则：
      1 参数完全一样 -> 同一件事；
      2 同一个参数位上的新值，是旧值的子串（或反过来）
         ——「他」是「他说过什么」的子串：同一件事查得更窄；
         ——「我们 之前」与「他说过什么」互不包含：另一件事，放行。

    为什么要拦：模型查空之后会**把查询词越改越短**再查一遍
    （实测：search_memory("他说过什么") -> 空 -> search_memory("他") -> 还是空），
    多花一整轮往返，什么也没多查到。
    """
    for prev in prev_args:
        if prev == args:
            return True
        for k, v in args.items():
            if not isinstance(v, str) or not v.strip():
                continue
            old = prev.get(k)
            if isinstance(old, str) and old.strip():
                if v.strip() in old or old.strip() in v:
                    return True
    return False


def _retryable(exc: Exception) -> bool:
    """这个失败值得**原样再试一次**吗？

    网络抖了、服务端 5xx、限流——多半是暂时的；
    请求本身有问题（4xx、参数错、预算熔断、隐私拦截）——再试一万次也一样。
    标记由 provider 层打（见 TargetError.retryable）。
    """
    return bool(getattr(exc, "retryable", False))


def _split_status(text: str) -> tuple[str, str]:
    """把工具回执拆成「给模型看的话」和「这是状态回执」。

    前缀是约定好的，所以拆得开——**不靠词表**，
    也不用猜哪句话像是系统在自说自话。
    """
    s = str(text or "")
    if s.startswith(STATUS_PREFIX):
        body = s[len(STATUS_PREFIX):]
        return body, body
    return s, ""


def _emit_event(on_event, event: dict) -> None:
    """发一个引擎事件。事件里不放任何内容——只有动作。"""
    if on_event is None:
        return
    try:
        on_event(event)
    except Exception:
        pass


def _extract_fields(content: str, schema: dict | None) -> dict | None:
    """从散文里按 schema 的字段名抠出结构化结果。

    场景：供应商忽略 tool_choice，模型直接写了「reply: 哇，听着就香」这种带字段名的文本。
    这时按 schema 声明的字段名去找，找到就认。

    找不到就返回 None——宁可说「没提交」，也不要从散文里猜一个结果出来。
    """
    if not content or not schema:
        return None
    from ..llm.protocol import coerce_to_schema, hint_keys, nested, parse_kv_lines
    allowed = set(hint_keys(schema))
    lines = parse_kv_lines(content, allowed=allowed, include_think=True)
    if not lines:
        return None
    data = coerce_to_schema(nested(lines), schema)
    return data or None


def _openai_tool_call(tc: dict) -> dict:
    """把内部的扁平 tool_call 转回供应商要的形状。"""
    return {
        "id": tc.get("id", ""),
        "type": "function",
        "function": {
            "name": tc.get("name", ""),
            "arguments": tc.get("arguments", "") or "",
        },
    }


def _parse_args(raw) -> dict | None:
    if raw is None:
        return None
    if isinstance(raw, dict):
        return raw
    try:
        d = json.loads(raw)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def _as_text(out) -> str:
    if isinstance(out, str):
        return out
    if isinstance(out, (dict, list)):
        return json.dumps(out, ensure_ascii=False)
    return str(out)
