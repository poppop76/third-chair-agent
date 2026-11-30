# -*- coding: utf-8 -*-
"""模型层的唯一出口。

三件事在这里发生，且只在这里发生：
    1. 路由（4.4.2）
    2. 隐私闸门：注入含私密层 -> 目标必须是本地，否则抛错（4.4.2）
    3. 降级：远端失败 -> 本地 L1 -> 固定模板（4.4.6）

绕过 client 直接发请求 = 绕过这三件事。审计脚本会检查这一点。
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Callable

from ..core.protocol import Context, PRIVATE_SCOPES, Span
from .providers.base import Target, TargetError, parse_json_loose
from .protocol import (
    coerce_to_schema, hint_keys, nested, parse_kv_lines,
    schema_to_lines_hint, strip_think,
)


class PrivacyViolation(RuntimeError):
    """私密上下文被发往远端。这是设计上的红线，不是运行时可容忍的错误。"""


def _candidates_of(content: str, schema: dict | None):
    """从一段原始输出里列出所有可能的解析结果（按可信度排序）。

    同一段文本可能既是 JSON 又能按行式协议解析；两个都留着，
    由调用方按「填到的字段多不多」挑。
    """
    obj = parse_json_loose(content)
    if isinstance(obj, dict):
        yield coerce_to_schema(obj, schema) if schema else obj
    allowed = set(hint_keys(schema)) if schema else None
    lines = parse_kv_lines(content, allowed=allowed, include_think=True)
    if lines:
        nested_obj = nested(lines)
        yield coerce_to_schema(nested_obj, schema) if schema else nested_obj


@dataclass
class Client:
    # 本地目标**可以没有**（v4.9：只用 API 模型）。
    # 没有它的时候，所有任务都走远端；远端失败只能降级成保守回复。
    local: Target | None
    remote: Target | None = None
    budget: Any = None
    span_log: Any = None
    # 降级回复**不许承诺记忆**。
    #
    # 为什么：这一句是在「模型没给出结果」时说的，
    # 而提取调用可能也失败了——说了「先记着这句了」，
    # 用户就以为记住了，其实没记住。
    # 这跟项目里认定的最糟失败是同一类：
    # **嘴上答应、实际没记**，比干脆不记更糟。
    fallback_reply: str = "我这边有点卡，没太接住。你再说一遍，我好好听。"
    clock: Any = None
    # 本地模型是否可用。启动时探测一次。
    # 不可用时，非私密的任务会退到远端——本地是「首选」不是「前提」。
    local_available: bool = True

    # ---------- 路由与闸门 ----------
    def target_for(self, purpose: str, ctx: Context | None) -> Target:
        from .router import pick
        route = pick(purpose, ctx, local_available=self._local_available())
        if route.layer == "remote":
            if self.remote is None:
                if self.local is not None:
                    return self.local
                raise TargetError("没有可用的模型端点")
            return self.remote
        if self.local is None:
            if self.remote is not None:
                return self.remote
            raise TargetError("没有可用的模型端点")
        return self.local

    def _local_available(self) -> bool:
        """本地模型是否可用。

        结果由 App 在启动时探测一次并写入 local_available，
        这里只读缓存——每轮都探一次会把延迟预算吃掉一半。

        v4.9：没有本地目标时**永远 False**。
        """
        if self.local is None:
            return False
        return getattr(self, "local_available", True)

    def _assert_privacy(self, target: Target, ctx: Context | None) -> None:
        """私密内容不许发给远端——除非**用户明确授权过**。

        为什么现在才真的会拦（v4.9 查出来的）：
            这条规则一直在，但它判断的依据
            「注入了哪些层」**从来没被设置过**，
            所以它从来没触发过。而检索结果是通过工具消息回灌的，
            事后也拦不住已经拼进 messages 的内容。
            现在两处都补上了：
                工具层按授权过滤（不放行的内容不进检索结果）
                这里再查一遍（防止有人绕过工具层直接调模型）
        """
        if ctx is None or target.is_local:
            return
        release = set(getattr(ctx, "release", frozenset()) or frozenset())
        leaked = (set(ctx.injected_scopes) & PRIVATE_SCOPES) - release
        if leaked:
            raise PrivacyViolation(
                f"私密上下文禁止发往远端 {target.name}；"
                f"注入的层 = {sorted(leaked)}；"
                f"已授权外发的层 = {sorted(release)}")

    # ---------- 闸门 ----------
    def _guard(self, target: Target, ctx: Context | None) -> None:
        """所有远端调用都要过的两道闸门：隐私 + 预算。

        为什么收在这里：直接调 target 会把闸门绕过去。
        实测 agent 循环就是绕过去的（它要自己控制 tools 与流式），
        于是配置里写的「每天 50 次」从来没有人执行过。

        闸门只在这里做一次记账——同一个请求不能被数两遍。
        """
        self._assert_privacy(target, ctx)
        if target.is_local or self.budget is None:
            return
        today = self._today()
        month = today[:7]
        ok, why = self.budget.allow(today, month)
        if not ok:
            raise TargetError(f"预算熔断：{why}")

    # ---------- 调用 ----------
    def chat(self, messages: list[dict[str, Any]], *, purpose: str = "chat",
             schema: dict | None = None, temperature: float = 0.35,
             max_tokens: int = 400, timeout_s: float | None = None,
             ctx: Context | None = None,
             degrade_to_local: bool = True,
             tools: list[dict[str, Any]] | None = None,
             tool_choice: Any = None) -> dict[str, Any]:
        target = self.target_for(purpose, ctx)
        if schema is not None and not target.supports_json_schema and not tools:
            messages = self._with_format_hint(messages, schema)

        try:
            self._guard(target, ctx)
        except TargetError:
            # 预算熔断：能退到本地就退，退不了就抛。
            # 「退不了本地」的三种情况：
            #   不许降级 / 没有本地目标 / 当前目标**已经是**本地了
            #   （已经是本地了还降级，降下去还是本地，等于没退）。
            #
            # 这里的条件是 target.is_local，不是 not target.is_local——
            # 后者会让「目标是远端」这一支永远走 raise，
            # 于是本地兜底成了死代码（实测：预算熔断后本地模型一次都没被调用）。
            if (not degrade_to_local or self.local is None
                    or target.is_local):
                raise
            self._log_status(purpose, "degraded", "预算熔断，降级到本地")
            target = self.local

        try:
            res = target.chat(messages, schema=schema, temperature=temperature,
                              max_tokens=max_tokens, timeout_s=timeout_s,
                              purpose=purpose, tools=tools, tool_choice=tool_choice)
            if schema is not None and not tools:
                parsed = self._parse(res.get("content", ""), schema)
                if parsed is None:
                    res = self._retry_with_hint(target, messages, schema,
                                                temperature, max_tokens,
                                                timeout_s, purpose)
                else:
                    res["parsed"] = parsed
            return res
        except (TargetError, PrivacyViolation):
            if not degrade_to_local or target is self.local or self.local is None:
                raise
            self._log_status(purpose, "degraded", "远端失败，降级到本地")
            res = self.local.chat(messages, schema=schema, temperature=temperature,
                                  max_tokens=max_tokens, timeout_s=timeout_s,
                                  purpose=purpose, tools=tools, tool_choice=tool_choice)
            if schema is not None and not tools:
                res["parsed"] = self._parse(res.get("content", ""), schema)
            return res

    def chat_streaming(self, messages: list[dict[str, Any]], *,
                       purpose: str = "chat", schema: dict | None = None,
                       temperature: float = 0.35, max_tokens: int = 400,
                       timeout_s: float | None = None,
                       ctx: Context | None = None, tools=None,
                       tool_choice=None, on_delta=None) -> dict:
        """流式调用。**返回形状与 chat() 完全一致**。

        为什么单独写一个：流式**不能**走 chat() 的降级路径
        （字已经吐到屏幕上了，换个模型只会让两段话接在一起）。
        但**闸门必须一样**：隐私与预算在流式上同样生效。

        on_delta(kind, payload)：
            ("content", str)
            ("tool", {"index": int, "name": str, "args": str})
        """
        target = self.target_for(purpose, ctx)
        self._guard(target, ctx)
        if not hasattr(target, "chat_streaming"):
            raise TargetError(f"{target.name} 不支持流式")
        return target.chat_streaming(
            messages, schema=schema, temperature=temperature,
            max_tokens=max_tokens, timeout_s=timeout_s, purpose=purpose,
            tools=tools, tool_choice=tool_choice, on_delta=on_delta)

    @staticmethod
    def _with_format_hint(messages: list[dict], schema: dict) -> list[dict]:
        """供应商不支持 response_format 时，把输出格式写进系统提示。

        否则模型不知道要输出 JSON 键值，只会返回散文。
        """
        hint = schema_to_lines_hint(schema)
        if not hint:
            return messages
        out = [dict(m) for m in messages]
        for m in out:
            if m.get("role") == "system":
                body = str(m.get("content", ""))
                # 提示词里已经写清了同样的格式就别再追加一遍：
                # 重复的指令既浪费 token，也会让模型犹豫。
                if all(k in body for k in hint_keys(schema)):
                    return messages
                m["content"] = (
                    body
                    + "\n\n严格按以下格式输出，每行一个字段，不要输出 JSON，"
                      "不要任何解释文字：\n" + hint
                )
                break
        else:
            out.insert(0, {"role": "system", "content":
                           "严格按以下格式输出，每行一个字段，不要输出 JSON：\n" + hint})
        return out

    @staticmethod
    def _parse(content: str, schema: dict | None = None):
        """解析结构化输出：先试 JSON，再试行式协议。

        有些供应商（MiniMax 的 OpenAI 兼容接口就是）**不支持** response_format，
        无论给 json_object 还是 json_schema 都会被忽略、返回普通文本。
        所以行式协议是必须支持的兜底路径，而不是可选项。

        解析结果一律按 schema 清洗（coerce_to_schema）：
        类型对不上的字段直接丢掉，绝不猜。这条不是洁癖——
        模型把提示词里的说明回显出来时，"exit_intent: 是否表达了…" 这种
        非布尔文本若被当成 True，情绪判定会误判成「用户想结束对话」，
        整条对话链路随之失真。解析失败可以重试，猜错无法察觉。

        返回 None 表示「这次没解析出可用内容」，调用方据此重试或降级。
        字段不全不算失败：缺哪个字段由调用方决定怎么补
        （情绪判定用默认值，翻译要求 A/B 齐全）。
        """
        if not content:
            return None

        # 候选集：剥掉思维链的版本，和保留思维链的版本。
        #
        # 为什么两个都要试：推理模型有时把**答案写在 <think> 里**
        # （实测 MiniMax-M3 会先在思维链里用四行格式起草，</think> 之后
        # 反而什么都不输出）。只剥思维链会把答案一起丢掉。
        # 而 parse_kv_lines 对同一个键是「后出现的覆盖先出现的」，
        # 思维链在前、正式答案在后，所以保留思维链那次拿到的一定是最终答案。
        stripped = strip_think(content)
        candidates = [c for c in (stripped, content) if c]

        best = None
        best_score = -1
        for cand in candidates:
            for payload in _candidates_of(cand, schema):
                if not payload:
                    continue
                score = len(payload)
                if score > best_score:
                    best, best_score = payload, score
        return best

    def _retry_with_hint(self, target, messages, schema, temperature, max_tokens,
                         timeout_s, purpose) -> dict[str, Any]:
        """一次重试：附上格式提示。仍失败则返回 None，由调用方决定。"""
        if target.supports_json_schema:
            hint = [{"role": "system", "content":
                     "上一次输出不符合格式。请严格按给定的 JSON 结构重新输出，"
                     "不要任何解释文字。"}]
        else:
            hint = [{"role": "system", "content":
                     "上一次输出不符合格式。请严格按行式格式重新输出"
                     "（每行一个字段），不要输出 JSON，不要任何解释文字。"}]
        try:
            res = target.chat(hint + messages, schema=schema,
                              temperature=temperature, max_tokens=max_tokens,
                              timeout_s=timeout_s, purpose=purpose)
        except Exception:
            return {"content": "", "usage": {}, "parsed": None}
        res["parsed"] = self._parse(res.get("content", ""), schema)
        return res

    # ---------- 其它 ----------
    def _today(self) -> str:
        if self.clock is not None:
            return self.clock.now().strftime("%Y-%m-%d")
        from datetime import datetime, timezone
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _log_status(self, purpose: str, status: str, why: str) -> None:
        if self.span_log is None:
            return
        self.span_log.write(Span(name="generate",
                                 attributes={"purpose": purpose, "degraded_reason": why},
                                 status=status, duration_ms=0.0))

    def degraded_reply(self) -> str:
        return self.fallback_reply
