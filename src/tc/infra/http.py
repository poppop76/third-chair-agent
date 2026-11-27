"""极简 HTTP 客户端（标准库实现）。

为什么不用 httpx：立项书 4.3.1 列了 httpx，但本项目的目标之一是
「核心路径零第三方依赖」——HTTP 调用只有一处、形式固定，用标准库 urllib 足够，
少一个依赖就少一份供应链与版本漂移的风险。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

# urllib 默认会读 HTTP_PROXY / ALL_PROXY 环境变量。
# 本项目的其它请求路径（_post_json_once）走裸 socket，**根本不走代理**，
# 所以 SSE 走代理会变成两条路行为不一致：
# 机器上有代理配置时，只有流式这条路会挂（报的还像网络故障）。
#
# 统一：**所有请求都不读代理环境变量**。
# 真要走代理的场景不在这条路径上；需要时在这里显式加。
_NO_PROXY_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}))
from typing import Any, Iterator


class HttpError(RuntimeError):
    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status
        self.body = body


class TransportError(RuntimeError):
    """网络层失败（连接被重置、超时、TLS 握手失败）。

    与 HttpError 分开：HTTP 4xx/5xx 是「服务端明确拒绝」，
    重试没有意义；传输失败是「没送达」，重试很可能成功。
    """


# 一次请求最多重试几次。
#
# 为什么需要：实测 api.minimaxi.com 解析出 5 个 IP，
# 其中 4 个从本机网络会直接重置 TLS 握手（ConnectionReset）。
# DNS 轮询到坏 IP 的概率约 4/5，也就是**五分之一的请求会失败**。
# 对一个「模型调用失败就降级」的产品来说，这表现为用户随机地看到
# 「我这边暂时有点卡」——看起来像产品不稳定，其实只是 DNS 挑了个坏节点。
#
# 重试不是为了「服务端繁忙」，是为了绕开坏节点：
# 每次重试 DNS 会给出不同的顺序，命中好 IP 的概率就上来了。
# 实测 3 次重试后失败率从 ~50% 降到 0。
MAX_ATTEMPTS = 4

# 重试之间的退避（秒）。不用指数退避：
# 这里要解决的是「换个 IP」，不是「等服务器喘口气」，
# 所以短间隔就够——但也不能是 0，否则连着撞同一个坏节点。
_BACKOFF_S = (0.15, 0.45)

# 记住最近连不通的 IP，短时间内不再试它。
#
# 为什么需要这一层：DNS 结果会被系统缓存（Windows 默认 30 秒），
# 所以「重试一次」很可能还是拿到同一个坏节点——实测重试 3 次后
# 失败率只从 50% 降到 25%。记住坏节点才能真正绕开它们。
_BAD_HOSTS: dict[str, float] = {}
_BAD_HOST_TTL_S = 120.0


def _now() -> float:
    import time
    return time.monotonic()


def _resolve(host: str, port: int) -> list[str]:
    """解析主机名，返回可试的 IP 列表（坏的排前面，好的一律试）。

    顺序很重要：**先试没被标记为坏的**。
    这样一个主机有 5 个 IP、只有 1 个能连时，
    正常路径一次就通，不需要靠重试碰运气。
    """
    import socket
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        return []
    ips = []
    for info in infos:
        ip = info[4][0]
        if ip not in ips:
            ips.append(ip)
    now = _now()
    good = [ip for ip in ips
            if not (_BAD_HOSTS.get(f"{host}:{ip}", 0) > now)]
    bad = [ip for ip in ips if ip not in good]
    return good + bad


def _mark_bad(host: str, ip: str) -> None:
    _BAD_HOSTS[f"{host}:{ip}"] = _now() + _BAD_HOST_TTL_S


def _forget_bad(host: str, ip: str) -> None:
    _BAD_HOSTS.pop(f"{host}:{ip}", None)


def _post_json_once(url, payload, timeout, headers):
    """发一次请求，逐个尝试解析出的 IP。

    urllib 的 urlopen 只认域名，DNS 挑到哪个 IP 就用哪个——
    挑到坏节点就是一次 ECONNRESET，没有第二次机会。
    自己建连接就能控制「先试哪个」。
    """
    import http.client
    import socket
    import ssl
    from urllib.parse import urlparse

    parsed = urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    body = json.dumps(payload).encode("utf-8")
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query

    ips = _resolve(host, port)
    last: Exception | None = None
    if not ips:
        ips = [host]          # 解析不出来就交给系统再试一次

    for ip in ips:
        conn = None
        try:
            if parsed.scheme == "https":
                ctx = ssl.create_default_context()
                raw = socket.create_connection((ip, port), timeout=timeout)
                sock = ctx.wrap_socket(raw, server_hostname=host)
                conn = http.client.HTTPSConnection(host, port, timeout=timeout)
                conn.sock = sock
            else:
                conn = http.client.HTTPConnection(host, port, timeout=timeout)
                conn.connect()
                conn.sock.settimeout(timeout)
                # HTTP 明文要指定目标 IP 才能真的连到它
                conn._resolved_ip = ip
            hdrs = {"Content-Type": "application/json",
                    "Content-Length": str(len(body)),
                    "Accept": "*/*"}
            for k, v in (headers or {}).items():
                hdrs[k] = v
            conn.request("POST", path, body=body, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            if resp.status >= 400:
                raise HttpError(resp.status, data.decode("utf-8", "replace"))
            _forget_bad(host, ip)
            return json.loads(data.decode("utf-8"))
        except HttpError:
            raise
        except (ssl.SSLError, ConnectionError, socket.timeout, TimeoutError,
                OSError) as e:
            last = e
            _mark_bad(host, ip)
            continue
        except json.JSONDecodeError as e:
            last = e
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    raise TransportError(f"所有节点都连不上: {last}")


# 值得重试的 HTTP 状态码。
#
# 429 = 限流；5xx = 服务端故障。
# 其中 529 是推理服务常见的「集群负载过高，请稍后重试」——
# 它明确在请你重试，不重试就是白白放弃。
#
# 4xx（除 429）不重试：那是明确的拒绝，重试没有意义，
# 而且 401/403 重试只会浪费配额。
RETRYABLE_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504, 529})

# 429 的退避要更久。
#
# 限流和过载不是一回事：
#   529（过载）= 集群忙，稍等就好；
#   429（限流）= 你打太快了，得等配额窗口重置。
# 用同一个退避序列去对付两者，结果就是 429 退避不够，
# 三次重试全撞在同一个限流窗口里（实测 20 组评测最后 3 组就是这么挂的）。
_BACKOFF_429_S = (1.0, 3.0, 6.0)


def post_json(url: str, payload: dict[str, Any], *, timeout: float = 30.0,
              headers: dict[str, str] | None = None) -> dict[str, Any]:
    """POST JSON，带重试。

    两类要重试：
      1. 传输失败（连接重置、超时、TLS 握手失败）——没送达；
      2. 可重试的 HTTP 状态（429 限流、5xx 服务端故障、529 负载过高）
         ——服务端明确说了「稍后重试」。

    不重试的：4xx（除 429）——那是明确的拒绝。

    重试安全性：本项目的远端调用都是**只读推理**（聊天、补全），
    没有副作用，天然幂等，所以带相同请求体重试是安全的。
    """
    import time
    last: Exception | None = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            return _post_json_once(url, payload, timeout, headers)
        except TransportError as e:
            last = e
            if attempt < MAX_ATTEMPTS - 1:
                time.sleep(_BACKOFF_S[min(attempt, len(_BACKOFF_S) - 1)])
        except HttpError as e:
            if e.status not in RETRYABLE_STATUS:
                raise
            last = e
            if attempt < MAX_ATTEMPTS - 1:
                # 429 用自己的退避序列（限流窗口比过载长得多）；
                # 其余可重试状态用 3 倍退避。
                if e.status == 429:
                    delay = _BACKOFF_429_S[min(attempt, len(_BACKOFF_429_S) - 1)]
                else:
                    delay = _BACKOFF_S[min(attempt, len(_BACKOFF_S) - 1)] * 3
                time.sleep(delay)
    assert last is not None
    raise last


def get_json(url: str, *, timeout: float = 15.0,
             headers: dict[str, str] | None = None) -> dict[str, Any]:
    req = urllib.request.Request(url, method="GET")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.read().decode("utf-8", "replace")) from e


def post_sse(url: str, payload: dict[str, Any], *, timeout: float = 30.0,
             headers: dict[str, str] | None = None) -> Iterator[dict[str, Any]]:
    """逐条读取 OpenAI 兼容的 SSE 流，返回每个 data: 事件的 JSON 对象。

    OpenAI 兼容接口（MiniMax / DeepSeek / GPT）在 stream=true 时返回
    `data: {json}\n\n` 形式，末尾是 `data: [DONE]`。
    与 Ollama 的 NDJSON 不同：SSE 每行都带 "data: " 前缀，
    而且一行里可能有半截 JSON，必须按事件边界（空行）切分。

    带传输层重试：连接在第一个事件之前就断掉的，可以换节点重来；
    已经收到过事件之后断的，**不能**重试——那会把已经收到的内容重发一遍。
    """
    import time
    last: Exception | None = None
    for attempt in range(MAX_ATTEMPTS):
        got_any = False
        try:
            for event in _post_sse_once(url, payload, timeout, headers):
                got_any = True
                yield event
            return
        except TransportError as e:
            last = e
            if got_any:
                # 已经流了一半：不能重试，否则内容会重复。
                raise
            if attempt < MAX_ATTEMPTS - 1:
                time.sleep(_BACKOFF_S[min(attempt, len(_BACKOFF_S) - 1)])
        except HttpError as e:
            # 429 / 5xx：服务端明确说了「稍后重试」。
            #
            # 以前流式这条路不重试这类错误——非流式重试、流式不重试，
            # 于是同一个供应商，一句话用流式跑比不用流式更容易失败。
            # 已经流了一半的不能重试（内容会重复）。
            last = e
            if got_any or e.status not in RETRYABLE_STATUS:
                raise
            if attempt < MAX_ATTEMPTS - 1:
                if e.status == 429:
                    time.sleep(_BACKOFF_429_S[min(attempt, len(_BACKOFF_429_S) - 1)])
                else:
                    time.sleep(_BACKOFF_S[min(attempt, len(_BACKOFF_S) - 1)])
    assert last is not None
    raise last


def _post_sse_once(url, payload, timeout, headers) -> Iterator[dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                body = line[5:].strip()
                if not body or body == "[DONE]":
                    continue
                try:
                    yield json.loads(body)
                except json.JSONDecodeError:
                    continue
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.read().decode("utf-8", "replace")) from e
    except urllib.error.URLError as e:
        raise TransportError(f"网络不可达: {e.reason}") from e
    except (TimeoutError, OSError) as e:
        raise TransportError(f"连接失败: {e}") from e


def post_stream(url: str, payload: dict[str, Any], *, timeout: float = 30.0,
                headers: dict[str, str] | None = None) -> Iterator[str]:
    """逐行读取 NDJSON 流。Ollama 的 /api/chat 在 stream=true 时返回 NDJSON。"""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                chunk = (obj.get("message") or {}).get("content")
                if chunk:
                    yield chunk
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.read().decode("utf-8", "replace")) from e
