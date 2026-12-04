"""模型调用目标。

每个供应商实现同一个 Target 接口（附录 A.3）。能力层只认识 Target，
不感知供应商——这是 4.4.8 的要求：换供应商 = 改配置 + 跑契约测试。
"""

from __future__ import annotations

from contextvars import ContextVar

# 调用观察点（可选）。
#
# 挂在 target 层而不是 client 层：
#     结构化调用（情绪判定 / 记忆提取 / 审稿）不走 client.chat，
#     它们直接调 target.chat，而那几条占了每轮调用的一大半。
#     target.chat 才是唯一漏斗——每个供应商实现里都调了 self._record。
#
# ContextVar 而不是普通属性：一轮对话在同一个线程里跑，
# 但两轮对话可能并发，普通属性会互相覆盖。
TRACE_OBSERVER: ContextVar = ContextVar("tc_trace_observer", default=None)

import json
import random
import re
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from ...core.protocol import Span
from ..protocol import strip_think
from ...infra.http import (
    RETRYABLE_STATUS, HttpError, TransportError, post_json, post_sse, post_stream,
)


def _retryable(exc: Exception) -> bool:
    """这个错误值得原样再试一次吗？"""
    if isinstance(exc, HttpError):
        return exc.status in RETRYABLE_STATUS or exc.status >= 500
    if isinstance(exc, TransportError):
        # 「连不上」**不**在回合层重试：
        # HTTP 层已经把这个节点的每个 IP 都轮过一遍了，
        # 再来一次是同样的结果——快速失败比反复试快。
        # （服务在、只是不痛快：429/5xx，那才值得再试。）
        return False
    if isinstance(exc, TargetError):
        return bool(exc.retryable)
    return False


from ..usage import Usage, normalize_usage  # noqa: E402


class TargetError(RuntimeError):
    """模型调用失败。上层据此决定重试还是降级。

    retryable：这个失败值得**原样再试一次**吗？
        True  = 网络抖了 / 服务端 5xx / 限流——多半是暂时的；
        False = 请求本身有问题（4xx、参数错、预算熔断、隐私拦截），
                再试一百次也是一样的结果。
    上层拿这个标记决定：再试一次，还是直接降级。
    """

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


@runtime_checkable
class Target(Protocol):
    name: str
    is_local: bool
    supports_json_schema: bool

    def chat(self, messages: list[dict[str, Any]], *, schema: dict | None = None,
             temperature: float = 0.35, max_tokens: int = 400,
             timeout_s: float = 30.0, purpose: str = "chat",
             tools: list[dict[str, Any]] | None = None,
             tool_choice: Any = None) -> dict[str, Any]: ...


@dataclass
class BaseTarget:
    name: str = "base"
    is_local: bool = False
    supports_json_schema: bool = False
    span_log: Any = None

    def _record(self, purpose: str, payload: dict, elapsed_ms: float,
                status: str = "ok") -> None:
        """把这次调用的用量记进 span。

        缓存字段也在里面（cache_hit_tokens / cache_miss_tokens /
        cache_hit_ratio）——**不记的话没人知道缓存有没有命中**，
        而提示词一改前缀就可能悄悄掉到 0。

        这里也是**调用链的采集点**：
        target.chat 是唯一漏斗，每次调用都会经过 _record，
        所以「这一轮调了几次模型、每次多少 token、思维链是什么」
        在这里一次不漏地记下来。
        """
        # ---- 调用链观察点（先于 span 记，因为它是给人看的）----
        obs = TRACE_OBSERVER.get()
        if obs is not None:
            try:
                u = payload.get("usage") or {}
                obs(purpose=purpose,
                    content=str(payload.get("content", "") or ""),
                    usage=u if isinstance(u, dict) else {},
                    model=str(payload.get("model", "") or ""),
                    duration_ms=elapsed_ms)
            except Exception:
                # 观察点挂了不影响对话——它只是给人看的东西。
                pass
        if self.span_log is None:
            return
        u = Usage.from_payload(payload.get("usage", {}),
                               purpose=purpose, target=self.name,
                               model=payload.get("model", ""))
        self.span_log.write(Span(
            name="generate",
            attributes={
                "target": self.name, "purpose": purpose,
                "model": payload.get("model", ""),
                "in_tokens": u.prompt_tokens,
                "out_tokens": u.completion_tokens,
                "cache_hit_tokens": u.cache_hit_tokens,
                "cache_miss_tokens": u.cache_miss_tokens,
                "cache_hit_ratio": round(u.cache_hit_ratio, 4),
            },
            status=status, duration_ms=elapsed_ms,
        ))


class OllamaTarget(BaseTarget):
    """本地 Ollama。承担日常陪伴、情绪判定、事实抽取、主动消息（4.4.1）。"""

    def __init__(self, base_url: str, model: str, *, span_log=None,
                 supports_json_schema: bool = True,
                 timeout_s: float = 30.0) -> None:
        super().__init__(name=f"ollama:{model}", is_local=True,
                         supports_json_schema=supports_json_schema)
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.span_log = span_log
        self.timeout_s = timeout_s

    def _payload(self, messages, schema, temperature, max_tokens, stream):
        p: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": stream,
            "options": {
                "temperature": temperature,
                "num_ctx": 8192,
                "top_p": 0.9,
                "repeat_penalty": 1.05,
                "num_predict": max_tokens,
            },
        }
        if schema is not None and self.supports_json_schema:
            p["format"] = schema
        return p

    @property
    def _tool_result(self):  # pragma: no cover - 占位，保持结构清晰
        return None

    def chat(self, messages, *, schema=None, temperature=0.35, max_tokens=400,
             timeout_s=None, purpose="chat", tools=None, tool_choice=None) -> dict[str, Any]:
        import time
        t0 = time.perf_counter()
        payload = self._payload(messages, schema, temperature, max_tokens, False)
        if tools:
            payload["tools"] = tools
            if tool_choice is not None:
                payload["tool_choice"] = tool_choice
        try:
            data = post_json(f"{self.base_url}/api/chat", payload,
                             timeout=timeout_s or self.timeout_s)
        except HttpError as e:
            self._record(purpose, payload, (time.perf_counter() - t0) * 1000, "error")
            raise TargetError(f"ollama 调用失败: {e}",
                              retryable=_retryable(e)) from e
        except Exception as e:
            self._record(purpose, payload, (time.perf_counter() - t0) * 1000, "error")
            raise TargetError(f"无法连接 Ollama（{self.base_url}）：{e}") from e
        self._record(purpose, {**payload, "usage": data.get("usage", {})},
                     (time.perf_counter() - t0) * 1000)
        return {
            "content": (data.get("message") or {}).get("content", ""),
            "usage": normalize_usage(data.get("usage", {})),
            "raw": data,
        }

    def chat_stream(self, messages, *, schema=None, temperature=0.35,
                    max_tokens=400, timeout_s=None, purpose="chat"):
        payload = self._payload(messages, schema, temperature, max_tokens, True)
        for chunk in post_stream(f"{self.base_url}/api/chat", payload,
                                 timeout=timeout_s or self.timeout_s):
            yield chunk


def _has_image(messages) -> bool:
    """这一轮的消息里有没有图片。

    只看 OpenAI 兼容的多模态形状：
        {"type": "image_url", ...}
    """
    for m in messages or []:
        content = m.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    return True
    return False


class OpenAICompatibleTarget(BaseTarget):
    """远端大模型（OpenAI 兼容接口）。承担冲突翻译等低频高判断的调用。

    注意 is_local = False：任何含私密层内容的请求都会在 client.py 的隐私闸门
    处被拒绝（4.4.2）。
    """

    def __init__(self, base_url: str, model: str, api_key: str, *,
                 span_log=None, supports_json_schema: bool = True,
                 timeout_s: float = 30.0, max_output_tokens: int = 2000,
                 extra_headers: dict[str, str] | None = None,
                 include_stream_usage: bool = True,
                 fast_model: str = "") -> None:
        super().__init__(name=f"remote:{model}", is_local=False,
                         supports_json_schema=supports_json_schema)
        self.base_url = base_url.rstrip("/")
        self.model = model
        # 快模型（可选）：这一轮没有图片时用它。
        # 同一个端点、同一个 key —— 只是一个更快的档位。
        self.fast_model = fast_model or ""
        self.api_key = api_key
        self.span_log = span_log
        self.timeout_s = timeout_s
        self.max_output_tokens = max_output_tokens
        # 有些 OpenAI 兼容端点要求额外的头（如组织标识、网关签名）。
        # 插件化之后宿主项目一定会遇到这个需求，所以这里留口子。
        self.extra_headers = dict(extra_headers or {})
        # 流式要不要带 usage。
        #
        # 为什么需要显式要：**OpenAI 兼容的流式默认不返回 usage**，
        # 不显式带上 stream_options.include_usage 的话，
        # 流式这一路的 token 与缓存命中全是黑的——
        # 而流式恰恰是陪伴对话的主路径（回复走的那次调用）。
        # 端点不认这个参数时把它关掉（见 config: llm_remote.include_stream_usage）。
        self.include_stream_usage = bool(include_stream_usage)

    def _headers(self) -> dict[str, str]:
        h = {"Authorization": f"Bearer {self.api_key}"}
        h.update(self.extra_headers)
        return h

    def _model_for(self, messages) -> str:
        """这一轮用哪个模型。

        为什么要有 fast_model：
            deepseek-flash **支持视觉**（能真的看见用户发来的图），
            但它是**推理模型**——思维链占时间，
            实测首字延迟中位 5.4 秒，而 deepseek-chat 只要 1.4 秒。
            而**大部分轮次没有图**。

            所以：有图 -> 视觉模型（必须）；
                 没图 -> 快模型（同样的 API key，同样的端点）。
            代价是两个模型两个缓存池，命中率会摊薄一点。

        没配 fast_model 时一律用主模型。
        """
        fast = getattr(self, "fast_model", "") or ""
        if not fast:
            return self.model
        if _has_image(messages):
            return self.model
        return fast

    def _payload(self, messages, schema, temperature, max_tokens,
                 tools=None, tool_choice=None):
        # 推理模型（MiniMax-M3 / DeepSeek-R1 一类）的思维链也算在 max_tokens 里，
        # 给小了会出现 finish_reason=length，内容被截断。
        p: dict[str, Any] = {
            "model": self._model_for(messages),
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            p["tools"] = tools
            if tool_choice is not None:
                p["tool_choice"] = tool_choice
        if schema is not None:
            if self.supports_json_schema:
                p["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "tc_output", "schema": schema, "strict": True},
                }
            # 不支持 schema 的供应商就别发 response_format ——
            # MiniMax 会忽略它，但发过去没意义；格式由提示词里的行式说明负责
        return p

    def chat_streaming(self, messages, *, schema=None, temperature=0.35,
                       max_tokens=400, timeout_s=None, purpose="chat",
                       tools=None, tool_choice=None,
                       on_delta=None) -> dict[str, Any]:
        """流式调用。**返回形状与 chat() 完全一致**，调用方可以互换。

        on_delta(kind, payload)：
            ("content", str)   正文增量
            ("tool", {"index": int, "name": str, "args": str})
                工具调用增量；name 只在第一次出现时带，args 是增量片段。

        为什么要有 tool 增量：**本项目的可见回复不在正文里**，
        它在 submit 工具的 arguments（JSON 的 reply 字段）里。
        只流正文的话，用户看到的仍然是空的。
        """
        import time
        import random
        t0 = time.perf_counter()
        payload = self._payload(messages, schema, temperature, max_tokens,
                                tools, tool_choice)
        payload["stream"] = True
        # 要 usage（token 数与缓存命中都在里面）。
        if self.include_stream_usage:
            payload["stream_options"] = {"include_usage": True}
        # 同一句话连续问三次，模型很容易给出逐字相同的回复；
        # 每次给一个随机 seed，至少让「同输入复现」不再必然发生。
        # 只加在流式回复上；工具/判定调用仍保持确定性。
        # （非流式的 chat() 也加了，同样只限 purpose="chat"。）
        payload["seed"] = random.randrange(1, 2**31 - 1)
        chunks: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        names: dict[int, str] = {}
        finish_reason = ""
        usage: dict[str, Any] = {}
        try:
            for event in post_sse(f"{self.base_url}/chat/completions", payload,
                                  timeout=timeout_s or self.timeout_s,
                                  headers=self._headers()):
                if event.get("usage"):
                    usage = event["usage"]
                choices = event.get("choices") or []
                if not choices:
                    continue
                ch = choices[0]
                if ch.get("finish_reason"):
                    finish_reason = ch["finish_reason"]
                delta = ch.get("delta") or {}
                text = delta.get("content") or ""
                if text:
                    chunks.append(text)
                    if on_delta is not None:
                        on_delta("content", text)
                for tc in (delta.get("tool_calls") or []):
                    ti = int(tc.get("index", 0) or 0)
                    while len(tool_calls) <= ti:
                        tool_calls.append({"id": "", "name": "", "arguments": ""})
                    slot = tool_calls[ti]
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    frag = fn.get("arguments") or ""
                    name = fn.get("name") or ""
                    if name and not names.get(ti):
                        names[ti] = name
                        slot["name"] = name
                    if frag:
                        slot["arguments"] += frag
                    if on_delta is not None and (name or frag):
                        on_delta("tool", {"index": ti,
                                          "name": names.get(ti, ""),
                                          "args": frag})
        except HttpError as e:
            raise TargetError(f"远端流式调用失败: {e}",
                              retryable=_retryable(e)) from e
        except Exception as e:
            # 上层可以在增量回调里主动中断这一轮
            #（比如流到一半发现这段回复不是给用户看的）。
            # 那种异常带 abort_stream 标记，要**原样**抛出去——
            # 包成 TargetError 会被上层当成网络故障去重试，
            # 于是已经作废的那段又被打一遍。
            if getattr(e, "abort_stream", False):
                raise
            raise TargetError(f"远端流式不可达: {e}",
                              retryable=_retryable(e)) from e
        total_ms = (time.perf_counter() - t0) * 1000
        self._record(purpose, {**payload, "usage": usage}, total_ms)
        content = "".join(chunks)
        return {"content": content, "usage": normalize_usage(usage),
                "tool_calls": tool_calls,
                "finish_reason": finish_reason, "raw": {}}


    def chat(self, messages, *, schema=None, temperature=0.35, max_tokens=400,
             timeout_s=None, purpose="chat", tools=None, tool_choice=None) -> dict[str, Any]:
        import time
        t0 = time.perf_counter()
        payload = self._payload(messages, schema, temperature, max_tokens,
                                tools, tool_choice)
        # 生成回复这一路要**每次都不一样**。
        #
        # 为什么：同一句话问两次，非流式路径原本必然逐字相同
        # （供应商在参数相同、输入相同时是确定性的）——
        # 实测「私密倾诉」三次一模一样，三次走的都是非流式。
        # 流式那一路早就加了随机 seed，非流式漏了。
        #
        # 为什么只对 purpose="chat" 加：判定、提取、审稿要的是
        # **稳定**——同样的话该得出同样的结论，
        # 随机化会让「这轮判 withdrawn、下轮判 neutral」这种
        # 摇摆混进产品行为里。
        if purpose == "chat" and temperature > 0.3:
            payload["seed"] = random.randrange(1, 2**31 - 1)
        try:
            data = post_json(f"{self.base_url}/chat/completions", payload,
                             timeout=timeout_s or self.timeout_s, headers=self._headers())
        except HttpError as e:
            self._record(purpose, payload, (time.perf_counter() - t0) * 1000, "error")
            raise TargetError(f"远端调用失败: {e}",
                              retryable=_retryable(e)) from e
        except Exception as e:
            self._record(purpose, payload, (time.perf_counter() - t0) * 1000, "error")
            raise TargetError(f"远端不可达: {e}",
                              retryable=_retryable(e)) from e
        choices = data.get("choices") or []
        content = ""
        tool_calls: list[dict[str, Any]] = []
        finish_reason = ""
        if choices:
            msg = choices[0].get("message") or {}
            content = msg.get("content") or ""
            finish_reason = choices[0].get("finish_reason") or ""
            for tc in (msg.get("tool_calls") or []):
                fn = tc.get("function") or {}
                tool_calls.append({
                    "id": tc.get("id", ""),
                    "name": fn.get("name", ""),
                    "arguments": fn.get("arguments", ""),
                })
        self._record(purpose, {**payload, "usage": data.get("usage", {})},
                     (time.perf_counter() - t0) * 1000)
        # finish_reason 必须带出来：
        # finish_reason == "length" 意味着输出被截断——
        # 对推理模型来说，截断往往发生在思维链里，结果是**根本没提交**。
        # 不看这个字段，会把「没提交」误当成「提交了空结果」。
        return {"content": content, "usage": normalize_usage(data.get("usage", {})),
                "tool_calls": tool_calls, "finish_reason": finish_reason,
                "raw": data}

    def chat_stream(self, messages, *, schema=None, temperature=0.35,
                    max_tokens=400, timeout_s=None, purpose="chat"):
        """流式调用。逐个吐出增量文本，用于测首 token 延迟与做增量渲染。

        返回：
            content     拼起来的完整内容（含思维链）
            answer      剥掉思维链之后的正文
            first_ms    **正文**的首 token 延迟
            think_ms    思维链结束的时刻（推理模型的思考耗时）
            total_ms    整轮延迟

        为什么 first_ms 要按正文算：推理模型（MiniMax-M3 / DeepSeek-R1）
        会把 <think> 推理过程**当作正文内容**流式下发。
        用户看到的第一段文字因此不是答案，而是模型的思考过程。
        按「第一个增量」计时会把这个思考耗时算进首 token，
        但它不构成用户可用的信息——只有正文的第一段才值得渲染。
        """
        import time
        t0 = time.perf_counter()
        first_ms = None
        think_ms = None
        chunks: list[str] = []
        payload = self._payload(messages, schema, temperature, max_tokens)
        payload["stream"] = True
        try:
            for event in post_sse(f"{self.base_url}/chat/completions", payload,
                                  timeout=timeout_s or self.timeout_s,
                                  headers=self._headers()):
                choices = event.get("choices") or []
                if not choices:
                    continue
                delta = (choices[0].get("delta") or {}).get("content") or ""
                if not delta:
                    continue
                chunks.append(delta)
                if first_ms is None and not _in_think("".join(chunks)):
                    first_ms = (time.perf_counter() - t0) * 1000
                if think_ms is None and "</think>" in "".join(chunks):
                    think_ms = (time.perf_counter() - t0) * 1000
        except HttpError as e:
            raise TargetError(f"远端流式调用失败: {e}") from e
        except Exception as e:
            raise TargetError(f"远端流式不可达: {e}") from e
        total_ms = (time.perf_counter() - t0) * 1000
        self._record(purpose, payload, total_ms)
        content = "".join(chunks)
        return {
            "content": content,
            "answer": strip_think(content),
            "first_ms": first_ms if first_ms is not None else total_ms,
            "think_ms": think_ms if think_ms is not None else 0.0,
            "total_ms": total_ms,
            "usage": {},
            "raw": {},
        }


def _in_think(text: str) -> bool:
    """当前累积文本是否还停在思维链里。"""
    return "<think>" in text and "</think>" not in text


def _pick_tool(by_name: dict, tool_choice) -> str:
    """按 tool_choice 决定调哪个工具。

    tool_choice 可能是：
      - {"type": "function", "function": {"name": "submit"}}  指定某个函数
      - "auto" / None                                        让模型自己选
    mock 在 auto 情况下选第一个（确定性），这样测试可复现。
    """
    if isinstance(tool_choice, dict):
        fn = tool_choice.get("function") or {}
        name = fn.get("name")
        if name and name in by_name:
            return name
    if isinstance(tool_choice, str) and tool_choice in by_name:
        return tool_choice
    return next(iter(by_name), "")


def _mock_value(name: str, spec: dict):
    """按 schema 类型造一个说得通的 mock 值。

    注意必填的字符串参数要给出**非空**值：
    真实模型调用 search_memory 时一定会给检索词，
    mock 给空串会让工具返回「检索词为空」，
    于是 agent 循环在本地测的是一条真实模型不会走的路径。
    """
    t = spec.get("type", "string")
    if t == "boolean":
        return False
    if t == "number":
        return 0.0
    if t == "integer":
        return 0
    if t == "array":
        return []
    if t == "object":
        out = {}
        for k, v in (spec.get("properties") or {}).items():
            out[k] = _mock_value(k, v)
        return out
    if name == "feeling":
        return "听起来有点委屈"
    if name == "need":
        return "想被认真听见"
    if name == "query":
        return "最近的安排"
    if name == "value":
        return "ok"
    if name == "direct":
        # 形态复核：mock 默认给的回复就是一句直接对用户说的话，
        # 所以这里必须给 true——
        # 给 false 会让所有基于 mock 的路径都被闸门判不合格。
        return True
    return ""


class MockTarget(BaseTarget):
    """确定性假目标。用于自动化测试，以及 Ollama 尚未就绪时先跑通管道。

    它刻意模拟真实目标的几种关键性质：会超时、会返回非法 JSON、会返回带禁止词的文本，
    以及 echo 模式下会把输入原样复述（模拟「模型把私密内容说漏了」）。
    """

    def __init__(self, name: str = "mock", *, is_local: bool = True,
                 fail: bool = False, garbage: bool = False, echo: bool = False,
                 span_log=None) -> None:
        super().__init__(name=name, is_local=is_local, supports_json_schema=True)
        self.fail = fail
        self.garbage = garbage
        # echo: 回显全部消息（含作为系统消息注入的记忆片段）。
        # 真实模型不会逐字回显，但这正是审计要能发现的情形：
        # 如果输出里出现了私密原文，U-04 必须报警。
        self.echo = echo
        self.span_log = span_log
        self.calls: list[dict] = []

    @staticmethod
    def _echo_text(messages) -> str:
        """回显**用户说的话**，不含系统提示、不含工具回执。

        真实泄露的样子是「模型把听到的东西原样复述进回复」。
        系统提示不在里面——那部分是协议，
        「把协议原文抄回来」是另一种故障，形态闸门会先拦掉它；
        工具回执也不在里面——那是系统内部状态，
        同样由形态闸门拦（见 agent/guard.py 的 status_quote）。
        """
        parts = [str(m.get("content") or "") for m in messages
                 if m.get("role") == "user"]
        return "\n".join(p for p in parts if p)

    def chat(self, messages, *, schema=None, temperature=0.35, max_tokens=400,
             timeout_s=30.0, purpose="chat", tools=None, tool_choice=None) -> dict[str, Any]:
        import time
        _t0 = time.perf_counter()
        self.calls.append({"messages": messages, "purpose": purpose})
        if self.fail:
            raise TargetError("mock: 故意失败")
        if self.garbage:
            return {"content": "这不是 JSON", "usage": {}, "raw": {}}

        # 有工具时按 function calling 的形状返回：参数是合法 JSON，类型正确。
        # 这让 mock 路径与真实供应商路径行为一致——
        # 否则本地 mock 测通、接上真实模型就崩，是最难查的一类问题。
        joined = " ".join(str(m.get("content", "")) for m in messages)
        last_user = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last_user = str(m.get("content", ""))
                break

        if tools:
            # mock 必须和真实供应商产出同样形状、同样类型的结果，
            # 否则本地测得通、接上真实模型就崩——这是最难查的一类问题。
            #
            # 关键：要认 tool_choice。真实供应商被指定了某个函数时只调那个，
            # mock 如果不认，就会永远返回工具列表里的第一个——
            # 那 agent 循环在本地跑得通，接上真模型却完全不是一条路。
            by_name = {t["function"]["name"]: t["function"] for t in tools}
            want = _pick_tool(by_name, tool_choice)
            if tool_choice is None or (isinstance(tool_choice, str)
                                       and tool_choice == "auto"):
                # auto 模式下模拟真实 agent 的行为：
                # 先查工具，拿到结果之后再提交。
                # 真实模型不会永远卡在同一个工具上，
                # mock 若不这样，agent 循环在本地就会一直打转。
                seen_result = any(m.get("role") == "tool" for m in messages)
                if seen_result and "submit" in by_name:
                    want = "submit"
                elif not seen_result:
                    others = [n for n in by_name if n != "submit"]
                    if others:
                        want = others[0]
            fn = by_name.get(want) or {}
            props = (fn.get("parameters") or {}).get("properties") or {}
            args: dict = {}
            for pname, pspec in props.items():
                args[pname] = _mock_value(pname, pspec)
            if want == "submit":
                if "reply" in args:
                    args["reply"] = "嗯，听起来不太顺。愿意多说说吗？"
                if "state" in args:
                    args["state"] = "neutral"
                if "passes" in args:
                    args["passes"] = True
                if "issues" in args:
                    args["issues"] = []
                if "worth" in args:
                    args["worth"] = False
                if "summary" in args:
                    args["summary"] = "mock 审稿"
                if "valence" in args:
                    args["valence"] = -0.3
                if "intensity" in args:
                    args["intensity"] = 0.4
                if "worth_remembering" in args:
                    # mock 以前一律 False，于是**永远不会产生待确认卡片**——
                    # 卡片 -> 确认 -> 落盘这条链在本地/CI 从来没被跑过。
                    # 现在按真实提取器的形状回，卡片那半边才测得到。
                    args["worth_remembering"] = True
                if "wants_continue" in args:
                    args["wants_continue"] = True
                if "addressing_partner" in args:
                    args["addressing_partner"] = False
                if "memory_content" in args:
                    # 真实提取器也是从对话里提一句出来；
                    # 这里拿用户的最后一句当提取结果，够跑通管道。
                    args["memory_content"] = (last_user or "").strip()[:120]
                if "memory_type" in args:
                    args["memory_type"] = "事件"
                if "relay_text" in args:
                    # 只在「与对方有关」的信号出现时给一句提醒——
                    # 对应真实提示词里的触发条件。
                    # 这样提醒卡那条路径也能被自动化测到，
                    # 而不会让每一轮都凭空多出一张提醒卡。
                    sig = last_user or ""
                    args["relay_text"] = (
                        "上次说好的那家店，最近好像一直没定下来"
                        if any(w in sig for w in ("陪", "提醒", "多陪"))
                        else "")
                # 主动消息的正文与依据：真实模型写的是非空散文，
                # mock 给空串会让这条路在本地完全测不了。
                if "message" in args:
                    args["message"] = "刚看到日历上那个空档，说好的美术馆还去吗？"
                if "basis" in args:
                    args["basis"] = "想起我们约好一起去美术馆这件事。"
            if "A" in args and isinstance(args["A"], dict):
                args["A"] = {"feeling": "听起来有点委屈", "need": "想被认真听见"}
                args["B"] = {"feeling": "可能有点紧绷", "need": "想被好好听见"}
            # echo 模式：把**读到的东西**塞进 reply，
            # 模拟「模型把检索到的私密片段复述出来」。
            # 这是泄露审计 U-04 要抓的情形。
            #
            # 这里复述的是工具结果，不是整条提示词：
            # 真实泄露长的是「把私密内容复述进回复」这个样子；
            # 「把协议原文抄回来」是另一种故障，形态闸门会先拦掉它。
            if self.echo and "reply" in args:
                args["reply"] = self._echo_text(messages) or joined
            mock_payload = {"content": "", "usage": {"prompt_tokens": 120,
                                                     "completion_tokens": 40},
                            "raw": {}}
            self._record(purpose, mock_payload,
                         (time.perf_counter() - _t0) * 1000)
            return {**mock_payload,
                    "tool_calls": [{"id": "mock_call_1", "name": want,
                                    "arguments": json.dumps(args, ensure_ascii=False)}]}

        props = (schema or {}).get("properties", {})

        if self.echo:
            if "reply" in props:
                return {"content": json.dumps({
                    "reply": self._echo_text(messages) or joined,
                    "valence": 0.0, "intensity": 0.3,
                    "wants_continue": True, "exit_intent": False,
                    "addressing_partner": False,
                }, ensure_ascii=False), "usage": {}, "raw": {}}
            return {"content": joined, "usage": {}, "raw": {}}

        if "worth" in props and "content" in props:
            # 专门提取器（FACT schema）：
            # 只在消息看起来像「值得记住的安排/约定」时给出一条，
            # 其余返回「不值得」——这样「不记闲聊」这条路径也能被测到。
            sig = last_user or ""
            worth = ("去" in sig or "想" in sig) and len(sig) >= 4
            payload = {
                "worth": worth,
                "type": "约定" if worth else "事件",
                "content": sig.strip()[:120] if worth else "",
                "subject": "",
                "event_date": "",
                "promote": False,
                "reason": "mock 提取器",
                "topic": [],
                "impression": "",
                "impression_key": "",
                "impression_deny": False,
                "hint_for_partner": (
                    "上次说好的那家店，最近好像一直没定下来"
                    if worth and any(w in sig for w in ("陪", "提醒", "多陪"))
                    else ""),
                "hint_label": "",
            }
            return {"content": json.dumps(payload, ensure_ascii=False),
                    "usage": {}, "raw": {}}

        if "facts" in props:
            # 抽取 schema：只在消息看起来像「值得记住的安排/约定」时给出一条事实，
            # 其余返回空数组 —— 这样「不记闲聊」这条路径也能被测到。
            facts = []
            if ("去" in last_user or "想" in last_user) and len(last_user) >= 4:
                facts.append({"type": "约定", "content": last_user, "subject": None,
                              "event_date": "", "worth": True,
                              "about_user": False, "promote": False})
            return {"content": json.dumps({"facts": facts}, ensure_ascii=False),
                    "usage": {}, "raw": {}}

        if "reply" in props:
            # 合并调用除了回复，还要带**记忆提取**的判断。
            # mock 以前只回回复那几项，于是提取永远是「不值得记」，
            # **待确认卡片从来没在本地/CI 产生过**——
            # 卡片 -> 确认 -> 落盘那条链整条是瞎的。
            payload = {
                "reply": "嗯，听起来不太顺。愿意多说说吗？",
                "valence": -0.3, "intensity": 0.4,
                "wants_continue": True, "exit_intent": False,
                "addressing_partner": False,
            }
            if "worth_remembering" in props:
                payload["worth_remembering"] = True
                payload["memory_content"] = (last_user or "").strip()[:120]
                payload["memory_type"] = "事件"
                payload["memory_promote"] = False
                # 只在「与对方有关」的信号出现时给一句提醒——
                # 对应真实提示词里的触发条件。
                # 这样提醒卡那条路径也能被自动化测到，
                # 而不会让每一轮都凭空多出一张提醒卡。
                sig = last_user or ""
                payload["relay_text"] = (
                    "上次说好的那家店，最近好像一直没定下来"
                    if any(w in sig for w in ("陪", "提醒", "多陪"))
                    else "")
            content = json.dumps(payload, ensure_ascii=False)
        elif "A" in props and "B" in props:
            # 翻译 schema：两侧的解读力度相当 —— 真实模型对两句的解读力度
            # 是相当的，不对称的载荷会让审稿失去参考价值。
            content = json.dumps({
                "A": {"feeling": "听起来有点委屈", "need": "想被认真听见"},
                "B": {"feeling": "可能有点紧绷", "need": "想被好好听见"},
            }, ensure_ascii=False)
        else:
            content = "我在这儿。想聊点什么，还是有件事想记一下？"
        mock_payload = {"content": content,
                       "usage": {"prompt_tokens": 120, "completion_tokens": 40},
                       "raw": {}}
        self._record(purpose, mock_payload, (time.perf_counter() - _t0) * 1000)
        return mock_payload


def parse_json_loose(text: str) -> dict | None:
    """从模型输出里尽力解析 JSON：容忍 ```json 包裹与前后多余文字。"""
    if not text:
        return None
    s = text.strip()
    m = re.search(r"```(?:json)?\s*(.+?)```", s, re.S)
    if m:
        s = m.group(1).strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        i = s.find(opener)
        j = s.rfind(closer)
        if i != -1 and j > i:
            try:
                return json.loads(s[i:j + 1])
            except json.JSONDecodeError:
                continue
    return None
