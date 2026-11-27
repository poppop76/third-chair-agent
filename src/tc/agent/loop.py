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
from .channel import Channel, ToolSchema, as_tool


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
    turns: int = 0
    elapsed_ms: float = 0.0
    stopped_because: str = ""
    ok: bool = True
    # 是不是被截断过、然后用更大的预算重来了一次
    retried_after_truncation: bool = False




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


def _delta_adapter(on_event):
    """把 provider 的增量翻译成「回复正文」的增量事件。

    只认 submit 工具的 reply 字段——
    其他工具的中间产物不该出现在用户眼前。
    """
    args: dict[int, str] = {}
    sent = 0

    def cb(kind, payload):
        nonlocal sent
        if kind != "tool":
            return
        idx = int(payload.get("index", 0) or 0)
        if payload.get("name") != "submit":
            return
        args[idx] = args.get(idx, "") + (payload.get("args") or "")
        text = _partial_reply(args[idx])
        if len(text) > sent:
            on_event({"kind": "delta", "text": text[sent:]})
            sent = len(text)

    return cb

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
            on_event=None) -> AgentResult:
        """跑一个 agent 回合。

        两种结束方式：
          1. 模型调用 submit 工具提交结构化结果（submit_schema 给了的时候）；
          2. 模型直接产出文本（没有 submit 工具时）。

        on_event：可选的**通用事件回调**。
            收到 {"kind": "tool", "name": <工具名>} 这类事件。
            引擎不知道谁在听、听了要干什么——
            终端拿它画动效，别的宿主拿它记日志，都互不相干。
            不传就一次都不会调用（零开销）。
        """
        budget = budget or LoopBudget()
        t0 = time.perf_counter()
        target = target or self.client.target_for(purpose, ctx)
        # 流式：只有远端且目标支持时才走。
        # 本地 Ollama 的流式语义不一样，这里不接。
        _streamer = None
        if (on_event is not None and not getattr(target, "is_local", False)
                and hasattr(target, "chat_streaming")):
            _streamer = _delta_adapter(on_event)

        submit_tool = (as_tool("submit", "提交本次任务的最终结果", submit_schema)
                       if submit_schema is not None else None)
        all_tools = [t.to_openai() for t in (tools or [])]
        if submit_tool is not None:
            all_tools.append(submit_tool.to_openai())

        msgs = list(messages)
        calls_made = 0
        text_retries = 0
        result = AgentResult()

        for turn in range(budget.max_turns):
            if (time.perf_counter() - t0) > budget.deadline_s:
                result.stopped_because = "超出总时限"
                break

            # 最后一轮只给 submit。
            #
            # 为什么不能靠 tool_choice 指定：实测 MiniMax **忽略** tool_choice——
            # 明确指定 submit 时它仍然去调 search_memory。
            # 所以可靠的做法是**收窄工具集**：只剩 submit 可调，模型就只能调它。
            # 这一轮是「必须收口」的一轮，把选择权从模型手里拿走。
            is_last = (turn == budget.max_turns - 1)
            if is_last and submit_tool is not None:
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
            call_failed = False
            while True:
                try:
                    if _streamer is not None:
                        res = target.chat_streaming(
                        msgs,
                        tools=openai_tools or None,
                        tool_choice=None,
                        temperature=temperature,
                        max_tokens=turn_tokens,
                        purpose=purpose,
                        on_delta=_streamer,
                    )
                    else:
                        res = target.chat(
                        msgs,
                        tools=openai_tools or None,
                        tool_choice=None,
                        temperature=temperature,
                        max_tokens=turn_tokens,
                        purpose=purpose,
                    )
                except Exception as e:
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

            # 重试过还是被截断：思维链吃光了预算，模型根本没走到提交那一步。
            if res.get("finish_reason") == "length":
                result.stopped_because = "输出被截断（max_tokens 不足）"
                result.ok = False
                break

            result.turns = turn + 1
            content = res.get("content", "") or ""
            tool_calls = res.get("tool_calls") or []

            # submit：结构化提交，循环结束
            for tc in tool_calls:
                if tc.get("name") == "submit":
                    data = _parse_args(tc.get("arguments"))
                    if data is not None:
                        result.data = data
                        result.content = content
                        result.stopped_because = "已提交"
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
                output = self._run_tool(tc, tools, ctx, budget)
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
        if not result.stopped_because:
            result.stopped_because = "达到回合上限"
        return result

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
