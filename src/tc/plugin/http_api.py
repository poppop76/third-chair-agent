# -*- coding: utf-8 -*-
"""设备域的 HTTP 门面 —— Android 上的形态。

## 为什么需要它

TS 那侧的 HTTP 层（``backend/src/router.ts``）跑在 Node 上。
Android 里没有 Node：引擎是 Chaquopy 里的 Python，
所以 HTTP 层也得有一份 Python 的。

## 两边怎么不漂

引擎方法表只有一份（``worker.py`` 的 ``_METHOD_TABLE``）——
stdio 通道和 HTTP 通道都从那里取。

路由映射各写各的，但**参数名要照着 router.ts 抄**：
宿主传的是 ``message``/``session_id``/``top_k`` 这些名字，
引擎读的是同一批名字，抄错一个就是「宿主传了但引擎没收到」。

## 跟 TS 那边的差别

- **不实现 ``/v1/chat/stream``**。流式要一路往连接里推事件，
  这是 SSE/NDJSON 的活儿，和「一次请求一次响应」不是一回事。
  stdio 通道那边的流式照旧能用（见 ``worker.serve``）。
- **不做响应出参校验**。契约校验在 TS 侧（``shared/contract``），
  Python 侧不重复实现——引擎自己保证形状，契约测试盯着漂移。

## 绑定

只绑 ``127.0.0.1``。端口默认 0（让系统分配随机端口）：
固定端口会撞、会被别的程序占住，而且这个进程握着用户的全部记忆。

每次请求都要带 ``Authorization: Bearer <token>``：
本机端口任何进程都能连，token 是唯一的门。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import secrets
import sys
import threading
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from .worker import Worker

# 请求体上限。备份导入会带一整个包，给得宽一点；
# 但不是无限——无限的话一个坏客户端能把内存吃光。
_MAX_BODY = 32 * 1024 * 1024

# 单个请求的超时（秒）。模型调用可能很慢，留足时间。
_REQUEST_TIMEOUT = 180.0


# ---------------- 参数构造 ----------------

def _q(query: dict, key: str) -> str | None:
    """取查询参数。空串当没有。"""
    v = query.get(key)
    if isinstance(v, list):
        v = v[0] if v else None
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def _b(body: dict, key: str, default: Any = None) -> Any:
    v = body.get(key, default)
    return v


def _resolve_trace_id(body: dict) -> str:
    """宿主传了就沿用，没传就生成。

    契约硬规矩第 4 条：每轮一个 trace_id，两边日志靠它对上。
    两个进程最典型的故障就是「用户说有问题，两边日志对不上」。

    只收可打印的短串，别把日志撑爆，也别被人塞控制字符。
    """
    incoming = body.get("trace_id")
    if isinstance(incoming, str):
        t = incoming.strip()
        if t and len(t) <= 128 and re.fullmatch(r"[\w.:-]+", t):
            return t
    return str(uuid.uuid4())


def _p_chat(query: dict, body: dict, path: dict) -> dict:
    return {
        "message": str(body.get("message", "") or ""),
        "user": body.get("user") or None,
        "mode": body.get("mode") or None,
        "session_id": body.get("session_id") or None,
        "history": body.get("history") or None,
        "trace_id": _resolve_trace_id(body),
        # 这一轮用哪家 / 哪个模型（界面上的模型选择器）。
        "provider": str(body.get("provider", "") or ""),
        "model": str(body.get("model", "") or ""),
    }


def _p_confirm(query: dict, body: dict, path: dict) -> dict:
    return {
        "id": str(body.get("id", "") or ""),
        "action": str(body.get("action", "") or ""),
        "values": body.get("values") or {},
        "user": body.get("user") or None,
        "mode": body.get("mode") or None,
        "trace_id": _resolve_trace_id(body),
    }


def _p_trace(query: dict, body: dict, path: dict) -> dict:
    return {"trace_id": str(path.get("trace_id", "") or "")}


def _p_memory_diary(query: dict, body: dict, path: dict) -> dict:
    raw = _q(query, "limit")
    limit: int | None = None
    if raw:
        try:
            limit = int(raw)
        except ValueError:
            limit = None
    return {
        "user": _q(query, "user"),
        "mode": _q(query, "mode"),
        "limit": limit,
        "trace_id": _resolve_trace_id(body),
    }


def _p_memory_list(query: dict, body: dict, path: dict) -> dict:
    return {
        "user": _q(query, "user"),
        "mode": _q(query, "mode"),
        "trace_id": _resolve_trace_id(body),
    }


def _p_search(query: dict, body: dict, path: dict) -> dict:
    return {
        "query": str(body.get("query", "") or ""),
        "layers": body.get("layers"),
        "top_k": body.get("top_k"),
        "user": body.get("user"),
        "mode": body.get("mode"),
    }


def _p_impressions(query: dict, body: dict, path: dict) -> dict:
    return {"user": _q(query, "user"), "status": _q(query, "status")}


def _p_episodes(query: dict, body: dict, path: dict) -> dict:
    return {"user": _q(query, "user"), "query": _q(query, "query") or ""}


def _p_history(query: dict, body: dict, path: dict) -> dict:
    """对话历史（+ 搜索）。"""
    limit = _q(query, "limit") or ""
    try:
        limit_num = int(limit)
    except (TypeError, ValueError):
        limit_num = 0
    return {
        "session_id": _q(query, "session_id") or "",
        "limit": limit_num,
        "query": _q(query, "query") or "",
        "mode": _q(query, "mode") or "",
    }


def _p_provider_key_get(query: dict, body: dict, path: dict) -> dict:
    """取回一把 Key（回显）。"""
    return {
        "kind": _q(query, "kind") or "",
        "id": _q(query, "id") or "",
        "slot": _q(query, "slot") or "",
    }


def _p_observation(query: dict, body: dict, path: dict) -> dict:
    return {"user": _q(query, "user")}


def _p_observation_points(query: dict, body: dict, path: dict) -> dict:
    return {"points": body.get("points"), "flush": body.get("flush")}


def _p_observation_routes(query: dict, body: dict, path: dict) -> dict:
    return {"segments": body.get("segments")}


def _p_observation_track(query: dict, body: dict, path: dict) -> dict:
    return {
        "user": _q(query, "user"),
        "date": _q(query, "date") or "",
    }


def _p_map_provider_set(query: dict, body: dict, path: dict) -> dict:
    return {
        "selected": body.get("selected"),
        "available": body.get("available"),
        "route_provider": body.get("route_provider"),
    }


def _p_providers_save(query: dict, body: dict, path: dict) -> dict:
    return {
        "kind": str(body.get("kind", "") or ""),
        "providers": body.get("providers"),
        "active": str(body.get("active", "") or ""),
    }


def _p_provider_key_set(query: dict, body: dict, path: dict) -> dict:
    return {
        "kind": str(body.get("kind", "") or ""),
        "id": str(body.get("id", "") or ""),
        "slot": str(body.get("slot", "") or ""),
        "value": str(body.get("value", "") or ""),
    }


def _p_provider_key_delete(query: dict, body: dict, path: dict) -> dict:
    return {
        "kind": str(body.get("kind", "") or ""),
        "id": str(body.get("id", "") or ""),
        "slot": str(body.get("slot", "") or ""),
    }


def _p_provider_activate(query: dict, body: dict, path: dict) -> dict:
    return {
        "kind": str(body.get("kind", "") or ""),
        "id": str(body.get("id", "") or ""),
    }


def _p_provider_models(query: dict, body: dict, path: dict) -> dict:
    return {"id": _q(query, "id") or str(body.get("id", "") or "")}


def _p_provider_test(query: dict, body: dict, path: dict) -> dict:
    return {
        "kind": str(body.get("kind", "") or ""),
        "id": str(body.get("id", "") or ""),
        "slot": str(body.get("slot", "") or ""),
    }


def _p_prompts_set(query: dict, body: dict, path: dict) -> dict:
    return {
        "image": str(body.get("image", "") or ""),
        "user": body.get("user"),
    }


def _p_persona_set(query: dict, body: dict, path: dict) -> dict:
    return {"key": str(body.get("key", "") or ""), "user": body.get("user")}


def _p_persona_prompt(query: dict, body: dict, path: dict) -> dict:
    return {
        "tone": str(body.get("tone", "") or ""),
        # 「用户性格」——AI 归纳的画像，用户可以改。
        "profile": str(body.get("profile", "") or ""),
        "user": body.get("user"),
    }


def _p_device_share_get(query: dict, body: dict, path: dict) -> dict:
    return {"user": _q(query, "user")}


def _p_device_share_set(query: dict, body: dict, path: dict) -> dict:
    return {
        "enabled": body.get("enabled"),
        "field": body.get("field"),
        "value": body.get("value"),
        "user": body.get("user"),
    }


def _p_date_mode_get(query: dict, body: dict, path: dict) -> dict:
    return {"user": _q(query, "user")}


def _p_date_mode_start(query: dict, body: dict, path: dict) -> dict:
    return {
        "partner": body.get("partner"),
        "minutes": body.get("minutes"),
        "baseline": body.get("baseline"),
    }


def _p_date_mode_end(query: dict, body: dict, path: dict) -> dict:
    return {"user": body.get("user")}


def _p_date_mode_restored(query: dict, body: dict, path: dict) -> dict:
    return {"session_id": str(body.get("session_id", "") or "")}


def _p_relation_invite(query: dict, body: dict, path: dict) -> dict:
    return {"ttl_s": body.get("ttl_s")}


def _p_relation_join(query: dict, body: dict, path: dict) -> dict:
    return {
        "code": str(body.get("code", "") or ""),
        "peer_id": body.get("peer_id"),
    }


def _p_translate(query: dict, body: dict, path: dict) -> dict:
    return {
        "a_said": body.get("a_said"),
        "b_said": body.get("b_said"),
        "user": body.get("user"),
        "mode": body.get("mode"),
    }


def _p_backup_export(query: dict, body: dict, path: dict) -> dict:
    return {
        "passphrase": str(body.get("passphrase", "") or ""),
        "sections": body.get("sections"),
        "everything": body.get("everything"),
    }


def _p_backup_import(query: dict, body: dict, path: dict) -> dict:
    return {
        "package": body.get("package"),
        "passphrase": str(body.get("passphrase", "") or ""),
        "sections": body.get("sections"),
    }


def _p_forget(query: dict, body: dict, path: dict) -> dict:
    return {"content_hash": str(path.get("content_hash", "") or "")}


def _p_model_config_set(query: dict, body: dict, path: dict) -> dict:
    """设模型端点。

    Key 走请求体，**只进保管库**，不落配置文件、不回显。
    """
    return {
        "base_url": str(body.get("base_url", "") or ""),
        "model": str(body.get("model", "") or ""),
        "api_key": str(body.get("api_key", "") or ""),
    }


def _p_empty(query: dict, body: dict, path: dict) -> dict:
    return {}


# ---------------- 路由表 ----------------

# (HTTP 方法, 路径模板) -> (引擎方法, 参数构造器)
#
# 抄的是 backend/src/router.ts 的 switch。
_ROUTES: list[tuple[str, str, str, Callable[[dict, dict, dict], dict]]] = [
    ("GET", "/v1/health", "health", _p_empty),
    ("POST", "/v1/chat", "chat", _p_chat),
    ("POST", "/v1/confirm", "confirm", _p_confirm),
    ("GET", "/v1/trace/{trace_id}", "trace", _p_trace),
    ("GET", "/v1/memory/diary", "memory.diary", _p_memory_diary),
    ("GET", "/v1/memory/list", "memory.list", _p_memory_list),
    ("POST", "/v1/memory/search", "memory.search", _p_search),
    ("DELETE", "/v1/memory/{content_hash}", "memory.forget", _p_forget),
    ("GET", "/v1/memory/impressions", "memory.impressions", _p_impressions),
    ("GET", "/v1/memory/episodes", "memory.episodes", _p_episodes),
    ("GET", "/v1/cards", "cards.get", _p_empty),
    ("GET", "/v1/observation", "observation", _p_observation),
    ("POST", "/v1/observation/points", "observation.points", _p_observation_points),
    ("POST", "/v1/observation/routes", "observation.routes", _p_observation_routes),
    ("GET", "/v1/observation/track", "observation.track", _p_observation_track),
    ("GET", "/v1/map-provider", "map_provider.get", _p_empty),
    ("PUT", "/v1/map-provider", "map_provider.set", _p_map_provider_set),
    ("GET", "/v1/model-config", "model_config.get", _p_empty),
    ("PUT", "/v1/model-config", "model_config.set", _p_model_config_set),
    ("GET", "/v1/providers", "providers.get", _p_empty),
    ("PUT", "/v1/providers", "providers.save", _p_providers_save),
    ("POST", "/v1/providers/keys", "providers.key.set", _p_provider_key_set),
    ("GET", "/v1/providers/keys", "providers.key.get", _p_provider_key_get),
    ("DELETE", "/v1/providers/keys", "providers.key.delete", _p_provider_key_delete),
    ("POST", "/v1/providers/activate", "providers.activate", _p_provider_activate),
    ("GET", "/v1/providers/models", "providers.models", _p_provider_models),
    ("GET", "/v1/map-keys", "map_keys.get", _p_empty),
    ("GET", "/v1/history", "history.get", _p_history),
    ("GET", "/v1/sessions", "sessions.get", _p_empty),
    ("POST", "/v1/providers/test", "providers.test", _p_provider_test),
    ("GET", "/v1/persona", "persona.get", _p_empty),
    ("GET", "/v1/persona/list", "persona.list", _p_empty),
    ("GET", "/v1/prompts", "prompts.get", _p_empty),
    ("PUT", "/v1/prompts", "prompts.set", _p_prompts_set),
    ("PUT", "/v1/persona", "persona.set", _p_persona_set),
    ("PUT", "/v1/persona/prompt", "persona.set_prompt", _p_persona_prompt),
    ("GET", "/v1/device-share", "device_share.get", _p_device_share_get),
    ("PUT", "/v1/device-share", "device_share.set", _p_device_share_set),
    ("GET", "/v1/date-mode", "date_mode.get", _p_date_mode_get),
    ("POST", "/v1/date-mode", "date_mode.start", _p_date_mode_start),
    ("POST", "/v1/date-mode/end", "date_mode.end", _p_date_mode_end),
    ("POST", "/v1/date-mode/restored", "date_mode.restored", _p_date_mode_restored),
    ("GET", "/v1/date-mode/restore-pending", "date_mode.restore_pending", _p_empty),
    ("GET", "/v1/relation", "relation.get", _p_empty),
    ("POST", "/v1/relation/invite", "relation.invite", _p_relation_invite),
    ("POST", "/v1/relation/join", "relation.join", _p_relation_join),
    ("POST", "/v1/relation/confirm", "relation.confirm", _p_empty),
    ("POST", "/v1/relation/unbind", "relation.unbind", _p_empty),
    ("GET", "/v1/usage", "usage", _p_empty),
    ("GET", "/v1/progress", "progress", _p_empty),
    ("POST", "/v1/translate", "translate", _p_translate),
    ("POST", "/v1/backup/export", "backup.export", _p_backup_export),
    ("POST", "/v1/backup/import", "backup.import", _p_backup_import),
]


def _compile(template: str) -> re.Pattern[str]:
    """把 ``/v1/trace/{trace_id}`` 变成能匹配的正则。"""
    escaped = re.escape(template)
    # re.escape 会把 { } 也转义掉，先还原回来再替换成命名组
    escaped = escaped.replace(r"\{", "{").replace(r"\}", "}")
    pattern = re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", escaped)
    return re.compile("^" + pattern + "$")


_COMPILED = [
    (method, template, _compile(template), engine, builder)
    for (method, template, engine, builder) in _ROUTES
]


# ---------------- HTTP 处理 ----------------

class _Handler(BaseHTTPRequestHandler):
    # 设备域的日志走 stderr（stdout 留给别的东西）。
    server_version = "tc-device/1.0"

    # 由 serve() 注入。
    worker: Worker
    loop: asyncio.AbstractEventLoop
    token: str

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[http] " + (fmt % args) + "\n")

    # ---- CORS ----
    #
    # 开发时前端跑在 vite dev server（127.0.0.1:5180），
    # 要调设备域（127.0.0.1:<随机端口>）是**跨域**的。
    #
    # 放开 Origin 是安全的：真正的门是 Bearer token，
    # 而 token 只在 App 里（别的网页读不到本应用的存储）。
    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers",
                         "authorization, content-type, x-trace-id")
        # **DELETE 必须列上**——
        # 浏览器对带 body 的 DELETE 会先发预检，预检里问「允不允许 DELETE」，
        # 不许就直接失败（fetch 报 "Failed to fetch"，看不出真实原因）。
        # 之前漏了它，于是「删掉一把 Key」这个按钮点了没反应。
        self.send_header("Access-Control-Allow-Methods",
                         "GET, POST, PUT, DELETE, OPTIONS")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    # ---- 主流程 ----
    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)

        # 令牌：Authorization: Bearer <token>
        auth = self.headers.get("authorization", "") or ""
        token = auth[7:].strip() if auth[:7].lower() == "bearer " else ""

        body = self._read_body()

        matched = None
        for (m, _tpl, regex, engine, builder) in _COMPILED:
            if m != method:
                continue
            hit = regex.match(path)
            if hit:
                matched = (engine, builder, hit.groupdict())
                break

        if matched is None:
            self._send_json(404, {"error_code": "not_found",
                                   "error_detail": "没有这个端点"}, "")
            return

        engine, builder, path_params = matched

        try:
            params = builder(query, body, path_params)
        except Exception as exc:  # 参数构造不该炸，炸了就是 500
            self._send_json(400, {"error_code": "bad_request",
                                   "error_detail": str(exc)}, "")
            return

        trace_id = str(params.get("trace_id", "") or "") or _resolve_trace_id(body)

        future = asyncio.run_coroutine_threadsafe(
            self.worker.call(engine, params, req_id=trace_id, token=token),
            self.loop,
        )
        try:
            kind, payload = future.result(timeout=_REQUEST_TIMEOUT)
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            self._send_json(500, {"error_code": "internal",
                                   "error_detail": "这一轮出了点问题"},
                            trace_id)
            return

        if kind == "error":
            code = str(payload.get("code", "internal") or "internal")
            detail = str(payload.get("detail", "") or "")
            status = 401 if code == "privacy" else 500
            if code == "protocol":
                status = 400
            self._send_json(status, {"error_code": code,
                                     "error_detail": detail}, trace_id)
            return

        # 引擎自己给的 trace_id 优先（chat 的回复里带着）。
        if isinstance(payload, dict):
            payload.setdefault("trace_id", trace_id)
        self._send_json(200, payload, trace_id)

    def _read_body(self) -> dict:
        try:
            length = int(self.headers.get("content-length", "0") or "0")
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > _MAX_BODY:
            return {}
        raw = self.rfile.read(length)
        if not raw:
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _send_json(self, status: int, payload: Any, trace_id: str) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(data)))
        if trace_id:
            self.send_header("x-trace-id", trace_id)
        self._cors()
        self.end_headers()
        self.wfile.write(data)


# ---------------- 启动 ----------------

class DeviceHttpServer:
    """设备域的 HTTP 服务。

    用法::

        server = DeviceHttpServer(worker)
        base_url, token = server.start()
        ...
        server.stop()
    """

    def __init__(self, worker: Worker, *, host: str = "127.0.0.1",
                 port: int = 0) -> None:
        self.worker = worker
        self.host = host
        self.port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None

    def start(self) -> tuple[str, str]:
        """起服务。返回 (base_url, token)。

        引擎的 asyncio 循环跑在自己的线程里：
        HTTP 服务器是同步的（每请求一线程），
        跨线程回引擎要用 run_coroutine_threadsafe。
        """
        loop = asyncio.new_event_loop()
        loop_thread = threading.Thread(
            target=self._run_loop, args=(loop,), daemon=True,
            name="tc-engine-loop")
        loop_thread.start()
        self._loop = loop
        self._loop_thread = loop_thread

        handler = type("_BoundHandler", (_Handler,), {
            "worker": self.worker,
            "loop": loop,
            "token": self.worker.token,
        })
        httpd = ThreadingHTTPServer((self.host, self.port), handler)
        httpd.daemon_threads = True
        self._httpd = httpd

        thread = threading.Thread(target=httpd.serve_forever, daemon=True,
                                  name="tc-device-http")
        thread.start()
        self._thread = thread

        port = httpd.server_address[1]
        return f"http://{self.host}:{port}", self.worker.token

    @staticmethod
    def _run_loop(loop: asyncio.AbstractEventLoop) -> None:
        asyncio.set_event_loop(loop)
        loop.run_forever()

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._loop = None


# 起了就不能让 GC 收走。
#
# app 持有记忆的存储句柄，server 持有线程和套接字——
# 哪个被回收了，设备域就会「莫名其妙地停了」。
_KEEPALIVE: tuple[Any, Any] | None = None


def serve_in_background(root: str, token: str, mock: bool = False) -> str:
    """起设备域 HTTP 服务，返回一段 JSON。

    给 Android（Chaquopy）用：Java 侧调它，把地址写进 SharedPreferences，
    前端就知道往哪发请求了。

    **返回 JSON 字符串而不是字典**：Chaquopy 那边把 Python 字典转成
    Java Map 有坑（逐个 get 取不到、toJava(Map.class) 直接抛
    TypeError），而 JSON 字符串 + org.json 一步到位。

    参数
        root  数据根目录。手机上应该是 App 的私有目录。
        token 请求令牌。每次启动重新生成，只在本机，不出设备。
        mock  用 mock 端点（不打真实模型）。

    为什么要起在**后台线程**：引擎的 asyncio 循环得有自己的线程，
    而 HTTP 服务器是同步的（每请求一线程），
    两边靠 run_coroutine_threadsafe 搭桥。
    """
    global _KEEPALIVE

    from ..app import build

    app = build(Path(root), use_mock=mock)
    worker = Worker(app.chair, token=token)
    server = DeviceHttpServer(worker)
    base_url, tok = server.start()

    _KEEPALIVE = (app, server)
    port = int(base_url.rsplit(":", 1)[1])
    # JSON 字符串（见 docstring：Chaquopy 转字典有坑）。
    return json.dumps({"base_url": base_url, "port": port, "token": tok})


def main(argv: list[str] | None = None) -> int:
    """独立跑起来（开发时用）。

    python -m tc.plugin.http_api --root . --token dev --mock
    """
    ap = argparse.ArgumentParser(description="第三把椅子 · 设备域 HTTP 门面")
    ap.add_argument("--root", default=".", help="项目根目录")
    ap.add_argument("--mock", action="store_true", help="用 mock 端点")
    ap.add_argument("--token", default=os.environ.get("TC_WORKER_TOKEN", ""),
                    help="请求令牌（也可用 TC_WORKER_TOKEN）")
    ap.add_argument("--port", type=int, default=0, help="端口（0 = 随机）")
    ap.add_argument("--concurrency", type=int, default=4, help="模型闸门宽度")
    args = ap.parse_args(argv)

    from ..app import build
    app = build(Path(args.root), use_mock=args.mock)
    worker = Worker(app.chair, token=args.token,
                    max_concurrency=args.concurrency)

    # 引擎的循环先跑起来，不然 HTTP 的第一个请求没地方调度。
    loop = asyncio.new_event_loop()
    threading.Thread(target=DeviceHttpServer._run_loop, args=(loop,),
                     daemon=True).start()

    handler = type("_BoundHandler", (_Handler,), {
        "worker": worker, "loop": loop, "token": worker.token,
    })
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    httpd.daemon_threads = True
    port = httpd.server_address[1]
    print(f"设备域 HTTP: http://127.0.0.1:{port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        loop.call_soon_threadsafe(loop.stop)
        app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
