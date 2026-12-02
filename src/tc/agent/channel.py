# -*- coding: utf-8 -*-
"""结构化输出通道：用「调用工具」代替「输出 JSON 文本」。

问题：
    传统做法是让模型输出一段 JSON 文本，代码再用正则去抠字段。
    但 JSON 文本的边界是猜出来的——模型多写一句「好的，以下是结果：」，
    或者把 JSON 包在 ```json 里，解析就可能失手。
    更糟的是类型：模型把数字写成字符串，代码要么崩，要么静默拿到错类型。

做法：
    改用 OpenAI 兼容接口的 function calling。模型不再「写」结构化数据，
    而是「调用」一个 submit 工具，把结果作为**参数**提交。
    供应商负责保证参数是合法 JSON 且类型正确——实测 MiniMax-M2.7-highspeed
    在 5 类情绪输入上 5/5 参数类型正确，而同一模型对 response_format
    的 json_schema 是完全忽略的。

兼容：
    不支持 function calling 的供应商（部分本地小模型）自动退回
    「提示里写死格式 + 文本解析」，走行式协议那条老路。
    也就是说：这是一个**增强**，不是**依赖**。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..llm.protocol import coerce_to_schema, hint_keys, nested, parse_kv_lines


@dataclass
class ToolSchema:
    """一个可调用工具的声明。

    name         工具名
    description  给模型看的说明（决定它会不会用、怎么用）
    parameters   JSON Schema，描述参数形状
    """

    name: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)

    def to_openai(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters or {"type": "object", "properties": {}},
            },
        }


def _tool_args(call: dict) -> str:
    """从一条 tool_call 里取出参数串。

    Target 层统一返回扁平形状 {id, name, arguments}，
    但不同供应商的原生形状不完全一致（有的把 name/arguments 嵌在 function 里），
    所以两种都认。
    """
    if "arguments" in call:
        return call.get("arguments") or ""
    fn = call.get("function") or {}
    return fn.get("arguments") or ""


def as_tool(name: str, description: str, schema: dict[str, Any]) -> ToolSchema:
    """从一份 JSON Schema 造一个工具声明。

    这是最常见的用法：模型要提交的结构化结果，本身就是一份 JSON Schema。
    """
    return ToolSchema(name=name, description=description, parameters=schema)


@dataclass
class ChannelResult:
    """一次结构化提交的结果。"""

    data: dict[str, Any] | None = None
    ok: bool = False
    reason: str = ""
    raw_content: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    # 供应商返回的用量。成本核算与缓存命中率都要靠它——
    # 少了这一项，评测表上的「本次成本」永远是 0，
    # 而 0 看起来像是「免费」，其实是没采到。
    usage: dict = field(default_factory=dict)
    finish_reason: str = ""

    def get(self, key: str, default=None):
        if not isinstance(self.data, dict):
            return default
        return self.data.get(key, default)


class Channel:
    """结构化输出通道。

    它只做一件事：让模型把一份结构化结果交回来，并且交回来的类型是对的。
    怎么让模型交（工具调用还是文本协议）是它的内部选择。
    """

    def __init__(self, client, *, submit_tool: ToolSchema,
                 tool_choice: str = "auto") -> None:
        self.client = client
        self.submit_tool = submit_tool
        self.tool_choice = tool_choice

    # ---------- 能力探测 ----------
    def supports_tools(self, target) -> bool:
        """目标是否支持 function calling。

        探测一次就缓存：工具调用比普通请求贵，探测不该反复付。
        """
        cache = getattr(target, "_tc_tool_support", None)
        if cache is not None:
            return cache
        ok = True
        try:
            probe = ToolSchema(
                name="submit",
                description="提交结果",
                parameters={"type": "object",
                            "properties": {"value": {"type": "string"}},
                            "required": ["value"]},
            )
            res = target.chat(
                [{"role": "user", "content": "请调用 submit 提交 value=ok"}],
                tools=[probe.to_openai()],
                tool_choice={"type": "function", "function": {"name": "submit"}},
                temperature=0.0, max_tokens=400, purpose="probe",
            )
            calls = res.get("tool_calls") or []
            # Target 层统一返回扁平形状 {id, name, arguments}——
            # 供应商各自的原生格式在 providers/ 里已经归一化过了。
            ok = bool(calls) and bool(calls[0].get("arguments"))
        except Exception:
            ok = False
        try:
            setattr(target, "_tc_tool_support", ok)
        except Exception:
            pass
        return ok

    # 结构化输出至少要给这么多 token。
    #
    # 推理模型的思维链和最终结果共用 max_tokens。
    # 给小了会截断在思维链里——输出里既没有工具调用也没有正文，
    # 看起来像「模型没配合」，其实是预算不够。
    # 这个下限是**推理模型**的实测值；非推理模型用不了这么多，自然不会超。
    MIN_TOKENS = 1000

    # ---------- 主入口 ----------
    def submit(self, messages: list[dict], *, schema: dict[str, Any] | None = None,
               purpose: str = "chat", temperature: float = 0.35,
               max_tokens: int = 800, ctx=None,
               target=None) -> ChannelResult:
        """让模型提交一份结构化结果。

        优先走 function calling；不支持则退回文本协议。
        两条路都按 schema 清洗类型（转不了的字段丢弃，绝不猜）。
        """
        target = target or self.client.target_for(purpose, ctx)
        # 闸门：隐私 + 预算。结构化调用也是远端调用，一样要数。
        # 假 client（测试里那些）没有 _guard —— 那时跳过。
        guard = getattr(self.client, "_guard", None)
        if guard is not None:
            guard(target, ctx)
        max_tokens = max(max_tokens, self.MIN_TOKENS)
        if self.supports_tools(target):
            return self._submit_by_tool(target, messages, schema, purpose,
                                        temperature, max_tokens, ctx)
        return self._submit_by_text(target, messages, schema, purpose,
                                    temperature, max_tokens, ctx)

    def _record_usage(self, res, purpose: str, target) -> None:
        """把这次调用的用量记到 client 的账本上。

        为什么 Channel 要自己记：结构化调用走的是 **target 直连**
        （不经过 client.chat），而它占了每轮调用的一大半——
        情绪判定、记忆提取、审稿各一次。
        不在这里记的话，宿主看到的 token 与缓存命中率
        只有主回复那一路，账单会差好几倍。
        """
        rec = getattr(self.client, "record_usage", None)
        if rec is None:
            return
        try:
            rec(res, purpose, target)
        except Exception:
            # 观测不许把主流程带崩。
            pass

    # ---------- 路径一：function calling ----------
    def _submit_by_tool(self, target, messages, schema, purpose, temperature,
                        max_tokens, ctx) -> ChannelResult:
        tool = self.submit_tool
        if schema is not None:
            tool = ToolSchema(name=tool.name, description=tool.description,
                              parameters=schema)
        try:
            res = target.chat(
                messages,
                tools=[tool.to_openai()],
                # 只给 submit 一个工具 + 指定它，模型没有别的选择。
                #
                # 为什么不靠 tool_choice：实测 MiniMax **忽略** tool_choice——
                # 明确指定 submit 时，它仍然去调 search_memory。
                # 所以「只暴露一个工具」才是可靠的做法：
                # 模型没有别的可调，就只能调它。
                tool_choice={"type": "function", "function": {"name": tool.name}},
                temperature=temperature, max_tokens=max_tokens,
                purpose=purpose,
            )
        except Exception as e:
            return ChannelResult(ok=False, reason=f"工具调用失败: {e}")

        self._record_usage(res, purpose, target)
        usage = res.get("usage") or {}
        calls = res.get("tool_calls") or []
        if not calls:
            # 模型没用工具，直接写了正文。
            #
            # 这在 MiniMax 上实测约 7% 的轮次发生——
            # 它**忽略** tool_choice，哪怕只暴露一个工具也照样写散文。
            #
            # 所以这里不能直接判失败：正文可能正是我们要的格式。
            # 重试提示里写的是「输出四行」，模型照做写成了纯文本——
            # 提示与通道不一致的时候，只有这一条路能接住。
            parsed_text = self._parse_text(res.get("content", "") or "", schema)
            if parsed_text:
                return ChannelResult(data=parsed_text, ok=True, usage=usage,
                                     finish_reason=res.get("finish_reason", ""),
                                 raw_content=res.get("content", "") or "")

            # 截断要单独报出来。
            # 推理模型的思维链会吃掉 max_tokens，一旦被截断，
            # 输出里既没有工具调用也没有正文——不是「模型没提交」，
            # 是「模型还没来得及提交」。这两种情况要分开，
            # 否则调用方会以为是自己给的预算不够之外的原因。
            reason = "模型未提交结构化结果"
            if res.get("finish_reason") == "length":
                reason = "输出被截断（max_tokens 不足以容纳思维链 + 结果）"
            return ChannelResult(
                ok=False, reason=reason, usage=usage,
                finish_reason=res.get("finish_reason", ""),
                raw_content=res.get("content", "") or "")

        raw_args = _tool_args(calls[0])
        try:
            data = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        except (json.JSONDecodeError, TypeError, ValueError):
            return ChannelResult(ok=False, reason="工具参数不是合法 JSON",
                                 usage=usage,
                                 finish_reason=res.get("finish_reason", ""),
                                 raw_content=res.get("content", "") or "",
                                 tool_calls=calls)
        if not isinstance(data, dict):
            return ChannelResult(ok=False, reason="工具参数不是对象",
                                 usage=usage, tool_calls=calls)
        cleaned = coerce_to_schema(data, schema) if schema else data
        if schema is not None and not cleaned:
            return ChannelResult(ok=False, reason="提交内容不符合 schema",
                                 usage=usage,
                                 finish_reason=res.get("finish_reason", ""),
                                 raw_content=res.get("content", "") or "",
                                 tool_calls=calls)
        return ChannelResult(data=cleaned, ok=True, usage=usage,
                             finish_reason=res.get("finish_reason", ""),
                             raw_content=res.get("content", "") or "",
                             tool_calls=calls)

    # ---------- 路径二：文本协议（不支持 function calling 时） ----------
    def _submit_by_text(self, target, messages, schema, purpose, temperature,
                        max_tokens, ctx) -> ChannelResult:
        try:
            res = target.chat(messages, schema=schema, temperature=temperature,
                              max_tokens=max_tokens, purpose=purpose)
        except Exception as e:
            return ChannelResult(ok=False, reason=f"调用失败: {e}")

        self._record_usage(res, purpose, target)
        content = res.get("content", "") or ""
        usage = res.get("usage") or {}
        # 有些供应商把解析结果放在 res["parsed"] 里（Client 已经解析过）
        parsed = res.get("parsed")
        if isinstance(parsed, dict) and parsed:
            return ChannelResult(data=parsed, ok=True, usage=usage,
                                 finish_reason=res.get("finish_reason", ""),
                                 raw_content=content)

        data = self._parse_text(content, schema)
        if not data:
            reason = "输出无法解析为结构化结果"
            if res.get("finish_reason") == "length":
                reason = "输出被截断（max_tokens 不足以容纳思维链 + 结果）"
            return ChannelResult(ok=False, reason=reason, usage=usage,
                                 finish_reason=res.get("finish_reason", ""),
                                 raw_content=content)
        return ChannelResult(data=data, ok=True, usage=usage,
                             finish_reason=res.get("finish_reason", ""),
                             raw_content=content)

    @staticmethod
    def _parse_text(content: str, schema: dict | None) -> dict | None:
        """从纯文本里按 schema 解析出结构化结果。

        行式协议：模型写「A.feeling: 有点委屈」这样的行，
        按 schema 允许的键名去找，找到就认。
        """
        if not content or not schema:
            return None
        allowed = set(hint_keys(schema))
        lines = parse_kv_lines(content, allowed=allowed, include_think=True)
        if not lines:
            return None
        return coerce_to_schema(nested(lines), schema) or None
