# -*- coding: utf-8 -*-
"""stdio NDJSON worker —— TypeScript 宿主与 Python AI 之间的桥。

为什么是 stdio 而不是 HTTP：
    1. **不占端口**。本机端口是任何进程都能连的，
       而这个进程握着用户的全部记忆。多一个端口就多一份风险。
    2. **生命周期天然绑定**。Python 死了，管道关闭，宿主立刻知道；
       不需要心跳、不需要端口回收、不需要「上次那个进程还在吗」。
    3. **Windows 上没有 unix socket 的坑**。
    4. **内部通道可以自由演进**，不污染宿主契约。
       宿主契约是 `docs/contract/tc-api-v1.schema.json`；
       这一层的形状只有两端知道，改起来不用升契约版本。

协议（一行一个 JSON 对象）：

    请求（宿主 -> Python，stdin）：
        {"id": "r1", "method": "chat", "params": {...}, "token": "..."}
        {"id": "r2", "method": "cancel", "params": {"target": "r1"}}

    响应（Python -> 宿主，stdout）：
        {"id": "r1", "type": "result", "result": {...}}
        {"id": "r1", "type": "event",  "event": {"event": "phase", ...}}
        {"id": "r1", "type": "error",  "code": "internal", "detail": "..."}

    stdout 只走协议；日志一律走 stderr。
    **stdout 强制 UTF-8**：Windows 上默认是 GBK，
    中文走管道会被按 GBK 编码，宿主按 UTF-8 解就是乱码。

方法：
    health / ping / chat / chat_stream / confirm /
    memory.diary / memory.list / translate / cancel

并发：
    每个请求一个 asyncio task，引擎调用走线程池（引擎是同步的）。
    并发上限由 semaphore 控制——不是为了吞吐，
    是为了别把模型额度一天打光。
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import os
import platform
import sys
import threading
import traceback
from pathlib import Path
from typing import Any

from .results import PendingMemory
from ..memory.backup import WrongPassphrase

# 契约版本。宿主先问 /v1/health，对不上就拒绝启动。
CONTRACT_VERSION = "v1"

# 会调模型的方法。它们共用「模型闸门」。
#
# confirm 在其中：用户确认 + AI 给了转达版时，
# 会跑一次独立的转达审稿（CarryAPI.request）——那是实打实的模型调用。
_MODEL_METHODS = frozenset({"chat", "chat_stream", "translate", "confirm"})

# 方法表：方法名 -> 处理函数名。
#
# **单一真相源**：stdio 通道（worker.serve）和 HTTP 通道（http_api）
# 都从这里取。**不在两个地方各写一遍方法表**——
# 那种表漂起来是必然的：加了个方法只改了一边，另一边报「未知方法」。
_METHOD_TABLE: dict[str, str] = {
    "chat": "_do_chat",
    # chat_stream 在 call() 里特判（要 out_q），但也得在表里，
    # 否则查表那一步就报「未知方法」。
    "chat_stream": "_do_chat_stream",
    "confirm": "_do_confirm",
    "memory.diary": "_do_diary",
    "memory.list": "_do_list",
    "translate": "_do_translate",
    "pending": "_do_pending",
    "cards": "_do_cards",
    "cards.get": "_do_cards",
    "trace": "_do_trace",
    "memory.search": "_do_search",
    "memory.forget": "_do_forget",
    "memory.impressions": "_do_impressions",
    "memory.episodes": "_do_episodes",
    "model_config.get": "_do_model_config_get",
    "model_config.set": "_do_model_config_set",
    "persona.get": "_do_persona",
    "persona.list": "_do_persona_list",
    "prompts.get": "_do_prompts_get",
    "prompts.set": "_do_prompts_set",
    "persona.set": "_do_set_persona",
    "persona.set_prompt": "_do_set_persona_prompt",
    "usage": "_do_usage",
    "progress": "_do_progress",
    "observation": "_do_observation",
    "observation.points": "_do_observation_points",
    "observation.routes": "_do_observation_routes",
    "observation.track": "_do_observation_track",
    "map_provider.get": "_do_map_provider_get",
    "map_provider.set": "_do_map_provider_set",
    "providers.get": "_do_providers_get",
    "providers.save": "_do_providers_save",
    "providers.key.set": "_do_provider_key_set",
    "providers.key.get": "_do_provider_key_get",
    "providers.key.delete": "_do_provider_key_delete",
    "providers.activate": "_do_provider_activate",
    "providers.models": "_do_provider_models",
    "providers.test": "_do_provider_test",
    "map_keys.get": "_do_map_keys",
    "history.get": "_do_history",
    "sessions.get": "_do_sessions",
    "device_share.get": "_do_device_share",
    "device_share.set": "_do_set_device_share",
    "relation.get": "_do_relation",
    "relation.invite": "_do_relation_invite",
    "relation.join": "_do_relation_join",
    "relation.confirm": "_do_relation_confirm",
    "relation.unbind": "_do_relation_unbind",
    "date_mode.get": "_do_date_mode",
    "date_mode.start": "_do_date_mode_start",
    "date_mode.end": "_do_date_mode_end",
    "date_mode.restored": "_do_date_mode_restored",
    "date_mode.restore_pending": "_do_date_mode_restore_pending",
    "backup.export": "_do_backup_export",
    "backup.import": "_do_backup_import",
    "health": "_health",
}

# 契约里的 MemoryItem 字段。引擎的 MemoryItem 还带 metadata，
# 那是内部实现，不往宿主那边送。
_MEMORY_FIELDS = (
    "text", "fact_type", "content_hash", "scope", "file", "key", "score",
    "owner", "mentions", "mentioned_at", "created_at", "last_updated",
    "topic", "confirmed", "line_start",
)


# ---------------- 序列化 ----------------

def _plain(obj: Any) -> Any:
    """任意对象 -> 可 JSON 序列化的东西。

    dataclass 用 asdict；dict/list 递归；其余的按标量处理，
    拿不准就 str()——**调用链和各个数据视图宁可多给一个字符串，
    也不要在 worker 里因为一个不可序列化的对象整轮失败**。
    """
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        try:
            return dataclasses.asdict(obj)
        except Exception:
            pass
    if isinstance(obj, dict):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_plain(v) for v in obj]
    if hasattr(obj, "to_json"):
        try:
            return _plain(obj.to_json())
        except Exception:
            pass
    if hasattr(obj, "to_dict"):
        try:
            return _plain(obj.to_dict())
        except Exception:
            pass
    return str(obj)


def _persona_to_dict(p: Any) -> dict:
    """性格 -> 契约形状。

    **guard 不给**——那是安全边界，不是提示词。
    可编辑的是 tone（措辞）与那几个行为参数。
    """
    if p is None:
        return {}
    # **原来的设定**（预设自带的 tone）也要给出来——
    # 界面上要能让人看见「系统原来是怎么写的」，
    # 他改的不过是这一段的副本。
    try:
        from ..personality import get_personality
        base = get_personality(str(getattr(p, "key", "") or ""))
        default_tone = str(getattr(base, "tone", "") or "") if base else ""
    except Exception:
        default_tone = ""
    return {
        "key": str(getattr(p, "key", "") or ""),
        "name": str(getattr(p, "name", "") or ""),
        "desc": str(getattr(p, "desc", "") or ""),
        "tone": str(getattr(p, "tone", "") or ""),
        "default_tone": default_tone,
        "max_sentences": int(getattr(p, "max_sentences", 0) or 0),
        "ask_followup": bool(getattr(p, "ask_followup", False)),
        "emoji": bool(getattr(p, "emoji", False)),
        "sharp": bool(getattr(p, "sharp", False)),
    }


def _item_to_dict(item: Any) -> dict:
    """MemoryItem -> 契约形状。"""
    if item is None:
        return {}
    if isinstance(item, dict):
        return {k: v for k, v in item.items() if k in _MEMORY_FIELDS}
    out: dict[str, Any] = {}
    for f in _MEMORY_FIELDS:
        if hasattr(item, f):
            out[f] = getattr(item, f)
    return out


def _pending_to_dict(p: PendingMemory) -> dict:
    """PendingMemory -> 契约形状。"""
    return {
        "id": p.id,
        "text": p.text,
        "detail": "",
        "scope": p.scope,
        "fact_type": p.fact_type,
        "level": p.level,
        "relay_text": p.relay_text,
        "created_at": "",
    }


def _chat_reply_to_dict(reply: Any) -> dict:
    """ChatReply -> 契约形状。

    error_code 是**没有就省略**，不是空串——
    契约的 ErrorCode 是个字符串枚举，不含 ""。
    「不是技术故障」用「没有这个字段」表达。
    """
    out: dict[str, Any] = {
        "text": getattr(reply, "text", "") or "",
        "addressed": bool(getattr(reply, "addressed", True)),
        "mention_name": getattr(reply, "mention_name", "") or "",
        "state": getattr(reply, "state", "neutral") or "neutral",
        "wants_continue": bool(getattr(reply, "wants_continue", True)),
        "addressing_partner": bool(getattr(reply, "addressing_partner", False)),
        "tools_used": list(getattr(reply, "tools_used", []) or []),
        "wrote": [_item_to_dict(i) for i in (getattr(reply, "wrote", []) or [])],
        "pending": [_pending_to_dict(p) for p in (getattr(reply, "pending", []) or [])],
        # 通用卡片（memory / hint / 以后更多）
        "cards": [c.to_dict() for c in (getattr(reply, "cards", []) or [])],
        # 这一轮引用了哪几条记忆
        "cited": list(getattr(reply, "cited", []) or []),
        "degraded": bool(getattr(reply, "degraded", False)),
        "guarded": bool(getattr(reply, "guarded", False)),
        "guard_reason": getattr(reply, "guard_reason", "") or "",
        "cancelled": bool(getattr(reply, "cancelled", False)),
        "crisis": bool(getattr(reply, "crisis", False)),
        "crisis_kind": getattr(reply, "crisis_kind", "") or "",
        "elapsed_ms": float(getattr(reply, "elapsed_ms", 0.0) or 0.0),
    }
    code = getattr(reply, "error_code", "") or ""
    if code:
        out["error_code"] = code
        out["error_detail"] = getattr(reply, "error_detail", "") or ""
    return out


# ---------------- 错误分类 ----------------

class BadRequest(Exception):
    """请求本身不合法（不是技术故障）。"""


def _classify(exc: BaseException) -> tuple[str, str]:
    """异常 -> (契约 error_code, 给用户看的一句话)。

    优先用引擎自己的分类器（orchestrator.classify_error），
    它才是「什么算技术故障」的权威口径——
    这里不另造一套，免得两边说法不一致。
    """
    from .facade import MemoryRejected, PendingNotFound
    from ..mediation.session import MediationProtocolError
    from ..orchestrator import classify_error

    if isinstance(exc, PendingNotFound):
        return "empty", "这张卡片已经不在了"
    if isinstance(exc, MemoryRejected):
        # 门禁没放行 = 规则裁决，不是机器坏了。
        return "protocol", "这条记忆没有通过写入门禁"
    if isinstance(exc, MediationProtocolError):
        return "protocol", "还没收齐双方的说法"
    if isinstance(exc, asyncio.TimeoutError):
        return "timeout", "这一轮超时了"
    if isinstance(exc, BadRequest):
        return "protocol", str(exc) or "请求不完整"

    code, detail = classify_error(str(exc))
    if code:
        return code, detail
    return "internal", "这一轮出了点问题"


def _engine_event_to_contract(ev: Any, trace_id: str = "") -> dict:
    """引擎事件 -> 契约 StreamEvent。

    引擎发的是 {"kind": "phase"|"tool"|"delta"|"progress", ...}，
    契约要的是 {"event": "phase"|"tool"|"delta"|"final"|"error", ...}。
    这一层映射放在 Python 侧——因为只有这里知道引擎事件的含义；
    TS 那头只负责转发。

    progress 的落法：event="phase"，name=步骤标识，text=给人话。
    契约的 StreamEvent 没有单独的 progress 档，
    而进度本来就是「阶段」的一种，不值得为它改契约。
    """
    if not isinstance(ev, dict):
        return {"event": "phase", "name": "unknown", "trace_id": trace_id}
    kind = str(ev.get("kind", "") or "")
    out: dict[str, Any] = {"trace_id": trace_id}
    if kind == "phase":
        out["event"] = "phase"
        out["name"] = str(ev.get("name", "") or "")
    elif kind == "tool":
        out["event"] = "tool"
        out["name"] = str(ev.get("name", "") or "")
    elif kind == "delta":
        out["event"] = "delta"
        out["text"] = str(ev.get("text", "") or "")
    elif kind == "progress":
        out["event"] = "phase"
        out["name"] = str(ev.get("step", "") or "progress")
        out["text"] = str(ev.get("text", "") or "")
    else:
        out["event"] = "phase"
        out["name"] = kind or "unknown"
    return out


# ---------------- worker ----------------

class Worker:
    """把引擎包成一行一个 JSON 的服务。"""

    def __init__(self, chair: Any, *, token: str = "",
                 max_concurrency: int = 4,
                 local_concurrency: int = 0,
                 engine_version: str = "") -> None:
        self.chair = chair
        self.token = token or ""
        self.engine_version = engine_version or "0.1.0"
        # 两个闸门，不共用。
        #
        # 模型闸门是给**模型调用**限流的——
        # 它的作用是「别把一天 300 次的额度打光」。
        # 本地读接口（列记忆、翻日记）根本不调模型，
        # 让它们占着模型闸门的槽位，等于**本地流量把模型请求堵在门外**。
        # （实测：闸门=1 时，160 个本地读能把 8 个 chat 的 p50
        #   从 12ms 推到 164ms。）
        self._model_sem = asyncio.Semaphore(max_concurrency)
        # 本地闸门宽一些：这些活儿便宜、不花额度。
        self._local_sem = asyncio.Semaphore(
            local_concurrency or max(4, max_concurrency * 4))
        self._cancelled: set[str] = set()
        self._cancel_lock = threading.Lock()

    # ---------- 取消 ----------

    def _cancel(self, target: str) -> None:
        with self._cancel_lock:
            self._cancelled.add(target)

    def _is_cancelled(self, req_id: str) -> bool:
        with self._cancel_lock:
            return req_id in self._cancelled

    def _finish(self, req_id: str) -> None:
        with self._cancel_lock:
            self._cancelled.discard(req_id)

    # ---------- 方法实现 ----------

    def _health(self, params: dict) -> dict:
        from . import __version__ as plugin_version
        root = getattr(self.chair, "storage", None)
        root_path = getattr(root, "root", None)
        # 成员标识：宿主配对（邀请码 / 二维码）时要用它，
        # 关系 id 也由双方的成员标识派生。
        # 取不到就报空串，不猜。
        member_id = ""
        try:
            member_id = str(
                (self.chair.relation_status() or {}).get("member_id", "") or "")
        except Exception:
            member_id = ""
        try:
            from ..orchestrator import prompts_status
            prompt_state = prompts_status()
        except Exception:
            prompt_state = {"loaded": False, "fallback": True}
        return {
            "ok": True,
            "contract_version": CONTRACT_VERSION,
            "engine_version": self.engine_version or plugin_version,
            "python": platform.python_version(),
            "storage_root": str(root_path) if root_path else "",
            "member_id": member_id,
            # **提示词读到了没有**——
            # 手机上读不到就是跑兜底骨架（说的话不对，但不报错）。
            # 摆在 health 里，现场一调就知道。
            "prompts": prompt_state,
            "capabilities": [
                "chat", "chat_stream", "confirm", "memory.diary", "memory.list",
                "translate", "cancel", "pending", "cards", "trace",
                "memory.search", "memory.impressions", "memory.episodes",
                "persona.get", "persona.list", "persona.set", "usage", "progress",
                "prompts.get", "prompts.set",
                "cards", "observation", "observation.points", "observation.routes", "observation.track",
                "map_provider.get", "map_provider.set",
                "providers.get", "providers.save", "providers.key.set",
                "providers.key.delete", "providers.activate",
                "providers.models", "providers.test",
                "map_keys.get",
                "device_share.get", "device_share.set",
                "relation.get", "relation.invite", "relation.join",
                "relation.confirm", "relation.unbind",
                "date_mode.get", "date_mode.start", "date_mode.end",
                "date_mode.restored", "date_mode.restore_pending",
                "persona.set_prompt",
            ],
        }

    def _do_chat(self, params: dict, on_event, should_stop) -> dict:
        return _chat_reply_to_dict(self.chair.chat(
            str(params.get("message", "")),
            user=params.get("user") or None,
            mode=params.get("mode") or None,
            history=params.get("history") or None,
            session_id=params.get("session_id") or None,
            # 这一轮用哪家 / 哪个模型（界面上的模型选择器）。
            provider=str(params.get("provider", "") or ""),
            model=str(params.get("model", "") or ""),
            on_event=on_event,
            should_stop=should_stop,
            trace_id=str(params.get("trace_id", "") or ""),
        ))

    def _do_confirm(self, params: dict) -> dict:
        """回执一张卡。

        契约形状：{ id, action: "confirm"|"decline", values: {...} }
        values 是用户改过的字段（键名取 CardField.key）。
        """
        card_id = str(params.get("id", "") or "")
        action = str(params.get("action", "") or "confirm")
        values = params.get("values")
        if not isinstance(values, dict):
            values = {}
        res = self.chair.execute_card(
            card_id,
            action=action,
            values=values,
            user=params.get("user") or None,
            mode=params.get("mode") or None,
        )
        return {
            "written": [_item_to_dict(i) for i in (res.get("written") or [])],
            "executed": bool(res.get("executed", False)),
            "delivered": bool(res.get("delivered", False)),
            "carry_id": str(res.get("carry_id", "") or ""),
            "reason": str(res.get("reason", "") or ""),
        }

    def _do_trace(self, params: dict) -> dict:
        """取一条调用链。

        没有就返回空字典——不是技术故障，是「这条没有记录」
        （引擎重启过、或者超过保留期）。
        """
        tid = str(params.get("trace_id", "") or "")
        if not tid:
            return {}
        return self.chair.trace(tid)

    # ---------- 记忆页 ----------

    def _do_search(self, params: dict) -> dict:
        """检索记忆。

        layers 决定查哪几层——**层由问法决定**，不是调用方随便拿全部。
        """
        layers = params.get("layers") or ["L1"]
        if not isinstance(layers, (list, tuple)):
            layers = ["L1"]
        items = self.chair.memory.search(
            str(params.get("query", "") or ""),
            user=params.get("user") or None,
            mode=params.get("mode") or None,
            top_k=params.get("top_k") or None,
            layers=tuple(str(x) for x in layers),
        )
        return {"items": [_item_to_dict(i) for i in (items or [])]}

    def _do_impressions(self, params: dict) -> dict:
        """印象列表（= 用户性格那一块，AI 自主归纳的）。"""
        items = self.chair.list_impressions(
            user=params.get("user") or None,
            status=params.get("status") or None,
        )
        return {"items": [_plain(i) for i in (items or [])]}

    def _do_episodes(self, params: dict) -> dict:
        """话题段列表。"""
        items = self.chair.list_episodes(
            user=params.get("user") or None,
            query=str(params.get("query", "") or ""),
        )
        return {"items": [_plain(i) for i in (items or [])]}

    # ---------- 我的页 ----------

    def _do_model_config_get(self, params: dict) -> dict:
        """模型端点状态。**永远不返回 Key。**"""
        return _plain(self.chair.model_endpoint_status())

    def _do_model_config_set(self, params: dict) -> dict:
        """设模型端点（用户填自己的 Key）。

        填完当场生效，不用重启。
        """
        try:
            return _plain(self.chair.set_model_endpoint(
                base_url=str(params.get("base_url", "") or ""),
                model=str(params.get("model", "") or ""),
                api_key=str(params.get("api_key", "") or "")))
        except ValueError as exc:
            # 参数不对 -> 400（是用户填错了，不是服务端坏了）
            raise BadRequest(str(exc)) from exc

    # ---------- 供应商（模型 / 地图） ----------

    def _do_providers_get(self, params: dict) -> dict:
        """供应商清单。**永远不含 Key**（只有 has_key）。"""
        return _plain(self.chair.providers_view())

    def _do_providers_save(self, params: dict) -> dict:
        """存供应商清单（地址、开关、顺序、模型清单）。"""
        kind = str(params.get("kind", "") or "")
        providers = params.get("providers")
        if not isinstance(providers, list):
            raise BadRequest("providers 必须是数组")
        try:
            return _plain(self.chair.save_providers(
                kind, providers, str(params.get("active", "") or "")))
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc

    def _do_provider_key_set(self, params: dict) -> dict:
        """存一把 Key。Key 进保管库，不回显。"""
        kind = str(params.get("kind", "") or "")
        provider_id = str(params.get("id", "") or "")
        slot = str(params.get("slot", "") or "")
        value = str(params.get("value", "") or "")
        if not provider_id:
            raise BadRequest("id 不能为空")
        try:
            return _plain(self.chair.set_provider_key(
                kind, provider_id, slot, value))
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc

    def _do_provider_key_get(self, params: dict) -> dict:
        """取回一把 Key（回显）。

        界面上那个「显示」开关就是走这里——
        默认藏起来，用户点了才回显。
        """
        kind = str(params.get("kind", "") or "")
        provider_id = str(params.get("id", "") or "")
        slot = str(params.get("slot", "") or "")
        if not provider_id:
            raise BadRequest("id 不能为空")
        return _plain(self.chair.provider_key_reveal(kind, provider_id, slot))

    def _do_provider_key_delete(self, params: dict) -> dict:
        """删一把 Key。"""
        kind = str(params.get("kind", "") or "")
        provider_id = str(params.get("id", "") or "")
        slot = str(params.get("slot", "") or "")
        if not provider_id:
            raise BadRequest("id 不能为空")
        return _plain(self.chair.delete_provider_key(kind, provider_id, slot))

    def _do_provider_activate(self, params: dict) -> dict:
        """把某家设为当前生效的（模型侧当场生效）。"""
        kind = str(params.get("kind", "") or "")
        provider_id = str(params.get("id", "") or "")
        if not provider_id:
            raise BadRequest("id 不能为空")
        try:
            return _plain(self.chair.activate_provider(kind, provider_id))
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc

    def _do_provider_models(self, params: dict) -> dict:
        """问供应商要模型清单。"""
        provider_id = str(params.get("id", "") or "")
        if not provider_id:
            raise BadRequest("id 不能为空")
        try:
            return _plain(self.chair.fetch_provider_models(provider_id))
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc

    def _do_provider_test(self, params: dict) -> dict:
        """试一下这家能不能用。"""
        kind = str(params.get("kind", "") or "")
        provider_id = str(params.get("id", "") or "")
        slot = str(params.get("slot", "") or "")
        if not provider_id:
            raise BadRequest("id 不能为空")
        try:
            return _plain(self.chair.test_provider(kind, provider_id, slot))
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc

    def _do_history(self, params: dict) -> dict:
        """对话历史（+ 搜索）。"""
        try:
            limit = int(params.get("limit") or 0)
        except (TypeError, ValueError):
            limit = 0
        return _plain(self.chair.history_reply(
            session_id=str(params.get("session_id", "") or ""),
            limit=limit,
            query=str(params.get("query", "") or ""),
            # 只给这个 mode 的记录（私密倾诉不会混进普通对话）。
            mode=str(params.get("mode", "") or ""),
        ))

    def _do_sessions(self, params: dict) -> dict:
        """会话列表。"""
        return _plain(self.chair.sessions_reply())

    def _do_map_keys(self, params: dict) -> dict:
        """本机 App 用的地图 key。

        **只有这一条接口回显 key**——因为 JS API 的 key 本来就要
        拼在脚本 URL 上，回显不构成新的泄露。
        """
        return _plain(self.chair.map_keys())

    def _do_prompts_get(self, params: dict) -> dict:
        """系统原来的设定 + 用户改过的部分。"""
        return _plain(self.chair.persona_prompts(params.get("user") or None))

    def _do_prompts_set(self, params: dict) -> dict:
        """改「形象」（它是谁）。"""
        try:
            return _plain(self.chair.set_persona_image(
                str(params.get("image", "") or ""),
                user=params.get("user") or None))
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc

    def _do_persona(self, params: dict) -> dict:
        """当前性格 + 「用户性格」（AI 归纳的，用户可改）。"""
        out = _persona_to_dict(self.chair.persona)
        out["profile"] = self.chair.persona_profile(params.get("user") or None)
        return out

    def _do_persona_list(self, params: dict) -> dict:
        """全部可选性格，带各自的原始设定。"""
        return {"personas": _plain(self.chair.persona_list())}

    def _do_set_persona(self, params: dict) -> dict:
        """切换性格。认不出的 key 会报错（不静默退回默认）。"""
        key = str(params.get("key", "") or "")
        try:
            self.chair.set_persona(key, user=params.get("user") or None)
        except KeyError as e:
            raise BadRequest(str(e)) from e
        return _persona_to_dict(self.chair.persona)

    def _do_backup_export(self, params: dict) -> dict:
        """导出一个**加密的**迁移包。

        口令用户自己定，**服务器不知道它**——
        服务器上只有密文，验证也完全在客户端做。
        """
        passphrase = str(params.get("passphrase", "") or "")
        if not passphrase:
            raise BadRequest("缺少迁移口令")
        sections = params.get("sections")
        if isinstance(sections, str):
            sections = [sections]
        try:
            pkg = self.chair.export_encrypted(
                passphrase=passphrase,
                sections=list(sections) if sections else None,
                user=params.get("user") or None,
                mode=params.get("mode") or None,
                everything=bool(params.get("everything", False)))
        except ValueError as e:
            raise BadRequest(str(e)) from e
        # 包一层：契约里 `package` 是一个对象。
        return {"package": pkg,
                "sections": list(pkg.get("sections") or [])}

    def _do_backup_import(self, params: dict) -> dict:
        """把迁移包解出来，落回本机。

        **口令错就报错**，而且**什么都不写**——
        不能解一半写一半。
        """
        passphrase = str(params.get("passphrase", "") or "")
        package = params.get("package")
        if not isinstance(package, dict):
            raise BadRequest("缺少 package")
        sections = params.get("sections")
        if isinstance(sections, str):
            sections = [sections]
        try:
            restored = self.chair.import_encrypted(
                package, passphrase=passphrase,
                sections=list(sections) if sections else None,
                user=params.get("user") or None)
        except WrongPassphrase as e:
            raise BadRequest("迁移口令不对，或这个包已经损坏") from e
        return {"ok": True, "restored": restored}

    def _do_usage(self, params: dict) -> dict:
        """用量快照。"""
        return _plain(self.chair.usage())

    def _do_progress(self, params: dict) -> dict:
        """当前进度。没有时是空对象。"""
        ev = self.chair.progress()
        if ev is None:
            return {}
        d = _plain(ev)
        if isinstance(d, dict):
            d.pop("kind", None)   # kind 是内部标记
            return d
        return {}

    # ---------- 地图页 ----------

    def _do_observation(self, params: dict) -> dict:
        """设备观察的数据视图（按权限裁剪过）。"""
        return _plain(self.chair.observation_view(
            user=params.get("user") or None))

    def _do_cards(self, params: dict) -> dict:
        """还没确认的卡片。

        用于「应用被杀掉之后用户再打开」——
        卡片是**待办**，不能只留在进程的内存里。
        """
        cards = self.chair.cards()
        return {"cards": [c.to_dict() for c in cards], "count": len(cards)}

    def _do_observation_points(self, params: dict) -> dict:
        """采集器上报一批原始定位点。"""
        points = params.get("points")
        if not isinstance(points, list):
            raise BadRequest("points 必须是数组")
        return self.chair.ingest_locations(
            points, flush=bool(params.get("flush", False)))

    def _do_observation_routes(self, params: dict) -> dict:
        """路径规划结果回填。"""
        segments = params.get("segments")
        if not isinstance(segments, list):
            raise BadRequest("segments 必须是数组")
        return self.chair.apply_routes(segments)

    def _do_observation_track(self, params: dict) -> dict:
        """某一天的原始轨迹（坐标 + 停留 + 行程段）。

        原始坐标**只在本机**：这个接口只被本机 App 调用。
        """
        return _plain(self.chair.observation_track(
            user=params.get("user") or None,
            date=str(params.get("date", "") or "")))

    def _do_map_provider_get(self, params: dict) -> dict:
        """地图供应商的选择与可用性。"""
        return self.chair.map_provider()

    def _do_map_provider_set(self, params: dict) -> dict:
        """设置地图供应商。"""
        available = params.get("available")
        if available is not None and not isinstance(available, list):
            raise BadRequest("available 必须是数组")
        # 没传的字段是 None（= 不改），空串是「清掉选择」。
        # 这两件事不能混：str(None) 会变成字符串 "None"。
        selected = params.get("selected")
        route_provider = params.get("route_provider")
        return self.chair.set_map_provider(
            selected=(str(selected) if selected is not None else None),
            available=([str(x) for x in available]
                       if isinstance(available, list) else None),
            route_provider=(str(route_provider)
                            if route_provider is not None else None),
        )

    def _do_device_share(self, params: dict) -> dict:
        """行程数据的共享开关状态。"""
        return self._device_share_state(params.get("user") or None)

    def _do_set_device_share(self, params: dict) -> dict:
        """开关行程数据的共享（大开关 / 某个小权限）。"""
        user = params.get("user") or None
        if "enabled" in params:
            self.chair.set_device_share(
                bool(params.get("enabled")), user=user)
        field = params.get("field")
        if field:
            try:
                self.chair.set_device_share_field(
                    str(field), bool(params.get("value", True)), user=user)
            except KeyError as e:
                raise BadRequest(str(e)) from e
        return self._device_share_state(user)

    def _device_share_state(self, user: str | None) -> dict:
        from ..memory.observation import SHARE_FIELDS
        return {
            "enabled": bool(self.chair.device_share(user=user)),
            "fields": list(self.chair.device_share_fields(user=user) or []),
            "available": list(SHARE_FIELDS),
        }

    # ---------- 匹配页 ----------

    def _do_relation(self, params: dict) -> dict:
        """关系绑定状态。"""
        return _plain(self.chair.relation_status())

    def _do_relation_invite(self, params: dict) -> dict:
        """生成邀请码。"""
        return _plain(self.chair.invite_peer(
            ttl_s=int(params.get("ttl_s", 0) or 0)))

    def _do_relation_join(self, params: dict) -> dict:
        """用邀请码发起绑定。"""
        code = str(params.get("code", "") or "")
        if not code.strip():
            raise BadRequest("缺邀请码")
        return _plain(self.chair.join_by_code(
            code, peer_id=str(params.get("peer_id", "") or "")))

    def _do_relation_confirm(self, params: dict) -> dict:
        """确认对方的绑定请求。"""
        return _plain(self.chair.confirm_peer())

    # ---------- 约会模式 ----------

    def _do_date_mode(self, params: dict) -> dict:
        """当前约会模式。

        没有进行中的会话时返回 {"active": false}——
        **不能返回 {}**：契约要求 active 这个字段，
        空对象过不了校验，宿主那边就变成 500 了。
        """
        s = self.chair.date_mode(user=params.get("user") or None)
        if s is None:
            return {"active": False}
        return {"active": True, "session": _plain(s)}

    def _do_date_mode_start(self, params: dict) -> dict:
        """开启约会模式。

        调用方（App）要先取权限快照放进 baseline——
        不记快照就还原不了。
        """
        try:
            s = self.chair.start_date_mode(
                partner=params.get("partner") or None,
                minutes=int(params.get("minutes", 0) or 0) or 180,
                baseline=params.get("baseline") or {},
            )
        except KeyError as e:
            raise BadRequest(str(e)) from e
        # 同样的包装形状：{"active": true, "session": {...}}
        return {"active": True, "session": _plain(s)}

    def _do_date_mode_end(self, params: dict) -> dict:
        """结束约会模式。**结束不等于还原**——权限等系统回报。"""
        s = self.chair.end_date_mode(user=params.get("user") or None)
        if s is None:
            return {"active": False}
        return {"active": True, "session": _plain(s)}

    def _do_date_mode_restored(self, params: dict) -> dict:
        """系统确认权限已还原。"""
        sid = str(params.get("session_id", "") or "")
        if not sid:
            raise BadRequest("缺 session_id")
        s = self.chair.mark_date_mode_restored(sid)
        return _plain(s) if s is not None else {}

    def _do_date_mode_restore_pending(self, params: dict) -> dict:
        """结束了但权限还没还原的会话。"""
        items = self.chair.date_mode_pending_restore()
        return {"items": [_plain(i) for i in (items or [])]}

    # ---------- 提示词编辑 / 解绑 ----------

    def _do_set_persona_prompt(self, params: dict) -> dict:
        """编辑自定义性格提示词 + 「用户性格」。

        两个字段是**分开的**：
            tone     它**怎么说**（措辞）
            profile  它**怎么理解用户**（AI 归纳的画像，用户可改）

        混在一段文字里就分不清了——所以分开存、分开注入提示词。
        """
        p = self.chair.set_persona_tone(
            str(params.get("tone", "") or ""),
            user=params.get("user") or None,
        )
        if "profile" in params:
            self.chair.set_persona_profile(
                str(params.get("profile") or ""),
                user=params.get("user") or None,
            )
        out = _persona_to_dict(p)
        out["profile"] = self.chair.persona_profile(params.get("user") or None)
        return out

    def _do_relation_unbind(self, params: dict) -> dict:
        """解除绑定（不删记忆）。"""
        return _plain(self.chair.unbind_peer())

    def _do_diary(self, params: dict) -> dict:
        limit = int(params.get("limit") or 50)
        items = self.chair.memory.diary(
            user=params.get("user") or None,
            mode=params.get("mode") or None,
            limit=limit,
        )
        return {"items": [_item_to_dict(i) for i in (items or [])],
                "total": len(items or [])}

    def _do_list(self, params: dict) -> dict:
        items = self.chair.memory.list(
            user=params.get("user") or None,
            mode=params.get("mode") or None,
        )
        return {"items": [_item_to_dict(i) for i in (items or [])],
                "total": len(items or [])}

    def _do_translate(self, params: dict) -> dict:
        a_said = str(params.get("a_said", "") or "")
        b_said = str(params.get("b_said", "") or "")
        if not a_said.strip() or not b_said.strip():
            # 调解硬门：两边的话没收齐就不翻译。
            raise BadRequest("需要双方各自说的话才能翻译")
        tr = self.chair.translate(a_said, b_said,
                                  user=str(params.get("user") or "A"))
        return {
            "text_for_a": getattr(tr, "text_for_a", "") or "",
            "text_for_b": getattr(tr, "text_for_b", "") or "",
            "degraded": bool(getattr(tr, "degraded", False)),
            "reason": getattr(tr, "reason", "") or "",
            "attempts": int(getattr(tr, "attempts", 1) or 1),
        }

    def _do_forget(self, params: dict) -> dict:
        """删掉一条记忆。

        按内容哈希删。**用户自己的东西，用户必须能删**——
        「可随时注销」是产品承诺的一部分。

        返回删掉的是哪一层（shared / private）；
        本来就没有这条记忆时 ok=false——**不是错误**，
        用户重复点两次删除不该报错。
        """
        content_hash = str(params.get("content_hash", "") or "")
        if not content_hash:
            raise BadRequest("缺 content_hash")
        scope = self.chair.forget_memory(content_hash)
        return {"ok": scope is not None, "scope": scope or ""}

    def _do_pending(self, params: dict) -> dict:
        cards = self.chair.pending_cards()
        return {"items": [_pending_to_dict(c) for c in cards],
                "total": len(cards)}

    # ---------- 服务循环 ----------

    async def serve(self, stdin=None, stdout=None) -> None:
        stdin = stdin or sys.stdin
        stdout = stdout or sys.stdout
        out_q: asyncio.Queue = asyncio.Queue()
        write_lock = asyncio.Lock()

        async def writer() -> None:
            while True:
                payload = await out_q.get()
                if payload is None:
                    break
                async with write_lock:
                    stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
                    stdout.flush()

        writer_task = asyncio.create_task(writer())
        loop = asyncio.get_running_loop()

        # 读 stdin 放线程里：readline 会阻塞，不能占着事件循环。
        lines: asyncio.Queue = asyncio.Queue()

        def pump() -> None:
            try:
                for raw in stdin:
                    loop.call_soon_threadsafe(lines.put_nowait, raw)
            except Exception:
                pass
            finally:
                loop.call_soon_threadsafe(lines.put_nowait, None)

        threading.Thread(target=pump, daemon=True).start()

        try:
            while True:
                raw = await lines.get()
                if raw is None:
                    break
                raw = (raw or "").strip()
                if not raw:
                    continue
                try:
                    req = json.loads(raw)
                except Exception:
                    await out_q.put({"id": "", "type": "error",
                                     "code": "protocol",
                                     "detail": "请求不是合法的 JSON"})
                    continue
                asyncio.create_task(self._handle(req, out_q, loop))
        finally:
            await out_q.put(None)
            await writer_task

    async def call(self, method: str, params: dict, *,
                   req_id: str = "", token: str | None = None,
                   out_q: asyncio.Queue | None = None,
                   loop: asyncio.AbstractEventLoop | None = None,
                   ) -> tuple[str, Any]:
        """调一个引擎方法。

        返回 ("result", 值) 或 ("error", {"code":..., "detail":...})。

        ## 为什么单独抽出来

        stdio 通道和 HTTP 通道走的是**同一份分发**。
        以前这个分发只写在 _handle 里，HTTP 那头只能再写一份——
        两份表必然漂。

        ## 令牌

        两个通道用同一个令牌，校验只有这一份。
        本机端口任何进程都能连，而这个进程握着全部记忆。
        """
        params = params if isinstance(params, dict) else {}

        if self.token and (token or "") != self.token:
            return ("error", {"code": "privacy", "detail": "请求令牌不对"})

        if method == "cancel":
            target = str(params.get("target", "") or "")
            if target:
                self._cancel(target)
            return ("result", {"ok": True})

        if method == "ping":
            return ("result", {"ok": True})

        if method == "chat_stream" and out_q is None:
            # 流式要一路往 out_q 推事件，只有 stdio 通道有那个队列。
            return ("error", {"code": "protocol",
                              "detail": "流式只在 stdio 通道可用"})

        handler = _METHOD_TABLE.get(method)
        if handler is None:
            return ("error", {"code": "protocol",
                              "detail": f"未知方法: {method}"})

        # 模型类方法走模型闸门，本地类方法走本地闸门。
        sem = self._model_sem if method in _MODEL_METHODS else self._local_sem
        try:
            async with sem:
                if method == "chat":
                    result = await asyncio.to_thread(
                        self._do_chat, params, None, None)
                elif method == "chat_stream":
                    result = await self._do_chat_stream(
                        req_id, params, out_q, loop)
                else:
                    result = await asyncio.to_thread(
                        getattr(self, handler), params)
            return ("result", result)
        except Exception as exc:
            code, detail = _classify(exc)
            traceback.print_exc(file=sys.stderr)
            return ("error", {"code": code, "detail": detail})

    async def _handle(self, req: dict, out_q: asyncio.Queue, loop) -> None:
        req_id = str(req.get("id", "") or "")
        method = str(req.get("method", "") or "")
        params = req.get("params") or {}
        if not isinstance(params, dict):
            params = {}

        try:
            kind, payload = await self.call(
                method, params,
                req_id=req_id,
                token=str(req.get("token", "") or ""),
                out_q=out_q,
                loop=loop,
            )
        finally:
            self._finish(req_id)

        if kind == "result":
            await out_q.put({"id": req_id, "type": "result", "result": payload})
        else:
            await out_q.put({"id": req_id, "type": "error", **payload})

    async def _do_chat_stream(self, req_id: str, params: dict,
                              out_q: asyncio.Queue, loop) -> dict:
        """流式：事件一条条吐出去，最后再来一个 final 事件 + result。

        契约说「末行是 event=final」，所以 final 事件由这里发，
        TS 那头照着转发就行，不用自己拼。
        """
        trace_id = str(params.get("trace_id", "") or "")

        def on_event(ev: dict) -> None:
            mapped = _engine_event_to_contract(ev, trace_id)
            loop.call_soon_threadsafe(
                out_q.put_nowait,
                {"id": req_id, "type": "event", "event": mapped})

        def should_stop() -> bool:
            return self._is_cancelled(req_id)

        result = await asyncio.to_thread(
            self._do_chat, params, on_event, should_stop)
        # final 事件：带着完整回复，宿主拿它收尾。
        final: dict[str, Any] = {"event": "final", "data": result}
        if trace_id:
            final["trace_id"] = trace_id
        await out_q.put({"id": req_id, "type": "event", "event": final})
        return result


# ---------------- 命令行入口 ----------------

def _force_utf8_stdio() -> None:
    """把 stdin/stdout 钉成 UTF-8。

    Windows 上默认是 GBK（实测：本机 preferred=cpp936，
    管道下 sys.stdout.encoding 也是 gbk）。
    中文走管道会被按 GBK 编码，宿主按 UTF-8 解就是乱码。
    """
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="第三把椅子 · stdio worker")
    ap.add_argument("--root", default=".", help="项目根目录")
    ap.add_argument("--mock", action="store_true", help="用 mock 端点")
    ap.add_argument("--token", default=os.environ.get("TC_WORKER_TOKEN", ""),
                    help="请求令牌（也可用 TC_WORKER_TOKEN）")
    ap.add_argument("--concurrency", type=int, default=4,
                    help="模型闸门宽度")
    ap.add_argument("--local-concurrency", type=int, default=0,
                    help="本地闸门宽度（0 = 模型闸门的 4 倍）")
    args = ap.parse_args(argv)

    _force_utf8_stdio()

    # 装配只有一条路径：走 tc.app（它自己走插件层）。
    from ..app import build
    app = build(Path(args.root), use_mock=args.mock)
    worker = Worker(app.chair, token=args.token,
                    max_concurrency=args.concurrency,
                    local_concurrency=args.local_concurrency)
    try:
        asyncio.run(worker.serve())
    except KeyboardInterrupt:
        pass
    finally:
        app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
